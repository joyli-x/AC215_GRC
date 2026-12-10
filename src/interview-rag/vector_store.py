"""ChromaDB storage for the question bank.

Each question is one chunk: its text is the document, its precomputed gemini-embedding-001
vector is stored as-is (no re-embedding), and its metadata carries the fields retrieval
filters on. The role gate runs inside ChromaDB as a metadata filter, and ChromaDB returns
the cosine distance of every remaining question to each query vector.

Chroma metadata values must be scalars, so role families are stored twice: as a
comma-joined string for display, and as one boolean flag per family for filtering.
"""

from __future__ import annotations

import os
from typing import Any

import chromadb

BATCH = 200


def collection_name(bank_metadata: dict[str, Any]) -> str:
    base = f"interview-{bank_metadata['version']}"
    suffix = os.environ.get("CHROMA_COLLECTION_SUFFIX", "")
    return f"{base}-{suffix}" if suffix else base


def client_from_env():
    host = os.environ.get("CHROMA_HOST")
    if not host:
        return None
    return chromadb.HttpClient(host=host, port=int(os.environ.get("CHROMA_PORT", "8000")))


def _role_flag(role: str) -> str:
    return f"role__{role}"


def _metadata(item: dict[str, Any]) -> dict[str, Any]:
    meta = {
        "question_type": item.get("question_type", ""),
        "source_type": item.get("source_type", ""),
        "role_families": ",".join(item.get("role_families", [])),
        "competencies": ",".join(item.get("competencies", [])),
        "seniority": ",".join(item.get("seniority", [])),
    }
    for role in item.get("role_families", []):
        meta[_role_flag(role)] = True
    for company in item.get("company_tags", []):
        meta[f"company__{company}"] = True
    return meta


def load_bank(client, bank: dict[str, Any], data_version: dict[str, str], reset: bool = False):
    """Create (or reuse) the collection for this bank version and upsert every question."""
    name = collection_name(bank["metadata"])
    if reset:
        try:
            client.delete_collection(name)
        except Exception:
            pass
    collection = client.get_or_create_collection(
        name=name,
        embedding_function=None,  # vectors come from the bank file
        metadata={
            "hnsw:space": "cosine",
            "hnsw:search_ef": 2000,  # larger than the bank, so search is effectively exact
            "bank_version": bank["metadata"]["version"],
            "embedding_model": bank["metadata"].get("embedding_model") or "",
            "embedding_dimension": int(bank["metadata"].get("embedding_dimension") or 0),
            **data_version,
        },
    )
    questions = bank["questions"]
    for start in range(0, len(questions), BATCH):
        part = questions[start:start + BATCH]
        collection.upsert(
            ids=[q["question_id"] for q in part],
            embeddings=[q["embedding"] for q in part],
            documents=[q["question_text"] for q in part],
            metadatas=[_metadata(q) for q in part],
        )
    return collection


def role_filter(roles: list[str]) -> dict[str, Any] | None:
    """Questions for any of these roles, plus generic ones. None means no filter."""
    if not roles:
        return None
    clauses = [{_role_flag(r): True} for r in [*roles, "generic"]]
    return {"$or": clauses} if len(clauses) > 1 else clauses[0]


def dense_similarities(collection, query_vectors: list[list[float]], roles: list[str], company: str | None = None) -> dict[str, list[float]]:
    """question_id -> cosine similarity to each query vector, for every question passing the role filter."""
    where = role_filter(roles)
    if company:
        company_clause = {f"company__{company}": True}
        where = {"$and": [where, company_clause]} if where else company_clause
    eligible = collection.get(where=where, include=[])["ids"]
    if not eligible:
        return {}
    result = collection.query(query_embeddings=query_vectors, n_results=len(eligible), where=where,
                              include=["distances"])
    sims: dict[str, list[float]] = {qid: [0.0] * len(query_vectors) for qid in eligible}
    for qi, (ids, distances) in enumerate(zip(result["ids"], result["distances"])):
        for qid, distance in zip(ids, distances):
            sims[qid][qi] = 1.0 - distance  # cosine distance -> similarity
    return sims
