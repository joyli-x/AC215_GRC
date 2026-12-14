"""Idempotently provision the two namespace Secrets without printing their values."""
import base64
import json
import os
import subprocess


def ensure(name, values):
    namespace = os.environ.get("NAMESPACE", "grc")
    existing = subprocess.run(["kubectl", "-n", namespace, "get", "secret", name, "--ignore-not-found", "-o", "name"],
                              capture_output=True, check=True)
    if existing.stdout.strip():
        return
    data = values()
    payload = {"apiVersion": "v1", "kind": "Secret", "type": "Opaque",
               "metadata": {"name": name, "namespace": namespace},
               "data": {key: base64.b64encode(value.encode()).decode() for key, value in data.items()}}
    subprocess.run(["kubectl", "apply", "-f", "-"], input=json.dumps(payload).encode(), check=True,
                   stdout=subprocess.DEVNULL)


def database():
    # os.urandom, not the secrets module: this file is named secrets.py and would shadow it
    password = os.urandom(32).hex()
    return {"POSTGRES_PASSWORD": password, "DATABASE_URL": f"postgresql+psycopg://grc:{password}@postgres:5432/grc"}


def salt():
    value = subprocess.check_output(["gcloud", "secrets", "versions", "access", "latest", "--secret=gaze-user-hash-salt",
                                     "--project", os.environ["PROJECT"]], text=True).strip()
    if len(value) < 32:
        raise ValueError("The shared gaze-user-hash-salt must contain at least 32 characters")
    return {"GAZE_USER_HASH_SALT": value}


if __name__ == "__main__":
    ensure("grc-database", database)
    ensure("grc-secrets", salt)
