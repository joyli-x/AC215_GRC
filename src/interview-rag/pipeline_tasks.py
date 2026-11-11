"""Container entry points for preprocessing, embeddings, and live evaluation."""
import argparse
import gzip
import json
import os
from pathlib import Path

from bank_workflow import read_bytes, prepare_bank, ensure_embeddings, write_bank


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("task", choices=["prepare", "embed", "evaluate"])
    parser.add_argument("--input", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument("--catalog", default="data/company_catalog.json")
    parser.add_argument("--cache", default="data/questions-v1.json.gz")
    parser.add_argument("--project", required=True)
    parser.add_argument("--location", default="global")
    parser.add_argument("--generation-model", default="gemini-3.8-flash")
    args = parser.parse_args()
    os.environ["GOOGLE_CLOUD_PROJECT"] = args.project
    os.environ["GOOGLE_CLOUD_LOCATION"] = args.location
    os.environ["GENERATION_MODEL"] = args.generation_model
    if args.task == "evaluate":
        from evaluate import evaluate
        report = evaluate(args.input, "live", baseline_path=args.cache)
        path = Path(args.output)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(report, indent=2) + "\n")
        print(json.dumps({"severity": "INFO", "service": "interview-rag", "stage": "pipeline_evaluation", **report["metrics"]}))
        if report["metrics"]["policy_pass_rate"] != 1:
            raise SystemExit("Live evaluation policy checks failed; candidate bank must not be deployed")
        return
    bank = json.loads(gzip.decompress(read_bytes(args.input)))
    if args.task == "prepare":
        bank = prepare_bank(bank, json.loads(read_bytes(args.catalog)))
    else:
        cache = json.loads(gzip.decompress(read_bytes(args.cache)))
        bank = ensure_embeddings(bank, cache, args.project, args.location)
    write_bank(bank, args.output)
    print(json.dumps({"severity": "INFO", "service": "interview-rag", "stage": args.task,
        "bank_version": bank["metadata"]["version"], "status": "ok"}))


if __name__ == "__main__":
    main()
