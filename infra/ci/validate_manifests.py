"""Validate rendered native Kubernetes objects against strict bundled API schemas, offline."""
from pathlib import Path
import sys

import kubernetes_validate

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "k8s"))
from render import manifests  # noqa: E402


if __name__ == "__main__":
    data = manifests("test-project", "us-central1", "grc", "a" * 40, domain="interview.example.org")
    native, custom = 0, []
    for obj in data["items"]:
        if obj["apiVersion"] in {"networking.gke.io/v1", "networking.gke.io/v1beta1", "cloud.google.com/v1"}:
            custom.append(obj["kind"])
            continue
        kubernetes_validate.validate(obj, "1.34.0", strict=True)
        native += 1
    print(f"Validated {native} native Kubernetes resources against strict v1.34 schemas.")
    print(f"GKE custom resources require server-side validation on the target cluster: {', '.join(custom)}")
