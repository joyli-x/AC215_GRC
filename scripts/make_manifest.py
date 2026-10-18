"""Dataset version manifest for fixtures/ (our lightweight alternative to DVC).

In plain terms: this writes down a fingerprint (SHA-256 hash) of every test
clip and label file, plus a version name like "v1". If anyone edits, adds,
or deletes a file, the fingerprints stop matching, so we always know exactly
which data an experiment was run on.

Usage (from the repo root, no extra packages needed):
  python scripts/make_manifest.py --version v1 --notes "5 team clips, first labels"
  python scripts/make_manifest.py --check        # exit code 1 if data changed
  python scripts/make_manifest.py --root src/interview-rag/data --version questions-v1   # another data folder

Rule: if the data changes, you must bump the version (v1 -> v2). The script
refuses to overwrite a manifest with the same version but different content.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
FIXTURES = REPO_ROOT / "fixtures"
MANIFEST = FIXTURES / "MANIFEST.json"
SKIP = {"MANIFEST.json", ".gitkeep", ".DS_Store"}
SKIP_PREFIXES = ("example_",)  # generated sample outputs, not data


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def scan(root: Path = FIXTURES) -> list[dict]:
    files = []
    for p in sorted(root.rglob("*")):
        if (p.is_file() and p.name not in SKIP and not p.name.startswith(".")
                and not p.name.startswith(SKIP_PREFIXES)):
            rel = p.relative_to(root).as_posix()
            files.append({
                "path": rel,
                "kind": rel.split("/")[0] if "/" in rel else "fixture",
                "bytes": p.stat().st_size,
                "sha256": sha256(p),
            })
    return files


def dataset_hash(files: list[dict]) -> str:
    """One fingerprint for the whole dataset: changes if any file changes."""
    joined = "\n".join(f"{f['path']}:{f['sha256']}" for f in files)
    return hashlib.sha256(joined.encode()).hexdigest()[:16]


def diff(old: list[dict], new: list[dict]) -> list[str]:
    o = {f["path"]: f["sha256"] for f in old}
    n = {f["path"]: f["sha256"] for f in new}
    lines = [f"  added:   {p}" for p in n.keys() - o.keys()]
    lines += [f"  removed: {p}" for p in o.keys() - n.keys()]
    lines += [f"  changed: {p}" for p in o.keys() & n.keys() if o[p] != n[p]]
    return sorted(lines)


def load_manifest(path: Path = MANIFEST) -> dict | None:
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--version", help="dataset version name to write, e.g. v1")
    ap.add_argument("--notes", default="", help="what changed in this version")
    ap.add_argument("--check", action="store_true", help="verify files match the manifest")
    ap.add_argument("--root", type=Path, default=FIXTURES,
                    help="data folder to fingerprint, relative to the repo root (default: fixtures)")
    args = ap.parse_args()

    root = args.root if args.root.is_absolute() else REPO_ROOT / args.root
    manifest_path = root / "MANIFEST.json"
    files = scan(root)
    current = dataset_hash(files)
    existing = load_manifest(manifest_path)

    if args.check:
        if existing is None:
            print("No MANIFEST.json yet. Create one with --version v1.")
            return 1
        if existing["dataset_hash"] == current:
            print(f"OK: {root.relative_to(REPO_ROOT)} matches dataset {existing['dataset_version']} ({current}).")
            return 0
        print(f"MISMATCH: {root.relative_to(REPO_ROOT)} changed since {existing['dataset_version']}:")
        print("\n".join(diff(existing["files"], files)))
        print("Bump the version: python scripts/make_manifest.py --version vN --notes '...'")
        return 1

    if not args.version:
        ap.error("--version is required when writing a manifest (or use --check)")
    if existing and existing["dataset_version"] == args.version and existing["dataset_hash"] != current:
        print(f"Refusing: data changed but version is still {args.version}. Use a new version name.")
        print("\n".join(diff(existing["files"], files)))
        return 1

    manifest = {
        "dataset_version": args.version,
        "dataset_hash": current,
        "created_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "notes": args.notes,
        "file_count": len(files),
        "files": files,
    }
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {manifest_path.relative_to(REPO_ROOT)}: {args.version}, {len(files)} files, hash {current}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
