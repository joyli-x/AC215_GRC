"""The training image is pushed to Artifact Registry, where a withdrawal can't reach: no training input may go in."""
from pathlib import Path

RULES = (Path(__file__).resolve().parents[1] / ".dockerignore").read_text().split("\n")


def test_training_inputs_stay_out_of_the_image():
    # app users' features and labels (ingest_sessions.py output, its .partial build, the scrub loop's report.json)
    for rule in ("inputs_*/", "*.partial/", "report.json", "**/ingest_report.json", "**/*.parquet", "**/*.csv",
                 "approved_sessions.json", ".git/"):
        assert rule in RULES, rule
    # nothing re-admits them after the exclusions: the only exception is the example CSV in configs/
    assert [r for r in RULES if r.startswith("!")] == ["!configs/*.csv"]
