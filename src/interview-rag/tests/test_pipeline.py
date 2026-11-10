import gzip
import json
from pathlib import Path

import pytest

from bank_workflow import ensure_embeddings, prepare_bank


def test_changed_embedding_input_cannot_reuse_stale_vector():
    root = Path(__file__).resolve().parents[1]
    base = json.loads(gzip.decompress((root / "data/questions-v1.json.gz").read_bytes()))
    catalog = json.loads((root / "data/company_catalog.json").read_text())
    candidate = prepare_bank(base, catalog)
    candidate["questions"][0]["question_text"] = "A changed embedding input"
    with pytest.raises(ValueError, match="credentials"):
        ensure_embeddings(candidate, base)


def test_vertex_pipeline_compiles_with_artifact_dependencies(tmp_path):
    pytest.importorskip("kfp")
    from kfp import compiler
    from vertex_pipeline import build_pipeline
    image = "us-central1-docker.pkg.dev/test/grc/rag@sha256:" + "a" * 64
    path = tmp_path / "pipeline.json"
    compiler.Compiler().compile(pipeline_func=build_pipeline(image), package_path=str(path))
    spec = json.loads(path.read_text())
    tasks = spec["root"]["dag"]["tasks"]
    assert len(tasks) == 3
    assert tasks["embeddings"]["dependentTasks"] == ["preprocess"]
    assert tasks["evaluate-bank"]["dependentTasks"] == ["embeddings"]
    assert tasks["evaluate-bank"]["inputs"]["parameters"]["generation_model"]["componentInputParameter"] == "generation_model"
    assert not tasks["evaluate-bank"].get("cachingOptions", {}).get("enableCache", False)
    containers = spec["deploymentSpec"]["executors"]
    assert all(e["container"]["image"] == image for e in containers.values())
    assert "offline" not in path.read_text()
    with pytest.raises(ValueError, match="immutable"):
        build_pipeline("example:latest")
