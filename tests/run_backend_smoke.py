"""Run HTTP backend integration/system tests without Docker or cloud credentials.

First uv sync --frozen in src/api-service and src/interview-rag. This harness uses
their separate virtual environments. Only downstream inference is deterministic;
gateway ownership, rounds, persistence, ranking and comparison execute normally.
"""
import argparse
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
import urllib.request

ROOT = Path(__file__).resolve().parents[1]


def port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run(browser=False):
    api_python = ROOT / "src/api-service/.venv/bin/python"
    rag_python = ROOT / "src/interview-rag/.venv/bin/python"
    if not api_python.exists() or not rag_python.exists():
        raise SystemExit("Run uv sync --frozen in both service folders first")
    api_port, rag_port, fixtures_port = port(), port(), port()
    fixture_app = """
import json, os
from pathlib import Path
import httpx
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from fastapi.staticfiles import StaticFiles
app = FastAPI()
sample = json.loads(Path(os.environ["FIXTURE_SAMPLE"]).read_text())
@app.get("/health")
def health():
    return {"ok": True}
@app.post("/inference/{service}/analyze")
def analyze(service: str):
    return JSONResponse(sample[service])
@app.api_route("/api/{path:path}", methods=["GET", "POST", "PUT", "DELETE"])
async def proxy(path: str, request: Request):
    headers = {k: v for k, v in request.headers.items() if k.lower() not in {"host", "content-length"}}
    async with httpx.AsyncClient(timeout=120) as client:
        response = await client.request(request.method, os.environ["FIXTURE_GATEWAY"] + "/" + path,
            params=request.query_params, headers=headers, content=await request.body())
    return Response(response.content, status_code=response.status_code,
        headers={k: v for k, v in response.headers.items() if k.lower() not in
            {"content-length", "content-encoding", "transfer-encoding", "connection"}})
app.mount("/", StaticFiles(directory=os.environ["FIXTURE_FRONTEND"], html=True))
"""
    processes, handles = [], []
    with tempfile.TemporaryDirectory(prefix="grc-backend-smoke-") as work:
        work = Path(work)
        fixture = work / "fixtures_app.py"
        fixture.write_text(fixture_app)
        shared = os.environ.copy()
        shared.pop("SESSIONS_BUCKET", None)
        shared.pop("CHROMA_HOST", None)
        shared.update(ANONYMIZED_TELEMETRY="FALSE", MOCK="0", PYTHONUNBUFFERED="1")
        configs = [
            ("fixtures", [str(api_python), "-m", "uvicorn", "fixtures_app:app", "--host", "127.0.0.1", "--port", str(fixtures_port)],
             work, {**shared, "FIXTURE_SAMPLE": str(ROOT / "src/api-service/static/sample.json"),
                    "FIXTURE_GATEWAY": f"http://127.0.0.1:{api_port}",
                    "FIXTURE_FRONTEND": str(ROOT / "src/frontend")}, fixtures_port),
            ("rag", [str(rag_python), "main.py"], ROOT / "src/interview-rag",
             {**shared, "MOCK": "1", "PORT": str(rag_port)}, rag_port),
            ("gateway", [str(api_python), "-m", "uvicorn", "main:app", "--host", "127.0.0.1", "--port", str(api_port)],
             ROOT / "src/api-service", {**shared, "SESSIONS_DIR": str(work / "sessions"),
                 "AUDIO_URL": f"http://127.0.0.1:{fixtures_port}/inference/audio",
                 "VISUAL_URL": f"http://127.0.0.1:{fixtures_port}/inference/visual",
                 "RAG_URL": f"http://127.0.0.1:{rag_port}"}, api_port),
        ]
        try:
            for name, command, cwd, env, service_port in configs:
                handle = (work / f"{name}.log").open("w")
                handles.append(handle)
                process = subprocess.Popen(command, cwd=cwd, env=env, stdout=handle, stderr=subprocess.STDOUT)
                processes.append(process)
                deadline = time.monotonic() + 40
                while True:
                    try:
                        with urllib.request.urlopen(f"http://127.0.0.1:{service_port}/health", timeout=2):
                            break
                    except OSError:
                        if process.poll() is not None or time.monotonic() > deadline:
                            raise RuntimeError(f"{name} failed to start")
                        time.sleep(0.15)
            subprocess.run([str(api_python), "-m", "pytest", "integration/test_practice_integration.py",
                            "system/test_practice_flow.py", "-v"],
                           cwd=ROOT / "tests", env={**shared, "API_URL": f"http://127.0.0.1:{api_port}"}, check=True)
            if browser:
                subprocess.run([sys.executable, "-m", "pytest", "system/test_user_flows.py", "-v", "-x",
                                "-k", "real_session_followups or real_round_related",
                                "--browser-channel=chrome"], cwd=ROOT / "tests",
                               env={**shared, "FRONTEND_URL": f"http://127.0.0.1:{fixtures_port}"}, check=True)
            print(json.dumps({"backend_http_smoke": "passed", "gateway": "real",
                              "downstream_inference": "deterministic fixtures", "cloud_calls": False}))
        except Exception:
            for name, *_ in configs:
                path = work / f"{name}.log"
                if path.exists():
                    print(f"{name} logs:\n{path.read_text()[-5000:]}")
            raise
        finally:
            for process in processes:
                process.terminate()
            for process in processes:
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=5)
            for handle in handles:
                handle.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", action="store_true", help="Also run real-gateway browser regressions (requires pytest-playwright and Chrome)")
    run(browser=parser.parse_args().browser)
