import pytest


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("MOCK", "1")
    import main
    return main.app.test_client()


def test_health(client):
    assert client.get("/health").get_json()["status"] == "ok"


def test_select_returns_questions(client):
    r = client.post("/v1/questions/select", json={"job_description": "x", "resume_text": "y"})
    assert r.status_code == 200
    assert len(r.get_json()["questions"]) >= 1
