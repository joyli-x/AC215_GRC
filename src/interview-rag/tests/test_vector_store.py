"""ChromaDB retrieval must return the same questions and similarities as the in-memory path."""

import math
import random

import chromadb
import pytest

import main
import vector_store

ROLES = ["data_scientist", "backend_engineer", "nurse"]


def fake_bank(n=60, dim=16, seed=0):
    rng = random.Random(seed)
    questions = []
    for i in range(n):
        role = "generic" if i % 4 == 0 else ROLES[i % len(ROLES)]
        questions.append({
            "question_id": f"q{i:03d}", "question_text": f"question {i}", "question_type": "behavioral",
            "role_families": [role], "competencies": ["c"], "seniority": ["entry"],
            "source_type": "test", "embedding": [rng.uniform(-1, 1) for _ in range(dim)],
        })
    return {"metadata": {"version": "test-v1", "embedding_model": "fake", "embedding_dimension": dim},
            "questions": questions}


@pytest.fixture
def collection():
    client = chromadb.EphemeralClient()
    bank = fake_bank()
    col = vector_store.load_bank(client, bank, {"data_version": "test-v1", "data_hash": "abc"}, reset=True)
    yield bank, col
    client.delete_collection(col.name)


def in_memory(bank, query_vectors, roles):
    out = {}
    for item in bank["questions"]:
        item_roles = set(item["role_families"])
        if roles and not ("generic" in item_roles or item_roles & set(roles)):
            continue
        out[item["question_id"]] = [main._cosine(v, item) for v in query_vectors]
    return out


@pytest.mark.parametrize("roles", [["data_scientist"], ["data_scientist", "nurse"], []])
def test_chroma_matches_in_memory(collection, roles):
    bank, col = collection
    rng = random.Random(1)
    queries = [[rng.uniform(-1, 1) for _ in range(16)] for _ in range(3)]
    expected = in_memory(bank, queries, roles)
    got = vector_store.dense_similarities(col, queries, roles)
    assert got.keys() == expected.keys()
    for qid in expected:
        for a, b in zip(got[qid], expected[qid]):
            assert math.isclose(a, b, abs_tol=1e-5)


def test_collection_records_data_version(collection):
    _, col = collection
    assert col.count() == 60
    assert col.metadata["data_version"] == "test-v1" and col.metadata["data_hash"] == "abc"
    assert col.get(ids=["q001"], include=["metadatas"])["metadatas"][0]["role__backend_engineer"] is True


def test_release_loader_preserves_previous_collection_for_rollback(monkeypatch):
    client = chromadb.EphemeralClient()
    bank = fake_bank(n=4)
    collections = []
    try:
        monkeypatch.setenv("CHROMA_COLLECTION_SUFFIX", "old-commit")
        previous = vector_store.load_bank(client, bank, {"data_hash": "old"}, reset=True)
        collections.append(previous.name)
        monkeypatch.setenv("CHROMA_COLLECTION_SUFFIX", "new-commit")
        updated = fake_bank(n=2)
        updated["questions"][0]["question_text"] = "updated question"
        current = vector_store.load_bank(client, updated, {"data_hash": "new"}, reset=True)
        collections.append(current.name)
        assert previous.name != current.name
        assert current.count() == 2
        # A reset for the new release must leave the running/rollback revision usable.
        monkeypatch.setenv("CHROMA_COLLECTION_SUFFIX", "old-commit")
        restored = client.get_collection(vector_store.collection_name(bank["metadata"]), embedding_function=None)
        assert restored.count() == 4
        assert restored.get(ids=["q000"])["documents"] == ["question 0"]
        assert restored.metadata["data_hash"] == "old"
    finally:
        for name in collections:
            client.delete_collection(name)
