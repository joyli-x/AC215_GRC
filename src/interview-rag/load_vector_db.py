"""Load the question bank into ChromaDB (one question = one chunk, vectors reused from the bank file).

usage: python load_vector_db.py [--reset]
env:   QUESTION_BANK_URI (local .json.gz), CHROMA_HOST, CHROMA_PORT
The collection is named after the bank version and stores the data version and hash from
data/MANIFEST.json, so every query can be traced to the exact data it ran on.
"""

import argparse
import gzip
import json
import logging
import os
import sys
import time
from pathlib import Path

import vector_store

log = logging.getLogger("load_vector_db")


def data_version(bank_path: Path) -> dict[str, str]:
    manifest_path = bank_path.parent / "MANIFEST.json"
    if not manifest_path.exists():
        return {"data_version": "unversioned", "data_hash": ""}
    manifest = json.loads(manifest_path.read_text())
    return {"data_version": manifest["dataset_version"], "data_hash": manifest["dataset_hash"]}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    parser.add_argument("--reset", action="store_true", help="drop and rebuild the collection")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    logging.getLogger("httpx").setLevel(logging.WARNING)

    bank_path = Path(os.environ.get("QUESTION_BANK_URI", "data/questions-v1.json.gz"))
    bank = json.loads(gzip.decompress(bank_path.read_bytes()).decode("utf-8"))
    version = data_version(bank_path)
    log.info("bank %s: %d questions, %s, data %s (%s)", bank_path, len(bank["questions"]),
             bank["metadata"]["version"], version["data_version"], version["data_hash"])

    client = vector_store.client_from_env()
    if client is None:
        log.error("CHROMA_HOST is not set")
        return 1
    for attempt in range(30):  # ChromaDB may still be starting
        try:
            client.heartbeat()
            break
        except Exception:
            time.sleep(2)
    else:
        log.error("ChromaDB at %s is not reachable", os.environ.get("CHROMA_HOST"))
        return 1

    name = vector_store.collection_name(bank["metadata"])
    existing = {c.name for c in client.list_collections()}
    if name in existing and not args.reset:
        collection = client.get_collection(name)
        if collection.metadata.get("data_hash") == version["data_hash"] and collection.count() == len(bank["questions"]):
            log.info("collection %s already loaded (%d chunks, data %s); nothing to do",
                     name, collection.count(), version["data_version"])
            return 0
        log.info("collection %s is stale; rebuilding", name)
        args.reset = True

    start = time.time()
    collection = vector_store.load_bank(client, bank, version, reset=args.reset)
    log.info("loaded %d chunks into %s in %.1fs (embedding model %s, %s-d, cosine)", collection.count(), name,
             time.time() - start, bank["metadata"].get("embedding_model"), bank["metadata"].get("embedding_dimension"))
    return 0


if __name__ == "__main__":
    sys.exit(main())
