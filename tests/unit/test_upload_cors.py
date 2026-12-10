"""Run infra/set_upload_cors.sh against a stub gcloud: which origins it writes, and when it leaves the bucket alone."""
import json
import os
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
STUB = """#!/usr/bin/env bash
case "$*" in
  "storage buckets describe"*) [ -n "${STUB_DESCRIBE_FAILS:-}" ] && exit 1; printf '%s' "$STUB_CORS" ;;
  "run services describe ${STUB_SERVICE:-frontend} "*) printf '%s' "$STUB_URLS" ;;
  "run services describe"*) printf '[]' ;;
  "storage buckets update"*)
    for a in "$@"; do [ "${prev:-}" = --cors-file ] && cp "$a" "$STUB_WROTE"; prev=$a; done ;;
esac
"""


def run(tmp_path, cors, urls, describe_fails=False, **env):
    (tmp_path / "gcloud").write_text(STUB)
    (tmp_path / "gcloud").chmod(0o755)
    wrote = tmp_path / "wrote.json"
    wrote.unlink(missing_ok=True)
    full = {**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}", "STUB_WROTE": str(wrote),
            "STUB_CORS": json.dumps({"cors_config": cors}), "STUB_URLS": json.dumps(urls), **env}
    if describe_fails:
        full["STUB_DESCRIBE_FAILS"] = "1"
    done = subprocess.run(["bash", str(ROOT / "infra/set_upload_cors.sh")], env=full, capture_output=True, text=True)
    assert done.returncode == 0, done.stderr
    return (json.loads(wrote.read_text())[0]["origin"] if wrote.exists() else None), done.stderr


def test_a_deploy_keeps_origins_already_allowed(tmp_path):
    have = [{"origin": ["https://gke.example.org"], "method": ["PUT"]}]
    origins, _ = run(tmp_path, have, ["https://frontend-a.run.app"])
    assert origins == ["https://frontend-a.run.app", "https://gke.example.org"]


def test_an_unreadable_cors_config_is_left_alone(tmp_path):
    """Audit: a failed read was taken as an empty config, so a deploy replaced the GKE app's origin with the Cloud
    Run URLs alone and big uploads from GKE broke."""
    origins, err = run(tmp_path, [], ["https://frontend-a.run.app"], describe_fails=True)
    assert origins is None and "couldn't read" in err


def test_origins_given_outright_replace_even_an_unreadable_config(tmp_path):
    origins, _ = run(tmp_path, [], [], describe_fails=True, FRONTEND_ORIGINS="https://only.example.org")
    assert origins == ["https://only.example.org"]


def test_a_frontend_deployed_under_another_name_gets_its_own_origin(tmp_path):
    """Audit: SERVICE=frontend-staging bash infra/deploy_frontend.sh allowed only the service named 'frontend'."""
    origins, _ = run(tmp_path, [], ["https://frontend-staging-x.run.app"], STUB_SERVICE="frontend-staging",
                     FRONTEND_SERVICE="frontend-staging")
    assert origins == ["https://frontend-staging-x.run.app"]


def test_deploy_frontend_passes_its_service_name_and_runs_as_its_own_account():
    script = (ROOT / "infra/deploy_frontend.sh").read_text()
    assert 'FRONTEND_SERVICE="$SERVICE"' in script and 'SA="$SERVICE@' in script
