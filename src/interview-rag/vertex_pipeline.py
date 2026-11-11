"""Compile/submit a training-free Vertex AI preprocessing and evaluation pipeline."""
import argparse
import re

from kfp import compiler, dsl


def build_pipeline(image):
    if not re.fullmatch(r".+@sha256:[a-f0-9]{64}", image):
        raise ValueError("Use an immutable Artifact Registry image@sha256:digest")

    @dsl.container_component
    def preprocess(source_uri: str, project: str, bank: dsl.Output[dsl.Dataset]):
        return dsl.ContainerSpec(image=image, command=["python", "pipeline_tasks.py"],
            args=["prepare", "--input", source_uri, "--output", bank.path, "--project", project])

    @dsl.container_component
    def embeddings(project: str, location: str, source_uri: str,
                   prepared: dsl.Input[dsl.Dataset], bank: dsl.Output[dsl.Dataset]):
        return dsl.ContainerSpec(image=image, command=["python", "pipeline_tasks.py"],
            args=["embed", "--input", prepared.path, "--output", bank.path,
                  "--cache", source_uri, "--project", project, "--location", location])

    @dsl.container_component
    def evaluate_bank(project: str, location: str, source_uri: str, generation_model: str,
                      bank: dsl.Input[dsl.Dataset], report: dsl.Output[dsl.Artifact]):
        return dsl.ContainerSpec(image=image, command=["python", "pipeline_tasks.py"],
            args=["evaluate", "--input", bank.path, "--output", report.path,
                  "--cache", source_uri, "--project", project, "--location", location,
                  "--generation-model", generation_model])

    @dsl.pipeline(name="interview-rag-preprocess-evaluate")
    def pipeline(project: str, source_uri: str = "data/questions-v1.json.gz", location: str = "global",
                 generation_model: str = "gemini-3.8-flash"):
        prepared = preprocess(source_uri=source_uri, project=project)
        embedded = embeddings(project=project, location=location, source_uri=source_uri,
                              prepared=prepared.outputs["bank"])
        evaluated = evaluate_bank(project=project, location=location, source_uri=source_uri,
                                  bank=embedded.outputs["bank"], generation_model=generation_model)
        # A fresh successful live model run is evidence; never silently reuse a prior report.
        evaluated.set_caching_options(False)
        for task in (prepared, embedded, evaluated):
            task.set_cpu_limit("1").set_memory_limit("2Gi")
            task.set_env_variable("SOURCE_IMAGE", image)

    return pipeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--image", required=True)
    parser.add_argument("--output", default="outputs/rag-pipeline.json")
    parser.add_argument("--submit", action="store_true")
    parser.add_argument("--project", default="ac215-peter")
    parser.add_argument("--region", default="us-central1")
    parser.add_argument("--pipeline-root", default="gs://ac215-grc-ml/pipelines/interview-rag")
    parser.add_argument("--source-uri", default="data/questions-v1.json.gz")
    parser.add_argument("--service-account")
    parser.add_argument("--generation-model", default="gemini-3.8-flash")
    args = parser.parse_args()
    from pathlib import Path
    Path(args.output).parent.mkdir(parents=True, exist_ok=True)
    compiler.Compiler().compile(pipeline_func=build_pipeline(args.image), package_path=args.output)
    print(f"Compiled: {args.output}")
    if args.submit:
        from google.cloud import aiplatform
        aiplatform.init(project=args.project, location=args.region)
        job = aiplatform.PipelineJob(display_name="interview-rag-preprocess-evaluate",
            template_path=args.output, pipeline_root=args.pipeline_root,
            parameter_values={"project": args.project, "source_uri": args.source_uri, "location": "global",
                              "generation_model": args.generation_model},
            enable_caching=True)
        job.submit(service_account=args.service_account or f"pipeline@{args.project}.iam.gserviceaccount.com")
        print(f"Submitted: {job.resource_name}")


if __name__ == "__main__":
    main()
