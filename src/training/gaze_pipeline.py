"""Vertex AI Pipeline for the gaze classifier: build table -> train configs in parallel -> gate.

  build_table ──┬── train gaze.yaml ──────────────────────────────┐
                ├── train gaze_blendshapes_balanced.yaml ─────────┼── promotion gate ── CANDIDATE.json
                └── train gaze_blendshapes_balanced_targets.yaml ─┘     (only if a model passes)

Every step runs in the training image (the same one submit.sh builds) through gaze_tasks.py, and
reads/writes Cloud Storage through Vertex's /gcs/ mount. Use run_pipeline.sh rather than calling
this directly: it checks for uncommitted changes, builds and pushes the image, then submits.

  uv run --with kfp --with google-cloud-aiplatform python gaze_pipeline.py --image IMAGE --compile-only
  uv run --with kfp --with google-cloud-aiplatform python gaze_pipeline.py --image IMAGE --submit \\
      --inputs-version v5
"""
# no `from __future__ import annotations`: kfp reads the component signatures' real types
import argparse
import json
from datetime import datetime, timezone
from pathlib import Path

from kfp import compiler, dsl

DEFAULT_CONFIGS = ["configs/gaze.yaml", "configs/gaze_blendshapes_balanced.yaml",
                   "configs/gaze_blendshapes_balanced_targets.yaml"]
TASK = ["python", "gaze_tasks.py"]   # the training image puts its venv on PATH and works from /app


def make_pipeline(image: str, configs: list[str], wandb_secret: str, wandb_entity: str, git_commit: str):
    @dsl.container_component
    def build_table(inputs: str, run_root: str):
        return dsl.ContainerSpec(image=image, command=TASK,
                                 args=["build-table", "--inputs", inputs, "--run-root", run_root])

    @dsl.container_component
    def train_config(run_root: str, config: str):
        return dsl.ContainerSpec(image=image, command=TASK,
                                 args=["train", "--run-root", run_root, "--config", config])

    @dsl.container_component
    def promotion_gate(run_root: str, registry: str):
        return dsl.ContainerSpec(image=image, command=TASK,
                                 args=["gate", "--run-root", run_root, "--registry", registry,
                                       "--configs", *configs])

    @dsl.pipeline(name="gaze-classifier",
                  description="Build the gaze table, train each config, and promote only a model that passes the gate")
    def gaze_pipeline(inputs: str, run_root: str, registry: str):
        table = build_table(inputs=inputs, run_root=run_root).set_display_name("build table")
        trains = []
        for cfg in configs:
            t = (train_config(run_root=run_root, config=cfg)
                 .after(table)
                 .set_display_name(f"train {Path(cfg).stem}")
                 .set_cpu_limit("4").set_memory_limit("16G"))
            for k, v in (("WANDB_SECRET", wandb_secret), ("WANDB_ENTITY", wandb_entity), ("GIT_COMMIT", git_commit)):
                if v:
                    t.set_env_variable(k, v)
            t.set_caching_options(False)
            trains.append(t)
        promotion_gate(run_root=run_root, registry=registry).after(*trains).set_display_name("promotion gate").set_env_variable("GIT_COMMIT", git_commit)

    return gaze_pipeline


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--image", required=True, help="training image URI (run_pipeline.sh builds it)")
    ap.add_argument("--project", default="ac215-peter")
    ap.add_argument("--region", default="us-central1")
    ap.add_argument("--bucket", default="ac215-grc-ml")
    ap.add_argument("--inputs-version", default="v1", help="folder under training/gaze/inputs/")
    ap.add_argument("--configs", nargs="+", default=DEFAULT_CONFIGS)
    ap.add_argument("--service-account", default="pipeline@ac215-peter.iam.gserviceaccount.com")
    ap.add_argument("--wandb-secret", default="projects/ac215-peter/secrets/wandb-api-key/versions/latest")
    ap.add_argument("--wandb-entity", default="benzyl")
    ap.add_argument("--git-commit", default="")
    ap.add_argument("--out", type=Path, default=Path("gaze_pipeline.json"))
    ap.add_argument("--compile-only", action="store_true")
    ap.add_argument("--submit", action="store_true")
    ap.add_argument("--wait", action="store_true", help="Wait for terminal success; failed runs exit nonzero")
    ap.add_argument("--run-info", type=Path, help="Write this invocation's job, run ID and manifest URI")
    args = ap.parse_args(argv)

    pipeline = make_pipeline(args.image, args.configs, args.wandb_secret, args.wandb_entity, args.git_commit)
    compiler.Compiler().compile(pipeline, str(args.out))
    print(f"compiled {args.out}")
    if args.compile_only or not args.submit:
        return

    from google.cloud import aiplatform

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    tag = f"{args.git_commit or 'nocommit'}-{stamp}"
    gcs = f"/gcs/{args.bucket}/training/gaze"
    params = {"inputs": f"{gcs}/inputs/{args.inputs_version}",
              "run_root": f"{gcs}/pipeline_runs/{tag}",
              "registry": f"{gcs}/registry"}
    aiplatform.init(project=args.project, location=args.region)
    job = aiplatform.PipelineJob(display_name=f"gaze-classifier-{tag}", template_path=str(args.out),
                                 pipeline_root=f"gs://{args.bucket}/pipelines/gaze", parameter_values=params,
                                 enable_caching=False)
    job.submit(service_account=args.service_account)
    if args.run_info:
        args.run_info.write_text(json.dumps({"job": job.resource_name, "run_id": tag, "image": args.image,
            "run_root": params["run_root"].replace("/gcs/", "gs://"), "git_commit": args.git_commit,
            "release_uri": (params["run_root"] + "/release.json").replace("/gcs/", "gs://")}, indent=2))
    print("submitted:", job.resource_name)
    print("run folder:", params["run_root"].replace("/gcs/", "gs://"))
    print(f"console:    https://console.cloud.google.com/vertex-ai/pipelines?project={args.project}")
    if args.wait:
        job.wait()


if __name__ == "__main__":
    main()
