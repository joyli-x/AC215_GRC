"""MS3 additions to the evaluation tooling: technical-term recall, context terms for Whisper,
the Audacity label converter, and the threshold sweep with leave-one-speaker-out."""
import json
import shutil
import sys
import types
from pathlib import Path

import pytest

EVAL_DIR = Path(__file__).resolve().parents[1] / "eval"
sys.path.insert(0, str(EVAL_DIR))

import asr_dump  # noqa: E402  # pyright: ignore[reportMissingImports]
import audacity_to_labels  # noqa: E402  # pyright: ignore[reportMissingImports]
import audio_eval  # noqa: E402  # pyright: ignore[reportMissingImports]
import experiments  # noqa: E402  # pyright: ignore[reportMissingImports]
import sweep  # noqa: E402  # pyright: ignore[reportMissingImports]

from conftest import FIXTURES  # noqa: E402

FIXTURE_LABEL = json.loads((FIXTURES / "labels" / "fake_whisperx_output.labels.json").read_text())


# ---------------------------------------------------------------- technical terms

def test_term_hits_counts_correct_terms_only():
    hyp = "such as uh k nearest neighbor uh linear regression or um random forest"
    assert audio_eval.term_hits(["k-nearest neighbor", "random forest", "XGBoost"], hyp) == 2
    assert audio_eval.term_hits(["k-nearest neighbor"], "such as uh Kenya's neighbor") == 0


def test_term_hits_needs_whole_words():
    assert audio_eval.term_hits(["SQL"], "we used PostgreSQL") == 0
    assert audio_eval.term_hits(["SQL"], "we used SQL daily") == 1


def test_evaluate_clip_reports_term_recall_only_when_labelled():
    pred = {"transcript": "we tried random forest", "warnings": [],
            "metrics": {"pauses": [], "filler_words": [], "speaking_rate_wpm": None}}
    row = audio_eval.evaluate_clip(pred, {"clip": "c", "terms": ["random forest", "XGBoost"]})
    assert (row["terms_true"], row["terms_matched"], row["term_recall"]) == (2, 1, 0.5)
    assert audio_eval.evaluate_clip(pred, {"clip": "c"})["term_recall"] is None


def test_summary_pools_term_recall_across_clips():
    rows = [{"clip": "a", "terms_matched": 1, "terms_true": 2, "wpm": None},
            {"clip": "b", "terms_matched": 3, "terms_true": 3, "wpm": None},
            {"clip": "c", "terms_matched": None, "terms_true": None, "wpm": None}]
    assert experiments.summarize(rows, [], [])["term_recall"] == 0.8      # 4 of 5, not mean of ratios


def test_load_terms_handles_commas_comments_and_duplicates(tmp_path):
    f = tmp_path / "terms.txt"
    f.write_text("# vocabulary\nrandom forest, XGBoost\nxgboost   # duplicate\n\nA/B test\n")
    assert asr_dump.load_terms(f) == ["random forest", "XGBoost", "A/B test"]


def test_long_term_lists_are_capped(tmp_path):
    f = tmp_path / "terms.txt"
    f.write_text("\n".join(f"term{i}" for i in range(100)))
    assert len(asr_dump.load_terms(f)) == asr_dump.MAX_TERMS


def test_prompt_puts_terms_first_so_filler_examples_survive_truncation():
    prompt = asr_dump.build_prompt(asr_dump.DEFAULT_PROMPT, ["random forest", "XGBoost"])
    assert prompt.startswith("Terms: random forest, XGBoost.")
    assert prompt.endswith(asr_dump.DEFAULT_PROMPT)                 # Whisper keeps the end
    assert asr_dump.build_prompt(asr_dump.DEFAULT_PROMPT, []) == asr_dump.DEFAULT_PROMPT
    assert asr_dump.build_prompt(None, ["SQL"]) == "Terms: SQL."


def test_starter_vocabulary_file_loads():
    terms = asr_dump.load_terms(EVAL_DIR / "context_terms_ds.txt")
    assert "k-nearest neighbors" in terms and len(terms) >= 20


def test_only_labelled_picks_clip_names(tmp_path):
    (tmp_path / "a.labels.json").write_text(json.dumps({"clip": "yide_01"}))
    (tmp_path / "b.labels.json").write_text(json.dumps({"clip": "elizabeth_1"}))
    assert asr_dump.labelled_clip_names(tmp_path) == {"yide_01", "elizabeth_1"}


# ---------------------------------------------------------------- Audacity converter

AUDACITY = "1.10\t1.38\tp\n0.82\t0.82\tum\n4.30\t4.30\tLike\n6.00\t6.00\tp\n9.0\t9.0\tcough\n\\\t200.0\t5000.0\n"


def test_audacity_labels_become_pauses_and_fillers():
    pauses, fillers, skipped = audacity_to_labels.parse_audacity(AUDACITY)
    assert pauses == [[1.1, 1.38]]
    assert fillers == [{"text": "um", "t": 0.82}, {"text": "like", "t": 4.3}]
    assert len(skipped) == 2                      # a point marked "p" (no range) and "cough"


def test_audacity_offset_moves_everything():
    pauses, fillers, _ = audacity_to_labels.parse_audacity(AUDACITY, offset=0.233)
    assert pauses == [[1.333, 1.613]] and fillers[0]["t"] == 1.053


def test_audacity_cli_writes_a_valid_label_file(tmp_path):
    src = tmp_path / "labels.txt"
    src.write_text(AUDACITY)
    audacity_to_labels.main(["--audacity", str(src), "--clip", "yide_01", "--speaker", "yide",
                             "--transcript", "um  so like   we", "--terms", "random forest, SQL",
                             "--out-dir", str(tmp_path)])
    label = json.loads((tmp_path / "yide_01.labels.json").read_text())
    assert label["speaker"] == "yide" and label["transcript"] == "um so like we"
    assert label["terms"] == ["random forest", "SQL"] and label["pauses"] == [[1.1, 1.38]]
    with pytest.raises(SystemExit, match="already exists"):
        audacity_to_labels.main(["--audacity", str(src), "--clip", "yide_01", "--speaker", "yide",
                                 "--out-dir", str(tmp_path)])


# ---------------------------------------------------------------- sweep

@pytest.fixture
def two_speakers(tmp_path):
    """The fixture clip twice, as two speakers. Speaker b's annotator didn't count the
    0.32 s gap as a pause, so b's own best threshold is higher than a's."""
    aligned, labels = tmp_path / "aligned", tmp_path / "labels"
    aligned.mkdir(), labels.mkdir()
    for clip, speaker in (("clip_a", "a"), ("clip_b", "b")):
        shutil.copy(FIXTURES / "fake_whisperx_output.json", aligned / f"{clip}.json")
        label = {**FIXTURE_LABEL, "clip": clip, "speaker": speaker}
        if speaker == "b":
            label["pauses"] = [p for p in label["pauses"] if p != [6.98, 7.3]]
        (labels / f"{clip}.labels.json").write_text(json.dumps(label))
    return aligned, labels, tmp_path / "sweeps"


def test_sweep_finds_the_threshold_that_matches_the_labels(two_speakers):
    aligned, labels, out = two_speakers
    s = sweep.run_sweep(aligned, labels, {"pause_min_s": ["0.2", "0.3", "0.35"]}, "pause_f1", out)
    by = {r["setting"]["pause_min_s"]: r["scores"]["pause_f1"] for r in s["results"]}
    assert by[0.3] > by[0.2]                                  # 0.2 adds a false pause (0.28 s gap)
    assert s["summary"]["best_setting"] in ({"pause_min_s": 0.3}, {"pause_min_s": 0.35})
    assert {p.name for p in s["out_dir"].iterdir()} == {"results.csv", "per_speaker.csv", "summary.json"}


def test_leave_one_speaker_out_chooses_without_the_held_out_person(two_speakers):
    aligned, labels, out = two_speakers
    s = sweep.run_sweep(aligned, labels, {"pause_min_s": ["0.2", "0.3", "0.35"]}, "pause_f1", out)
    folds = {f["held_out"]: f for f in s["summary"]["leave_one_speaker_out"]}
    assert set(folds) == {"a", "b"}
    assert folds["b"]["chosen_setting"] == {"pause_min_s": 0.3}    # chosen from a's labels only
    assert folds["a"]["chosen_setting"] == {"pause_min_s": 0.35}   # chosen from b's labels only
    assert all(f["gap"] >= 0 for f in folds.values())              # never beats the person's own best


def test_sweep_without_labelled_parts_fails_clearly(two_speakers):
    aligned, labels, out = two_speakers
    for p in labels.glob("*.json"):
        label = json.loads(p.read_text())
        label.pop("pauses"), label.pop("fillers")
        p.write_text(json.dumps(label))
    with pytest.raises(SystemExit, match="label pauses and/or fillers"):
        sweep.run_sweep(aligned, labels, {"pause_min_s": ["0.3"]}, "pause_f1", out)


def test_grid_parsing_types_and_validation():
    assert sweep.settings({"pause_min_s": ["0.2", "0.3"], "markers_require_context": ["false"]}) == [
        {"pause_min_s": 0.2, "markers_require_context": False},
        {"pause_min_s": 0.3, "markers_require_context": False}]
    with pytest.raises(SystemExit):
        sweep.parse_grid(["not_a_setting=1,2"])


def test_wandb_sweep_replays_every_setting(two_speakers, monkeypatch):
    aligned, labels, out = two_speakers
    s = sweep.run_sweep(aligned, labels, {"pause_min_s": ["0.2", "0.3"]}, "pause_f1", out)
    logged, sweep_cfg = [], {}
    queue = [{"pause_min_s": 0.2}, {"pause_min_s": 0.3}]

    class Run:
        def __init__(self, config=None):
            self.config, self.summary = config or {}, {}
        def log(self, d):
            logged.append(d)
        def finish(self):
            pass

    mod = types.ModuleType("wandb")
    mod.sweep = lambda cfg, project=None, entity=None: (sweep_cfg.update(cfg), "sweep123")[1]
    mod.init = lambda **kw: Run(queue.pop(0) if kw.get("job_type") == "audio-sweep" else kw.get("config"))
    def agent(sweep_id, function, count, **kw):
        for _ in range(count):
            function()
    mod.agent = agent
    mod.Table = lambda columns, data: {"columns": columns, "data": data}
    monkeypatch.setitem(sys.modules, "wandb", mod)

    assert sweep.log_wandb_sweep(s, {"pause_min_s": ["0.2", "0.3"]}, "pause_f1", "p") == "sweep123"
    assert sweep_cfg["method"] == "grid" and sweep_cfg["parameters"]["pause_min_s"]["values"] == [0.2, 0.3]
    assert sum("pause_f1" in d for d in logged) == 2               # one run per setting
    assert any("leave_one_speaker_out" in d for d in logged)


def test_new_metrics_do_not_break_the_experiment_index(tmp_path):
    """Regression: adding term_recall to the summary once crashed every run's index.csv write."""
    aligned = tmp_path / "aligned"
    aligned.mkdir()
    shutil.copy(FIXTURES / "fake_whisperx_output.json", aligned / "fake_whisperx_output.json")
    labels = tmp_path / "labels"
    labels.mkdir()
    (labels / "f.labels.json").write_text(json.dumps({**FIXTURE_LABEL, "terms": ["backend"]}))
    run_dir = experiments.run_experiment("terms", aligned, labels, {}, experiments_dir=tmp_path / "exp")
    assert json.loads((run_dir / "summary.json").read_text())["term_recall"] == 1.0
    header = (tmp_path / "exp" / "index.csv").read_text().splitlines()[0].split(",")
    assert header == experiments.INDEX_COLUMNS


# ---------------------------------------------------------------- cost estimate

def test_cost_per_answer_arithmetic():
    import cost_estimate as ce
    c = ce.cost_per_answer(0.1, 60, vcpu=2, gib=4)                      # 6 billed seconds
    expected = 6 * (2 * ce.CPU_PER_VCPU_S + 4 * ce.MEM_PER_GIB_S) + ce.PER_REQUEST
    assert c["billed_s"] == 6.0 and c["usd"] == pytest.approx(expected)
    assert ce.cost_per_answer(0.1, 60, 2, 4, slowdown=3)["billed_s"] == 18.0
    assert ce.cost_per_answer(0.0, 60, 2, 4)["billed_s"] == ce.MIN_BILLED_S


def test_cost_reads_measured_runs():
    import cost_estimate as ce
    r = ce.load_run(EVAL_DIR / "aligned" / "base_prompt")
    assert r["model"] == "base" and 0 < r["s_per_audio_s"] < 1


# ---------------------------------------------------------------- term extraction

def test_extractor_finds_known_and_term_shaped_words():
    import extract_terms as ex
    text = ("We use PyTorch and XGBoost on GCP; k nearest neighbors and random-forest baselines; "
            "SQL daily, some C++. Fluent in Python/R. Based in the US, PhD preferred, GPA 3.9.")
    terms = ex.extract([text])
    for t in ("PyTorch", "XGBoost", "GCP", "k-nearest neighbors", "random forest", "SQL", "C++", "Python", "R"):
        assert t in terms, t
    for t in ("US", "PhD", "GPA"):
        assert t not in terms, t


def test_extractor_ignores_urls_emails_and_lowercase_r():
    import extract_terms as ex
    terms = ex.extract(["See careers.example.com/jobs/123 or mail jobs@example.com. r is a letter; rare words."])
    assert not any("." in t or "@" in t for t in terms) and "R" not in terms


def test_extractor_drops_fragments_covered_by_longer_terms_and_ranks_by_frequency():
    import extract_terms as ex
    terms = ex.extract(["A/B test design. A/B test analysis. SQL. SQL. SQL."])
    assert "A/B" not in terms and terms[0] == "SQL" and "A/B test" in terms
    assert len(ex.extract(["SQL"] * 3 + [" ".join(f"Tool{i}X" for i in range(100))], max_terms=5)) == 5


def test_real_job_description_gives_a_sensible_vocabulary(tmp_path):
    import extract_terms as ex
    jd = EVAL_DIR.parents[1] / "interview-rag" / "examples" / "airbnb_data_scientist_jd.txt"
    out = tmp_path / "terms.txt"
    ex.main(["--text", str(jd), "--out", str(out)])
    terms = asr_dump.load_terms(out)                                # the file asr_dump will read
    assert {"SQL", "Python", "causal inference", "LLM"} <= set(terms)
    assert not any("airbnb.com" in t for t in terms)
