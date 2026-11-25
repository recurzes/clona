from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def test_health_needs_no_key():
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_errors_use_code_message_shape():
    res = client.get("/does-not-exist")
    assert res.status_code == 404
    assert res.json() == {"code": "http_404", "message": "Not Found"}
