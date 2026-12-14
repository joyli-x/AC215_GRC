"""Render a Kubernetes List (JSON is valid Kubernetes YAML). No secrets are embedded.

GKE uses GCS for videos/learner memory and Postgres for history. No shared hostPath or SQLite.
Use --domain for public HTTPS, or port-forward the frontend for secure-context local recording.
"""
import argparse
import json
import os
import re


SERVICES = {"frontend": 3000, "api-service": 8000, "audio": 8000, "visual": 8000, "interview-rag": 8080}


def env(name, value):
    return {"name": name, "value": str(value)}


def secret(name, key, variable=None):
    return {"name": variable or key, "valueFrom": {"secretKeyRef": {"name": name, "key": key}}}


def resources(cpu, memory):
    return {"requests": {"cpu": cpu, "memory": memory, "ephemeral-storage": "1Gi"},
            "limits": {"memory": memory, "ephemeral-storage": "4Gi"}}


def probe(path, seconds=10, failures=3):
    return {"httpGet": {"path": path, "port": "http"}, "periodSeconds": seconds,
            "timeoutSeconds": 5, "failureThreshold": failures}


def manifests(project, region, repository, tag, namespace="grc", domain="", model_manifest="", release_id="", images_json=None):
    if not re.fullmatch(r"[a-z0-9][a-z0-9-]*", namespace):
        raise ValueError("Invalid namespace")
    if not tag or tag in {"latest", "local"}:
        raise ValueError("Use an immutable commit tag, not latest/local")
    prefix = f"{region}-docker.pkg.dev/{project}/{repository}"
    config_name, schema_name = "grc-config-" + tag[:12], "grc-schemas-" + tag[:12]
    if images_json:
        with open(images_json) as source:
            images = json.load(source)
        for service in SERVICES:
            if not re.fullmatch(re.escape(f"{prefix}/{service}") + r"@sha256:[a-f0-9]{64}", images.get(service, "")):
                raise ValueError(f"Missing immutable image digest for {service}")
    else:
        images = {name: f"{prefix}/{name}:{tag}" for name in SERVICES}
    objects = [{"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": namespace}}]

    def add(kind, name, **body):
        obj = {"apiVersion": "apps/v1" if kind in {"Deployment", "StatefulSet"} else "v1", "kind": kind,
               "metadata": {"name": name, "namespace": namespace}, **body}
        objects.append(obj)
        return obj

    config = {"RUNTIME_ENV": "kubernetes", "GOOGLE_CLOUD_PROJECT": project, "GOOGLE_CLOUD_LOCATION": "global",
              "SESSIONS_BUCKET": os.environ.get("SESSIONS_BUCKET", "ac215-grc-sessions"),
              # résumés, JDs and rounds: their own bucket, which only api-service can read (infra/gcp_setup.sh)
              "LEARNERS_BUCKET": os.environ.get("LEARNERS_BUCKET") or "ac215-grc-learners",
              "AUDIO_URL": "http://audio:8000", "VISUAL_URL": "http://visual:8000", "RAG_URL": "http://interview-rag:8080",
              "CHROMA_HOST": "chromadb", "CHROMA_PORT": "8000", "CHROMA_COLLECTION_SUFFIX": tag[:12], "MOCK": "0"}
    add("ConfigMap", config_name, data=config, immutable=True)
    sizes = {"frontend": ("250m", "256Mi"), "api-service": ("500m", "1Gi"), "audio": ("1", "4Gi"),
             "visual": ("1", "4Gi"), "interview-rag": ("500m", "2Gi")}
    for name, port in SERVICES.items():
        account = {"api-service": "api-service", "audio": "audio-service", "visual": "visual", "interview-rag": "interview-rag"}.get(name)
        sa = add("ServiceAccount", name)
        if account:
            sa["metadata"]["annotations"] = {"iam.gke.io/gcp-service-account": f"{account}@{project}.iam.gserviceaccount.com"}
        variables = [env("PORT", port), env("SESSIONS_DIR", "/tmp/sessions")]
        if name == "frontend":
            variables += [env("API_UPSTREAM", "http://api-service:8000")]
        if name == "api-service":
            variables += [secret("grc-database", "DATABASE_URL"), secret("grc-secrets", "GAZE_USER_HASH_SALT"),
                          env("FORWARDED_ALLOW_IPS", "*")]
        if name == "audio":
            variables += [env("SCHEMA_DIR", "/templates")]
        if name == "visual":
            variables += [env("GAZE_SERVING_MODE", "model" if model_manifest else "rule"),
                          env("GAZE_MODEL_MANIFEST", model_manifest)]
        readiness = "/ready" if name in {"api-service", "visual"} else "/health"
        if name == "frontend":
            readiness = "/"
        container = {"name": name, "image": images[name], "imagePullPolicy": "IfNotPresent",
                     "ports": [{"name": "http", "containerPort": port}],
                     "envFrom": [{"configMapRef": {"name": config_name}}], "env": variables,
                     "resources": resources(*sizes[name]),
                     "readinessProbe": probe(readiness),
                     "livenessProbe": probe("/live" if name == "api-service" else "/" if name == "frontend" else "/health", failures=6),
                     "startupProbe": probe(readiness, failures=90),
                     # The load balancer keeps sending a stopping pod requests for a few seconds after a scale-down
                     # or rollout: it keeps serving them, and only then gets SIGTERM.
                     "lifecycle": {"preStop": {"sleep": {"seconds": 20}}}}
        pod = {"serviceAccountName": name, "terminationGracePeriodSeconds": 900,
               "containers": [container]}
        if name == "audio":
            container["volumeMounts"] = [{"name": "schemas", "mountPath": "/templates", "readOnly": True}]
            pod["volumes"] = [{"name": "schemas", "configMap": {"name": schema_name}}]
        deployment = add("Deployment", name, spec={"replicas": 1, "revisionHistoryLimit": 3,
            "strategy": {"type": "RollingUpdate", "rollingUpdate": {"maxUnavailable": 0, "maxSurge": 1}},
            "selector": {"matchLabels": {"app": name}},
            "template": {"metadata": {"labels": {"app": name},
                "annotations": {"grc/code-version": tag, "grc/model-release": release_id or "rule-12-15"}}, "spec": pod}})
        deployment["spec"]["progressDeadlineSeconds"] = 1200
        add("Service", name, spec={"selector": {"app": name}, "ports": [{"port": port, "targetPort": "http"}]})

    for name, image, port, mount, size in [("postgres", "postgres:16-alpine", 5432, "/var/lib/postgresql/data", "10Gi"),
                                          ("chromadb", "chromadb/chroma:1.5.9", 8000, "/data", "5Gi")]:
        variables = ([env("POSTGRES_DB", "grc"), env("POSTGRES_USER", "grc"),
                      env("PGDATA", mount + "/pgdata"), secret("grc-database", "POSTGRES_PASSWORD")]
                     if name == "postgres" else [env("CHROMA_PERSIST_PATH", "/data")])
        check = {"exec": {"command": ["pg_isready", "-U", "grc", "-d", "grc"]}, "periodSeconds": 10} if name == "postgres" else {
            "tcpSocket": {"port": port}, "periodSeconds": 10}
        add("Service", name, spec={"clusterIP": "None", "selector": {"app": name}, "ports": [{"port": port}]})
        add("StatefulSet", name, spec={"serviceName": name, "replicas": 1,
            "selector": {"matchLabels": {"app": name}}, "template": {"metadata": {"labels": {"app": name}}, "spec": {
                "securityContext": {"fsGroup": 70 if name == "postgres" else 1000},
                "containers": [{"name": name, "image": image, "ports": [{"containerPort": port}], "env": variables,
                    "resources": resources("250m", "1Gi"), "readinessProbe": check,
                    "volumeMounts": [{"name": "data", "mountPath": mount}]}]}},
            "volumeClaimTemplates": [{"metadata": {"name": "data"}, "spec": {
                "accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": size}}}}]})

    # Job name changes per code version, so applying updates never mutates a completed Job's template.
    loader = add("Job", "question-bank-" + tag[:20], spec={"backoffLimit": 6, "ttlSecondsAfterFinished": 86400,   # retries back off to minutes: chromadb's headless DNS name exists only once its pod is ready
        "template": {"metadata": {"labels": {"app": "question-bank-loader"}}, "spec": {
            "restartPolicy": "Never", "serviceAccountName": "interview-rag", "containers": [{
                "name": "loader", "image": images["interview-rag"], "command": ["python", "load_vector_db.py"],
                "envFrom": [{"configMapRef": {"name": config_name}}],
                "resources": resources("250m", "1Gi")} ]}}})
    loader["apiVersion"] = "batch/v1"
    if domain:
        cert = add("ManagedCertificate", "grc-tls", spec={"domains": [domain]})
        cert["apiVersion"] = "networking.gke.io/v1"
        ingress = add("Ingress", "frontend", spec={"rules": [{"host": domain, "http": {"paths": [{
            "path": "/", "pathType": "Prefix", "backend": {"service": {"name": "frontend", "port": {"number": 3000}}}}]}}]})
        ingress["apiVersion"] = "networking.k8s.io/v1"
        # Plain http is answered by the load balancer with a redirect, never by the app: the identity cookie is
        # never set without Secure (nginx then sends HSTS on https, so later visits skip http altogether).
        https_only = add("FrontendConfig", "grc-https-only", spec={"redirectToHttps": {"enabled": True}})
        https_only["apiVersion"] = "networking.gke.io/v1beta1"
        ingress["metadata"]["annotations"] = {"kubernetes.io/ingress.class": "gce",
            "networking.gke.io/managed-certificates": "grc-tls", "kubernetes.io/ingress.global-static-ip-name": "grc-frontend",
            "networking.gke.io/v1beta1.FrontendConfig": "grc-https-only"}
        # GCE defaults to a short request timeout; video analysis may take several minutes.
        # Longer than nginx's proxy_read_timeout (1900 s): its 504 tells the page the analysis may still finish, while
        # the load balancer's own timeout is a bare 502 the page would offer to send again.
        backend = add("BackendConfig", "grc-long-requests", spec={"timeoutSec": 2000})
        backend["apiVersion"] = "cloud.google.com/v1"
        service = next(o for o in objects if o["kind"] == "Service" and o["metadata"]["name"] == "frontend")
        service["spec"]["type"] = "NodePort"
        service["metadata"]["annotations"] = {"cloud.google.com/backend-config": '{"default":"grc-long-requests"}'}
    return {"apiVersion": "v1", "kind": "List", "items": objects}


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ("project", "region", "repository", "tag"):
        parser.add_argument("--" + flag, required=True)
    parser.add_argument("--namespace", default="grc")
    parser.add_argument("--domain", default="")
    parser.add_argument("--model-manifest", default="")
    parser.add_argument("--release-id", default="")
    parser.add_argument("--images-json", help="Service-to-digest mapping from build.sh (required by deploy.sh)")
    print(json.dumps(manifests(**vars(parser.parse_args())), indent=2))
