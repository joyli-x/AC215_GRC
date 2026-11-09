"""Reproducible preprocessing and embedding reuse for the company practice bank."""
from __future__ import annotations

import argparse
import copy
import gzip
import hashlib
import json
import math
from pathlib import Path


def read_bytes(uri):
    if str(uri).startswith("gs://"):
        from google.cloud import storage
        bucket, name = str(uri)[5:].split("/", 1)
        return storage.Client().bucket(bucket).blob(name).download_as_bytes()
    return Path(uri).read_bytes()


def validate_bank(bank, require_embeddings=True):
    questions = bank.get("questions", [])
    if not questions:
        raise ValueError("Empty question bank")
    ids, texts = set(), set()
    dim = bank["metadata"]["embedding_dimension"]
    for q in questions:
        qid, text = q["question_id"], " ".join(q["question_text"].lower().split())
        if not text or qid in ids or text in texts:
            raise ValueError(f"Empty or duplicate question: {qid}")
        ids.add(qid)
        texts.add(text)
        if not q.get("source_url") or not q.get("role_families"):
            raise ValueError(f"Missing provenance or roles: {qid}")
        if require_embeddings:
            vector = q.get("embedding", [])
            if (len(vector) != dim or any(not isinstance(v, (int, float)) or not math.isfinite(v) for v in vector)
                    or not any(vector)):
                raise ValueError(f"Invalid embedding: {qid}")
    for company, config in bank.get("companies", {}).items():
        refs = [q["question_id"] for q in config["questions"]]
        if len(refs) != len(set(refs)) or not set(refs) <= ids or not config.get("guidance_url"):
            raise ValueError(f"Invalid company catalog: {company}")
        actual = {q["question_id"] for q in questions if company in q.get("company_tags", [])}
        if actual != set(refs):
            raise ValueError(f"Company membership mismatch: {company}")


def prepare_bank(base, catalog, version="questions-v2"):
    bank = copy.deepcopy(base)
    by_id = {q["question_id"]: q for q in bank["questions"]}
    for q in bank["questions"]:
        q["company_tags"] = []
        q["company_competencies"] = {}
    bank["companies"] = copy.deepcopy(catalog["companies"])
    for company, config in bank["companies"].items():
        for entry in config["questions"]:
            q = by_id[entry["question_id"]]
            q["company_tags"].append(company)
            q["company_competencies"][company] = entry["competency"]
    bank["metadata"].update(version=version, company_catalog_version=catalog["version"],
                            company_question_counts={k: len(v["questions"]) for k, v in bank["companies"].items()})
    validate_bank(bank, require_embeddings=False)
    return bank


def ensure_embeddings(bank, cache=None, project=None, location="global"):
    """Reuse only vectors with an identical embedding input and model/dimension."""
    from build_question_bank import embedding_text, embed_items
    meta = bank["metadata"]
    cache = cache or bank
    compatible = all(cache["metadata"].get(k) == meta.get(k) for k in ("embedding_model", "embedding_dimension"))
    vectors = {embedding_text(q): q for q in cache["questions"] if q.get("embedding")} if compatible else {}
    missing = []
    for q in bank["questions"]:
        cached = vectors.get(embedding_text(q))
        if cached:
            q["embedding"] = cached["embedding"]
            q["embedding_norm"] = cached.get("embedding_norm")
        else:
            missing.append(q)
    if missing:
        if not project:
            raise ValueError("New embedding inputs require --project and Vertex AI credentials")
        embed_items(missing, project, location, meta["embedding_model"], meta["embedding_dimension"])
    validate_bank(bank)
    bank["metadata"]["embedding_reused_count"] = len(bank["questions"]) - len(missing)
    bank["metadata"]["embedding_created_count"] = len(missing)
    bank["metadata"]["content_sha256"] = hashlib.sha256(json.dumps(
        {"questions": bank["questions"], "companies": bank.get("companies", {})}, sort_keys=True).encode()).hexdigest()
    return bank


def write_bank(bank, path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(gzip.compress(json.dumps(bank, sort_keys=True, separators=(",", ":")).encode(), mtime=0))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", default="data/questions-v1.json.gz")
    parser.add_argument("--catalog", default="data/company_catalog.json")
    parser.add_argument("--output", default="data/questions-v2.json.gz")
    parser.add_argument("--project")
    args = parser.parse_args()
    raw = read_bytes(args.base)
    base = json.loads(gzip.decompress(raw))
    bank = prepare_bank(base, json.loads(read_bytes(args.catalog)))
    bank["metadata"]["base_sha256"] = hashlib.sha256(raw).hexdigest()
    bank = ensure_embeddings(bank, base, args.project)
    write_bank(bank, args.output)
    print(json.dumps(bank["metadata"], indent=2))


if __name__ == "__main__":
    main()
