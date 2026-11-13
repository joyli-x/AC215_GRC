"""Estimate the Cloud Run cost of analysing one answer, from measured asr_dump runs.

  uv run python eval/cost_estimate.py eval/aligned/base_prompt eval/aligned/smallen_prompt

For each run folder it reads run_info.json: seconds spent per second of audio (transcription +
alignment, measured) and peak memory. Cost per answer = billed seconds x (vCPUs x CPU rate +
GiB x memory rate) + the per-request fee, using the audio service's Cloud Run size (deploy.sh).

Defaults are Cloud Run request-based billing in Tier 1 regions such as us-central1 (check
https://cloud.google.com/run/pricing before quoting). --slowdown scales the measured laptop
time to the cloud CPU (e.g. 3 if the cloud machine is 3x slower); measure it once on Cloud Run
from the logs (audio logs duration_ms per stage) and use that number.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

CPU_PER_VCPU_S = 0.000024      # USD, request-based billing, Tier 1, active time
MEM_PER_GIB_S = 0.0000025      # USD
PER_REQUEST = 0.40 / 1_000_000  # USD
MIN_BILLED_S = 0.1             # Cloud Run rounds billable time up to 100 ms


def load_run(run_dir: Path) -> dict:
    info = json.loads((run_dir / "run_info.json").read_text(encoding="utf-8"))
    clips = info["clips"].values()
    runtime = sum(c["runtime_s"] for c in clips)
    audio = sum(c["duration_s"] for c in clips)
    return {"run": run_dir.name, "model": info["asr"]["model"], "s_per_audio_s": runtime / audio,
            "peak_memory_mb": info.get("peak_memory_mb")}


def cost_per_answer(s_per_audio_s: float, answer_s: float, vcpu: float, gib: float,
                    slowdown: float = 1.0, overhead_s: float = 0.0) -> dict:
    billed = max(MIN_BILLED_S, s_per_audio_s * answer_s * slowdown + overhead_s)
    usd = billed * (vcpu * CPU_PER_VCPU_S + gib * MEM_PER_GIB_S) + PER_REQUEST
    return {"billed_s": round(billed, 2), "usd": usd, "per_1000_answers_usd": round(usd * 1000, 3)}


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("run_dirs", nargs="+", type=Path, help="asr_dump output folders (with run_info.json)")
    ap.add_argument("--answer-seconds", type=float, default=90.0, help="length of a typical answer")
    ap.add_argument("--vcpu", type=float, default=2.0, help="audio service CPUs (deploy.sh)")
    ap.add_argument("--gib", type=float, default=4.0, help="audio service memory (deploy.sh)")
    ap.add_argument("--slowdown", type=float, default=1.0, help="cloud CPU time / measured laptop time")
    ap.add_argument("--overhead-seconds", type=float, default=0.0,
                    help="per-request time outside transcription (ffmpeg, measuring stages)")
    args = ap.parse_args(argv)

    print(f"{args.answer_seconds:.0f} s answer, {args.vcpu:g} vCPU / {args.gib:g} GiB, slowdown x{args.slowdown:g}")
    print(f"{'run':<18}{'model':<10}{'s per audio s':>14}{'billed s':>10}{'USD/answer':>12}{'USD/1000':>10}{'peak MB':>9}")
    for d in args.run_dirs:
        r = load_run(d)
        c = cost_per_answer(r["s_per_audio_s"], args.answer_seconds, args.vcpu, args.gib,
                            args.slowdown, args.overhead_seconds)
        print(f"{r['run']:<18}{r['model']:<10}{r['s_per_audio_s']:>14.3f}{c['billed_s']:>10.2f}"
              f"{c['usd']:>12.5f}{c['per_1000_answers_usd']:>10.2f}{r['peak_memory_mb'] or '-':>9}")


if __name__ == "__main__":
    main()
