"""Private learner documents: atomic local files or generation-checked GCS objects.

The random browser credential is never stored: only its SHA-256 digest names a document.
Mutation callbacks must be pure; GCS retries them when another instance wins a write.
"""
from __future__ import annotations

import copy
import fcntl
import hashlib
import json
import os
import re
import tempfile
import uuid
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path


class Conflict(Exception):
    pass


class TooLarge(Exception):
    """A memory document past MAX_WRITE_BYTES (to save) or MAX_READ_BYTES (to load)."""


def now():
    return datetime.now(timezone.utc).isoformat()


RECENT_WRITES = 16              # write ids kept in the document (see mutate)
# Every call loads the whole document, and an instance (1 GiB) runs ten requests at once: a document is capped so
# one browser can't make it big enough to run an instance out of memory. A new write past MAX_WRITE_BYTES is refused;
# one already past MAX_READ_BYTES (written before the cap) isn't loaded at all, only deleted.
MAX_WRITE_BYTES = 4 * 1024 * 1024
MAX_READ_BYTES = 8 * 1024 * 1024


def empty_document():
    # memory_id tells one memory from the next one started after a delete (whose revisions continue the old ones)
    return {"schema_version": 1, "revision": 0, "updated_at": now(), "profile": {},
            "rounds": {}, "attempts": {}, "memory_id": uuid.uuid4().hex}


class LearnerStore:
    def __init__(self, root: Path, bucket=None):
        self.root = Path(root)
        self.bucket = bucket

    def _key(self, credential):
        if not isinstance(credential, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", credential):
            raise ValueError("Invalid learner credential")
        return hashlib.sha256(credential.encode()).hexdigest()

    def _blob(self, key):
        return self.bucket.blob(f"learners/{key}/memory.json")

    @contextmanager
    def _lock(self, key):
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        with (self.root / f"{key}.lock").open("a") as handle:
            fcntl.flock(handle, fcntl.LOCK_EX)
            try:
                yield
            finally:
                fcntl.flock(handle, fcntl.LOCK_UN)

    def read(self, credential):
        key = self._key(credential)
        if self.bucket is not None:
            from google.api_core.exceptions import NotFound
            try:
                raw = self._blob(key).download_as_bytes(end=MAX_READ_BYTES)   # inclusive: one byte past the cap
            except NotFound:
                return None
        else:
            path = self.root / f"{key}.json"
            if not path.exists():
                return None
            with path.open("rb") as handle:
                raw = handle.read(MAX_READ_BYTES + 1)
        if len(raw) > MAX_READ_BYTES:
            raise TooLarge("memory document too large to load")
        return json.loads(raw)

    def mutate(self, credential, change, *, create=False, any_size=False):
        """`any_size`: load a document past MAX_READ_BYTES too (delete, which must always work)."""
        key = self._key(credential)
        write_id = uuid.uuid4().hex

        def changed(current):
            if current is None and not create:
                raise KeyError("Learner memory does not exist")
            document = copy.deepcopy(current) if current is not None else empty_document()
            change(document)
            document["revision"] += 1
            document["updated_at"] = now()
            # The ids of the last writes ride along in every later one (taken from `current`: a change can clear the
            # document). After a lost reply, a newer document that lists ours shows ours was saved. Not a delete's
            # tombstone: a write it erased wasn't saved, and a document revived from it holds none of them.
            earlier = [] if document.get("deleted") else (current or {}).get("recent_writes") or []
            document["recent_writes"] = earlier[-(RECENT_WRITES - 1):] + [write_id]
            return document

        def sized(document, body):
            if len(body.encode()) > MAX_WRITE_BYTES and not document.get("deleted"):
                raise TooLarge("memory document too large to save")
            return body

        if self.bucket is not None:
            from google.api_core.exceptions import NotFound, PreconditionFailed
            for _ in range(8):
                blob = self._blob(key)
                try:
                    blob.reload()                 # GET metadata first; its generation pins the read below
                except NotFound:
                    generation, current = 0, None
                else:
                    generation = blob.generation
                    if (getattr(blob, "size", None) or 0) > MAX_READ_BYTES and not any_size:
                        raise TooLarge("memory document too large to load")
                    try:
                        current = json.loads(blob.download_as_bytes(if_generation_match=generation))
                    except (NotFound, PreconditionFailed):   # another write landed in between: read again
                        continue
                document = changed(current)
                body = sized(document, json.dumps(document, ensure_ascii=False))   # 1-4 bytes a character, not 6-12
                try:
                    blob.upload_from_string(body, content_type="application/json",
                                            if_generation_match=generation)
                    return document
                except PreconditionFailed:
                    # A retried upload whose first try committed (only the response was lost) fails
                    # its own precondition: if the stored document is exactly ours, it was saved. A new
                    # handle: `blob` was reloaded, so it would read the old generation, never ours.
                    # Another write may have landed on ours before this read: it carries our id forward.
                    try:
                        stored = self._blob(key).download_as_bytes().decode()
                        if stored == body:
                            return document
                        newer = json.loads(stored)
                        if write_id in (newer.get("recent_writes") or []) and not newer.get("deleted"):
                            return newer
                    except NotFound:
                        pass
                    continue
            raise Conflict("Concurrent memory update; retry the request")
        with self._lock(key):
            path = self.root / f"{key}.json"
            if any_size and path.exists():
                current = json.loads(path.read_bytes())
            else:
                current = self.read(credential)
            document = changed(current)
            body = sized(document, json.dumps(document))
            fd, temporary = tempfile.mkstemp(dir=self.root, suffix=".tmp")
            try:
                with os.fdopen(fd, "w") as handle:
                    handle.write(body)
                    handle.flush()
                    os.fsync(handle.fileno())
                os.replace(temporary, self.root / f"{key}.json")
            finally:
                if os.path.exists(temporary):
                    os.unlink(temporary)
            return document

    def delete(self, credential):
        # A tombstone prevents an in-flight grading call from recreating deleted memory.
        # The revision keeps counting up, so each deletion is a distinct tombstone (practice.mutate
        # lets a request revive only the exact tombstone it read).
        def erase(document):
            revision = document.get("revision", 0)
            document.clear()
            document.update(schema_version=1, revision=revision, deleted=True)
        self.mutate(credential, erase, any_size=True)
