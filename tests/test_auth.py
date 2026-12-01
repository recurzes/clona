import os
import subprocess
import sys

from fastapi import Depends, FastAPI
from fastapi.routing import APIRoute
from fastapi.testclient import TestClient
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.auth import require_api_key, require_status_password
from app.main import app, http_error

# No protected routes exist yet in Phase A, so test the dependency on a throwaway app.
_test_app = FastAPI()
_test_app.add_exception_handler(StarletteHTTPException, http_error)


@_test_app.get("/protected", dependencies=[Depends(require_api_key)])
def _protected():
    return {"ok": True}


client = TestClient(_test_app)
REJECTED = {"code": "invalid_api_key", "message": "Missing or invalid X-API-Key header"}


def test_missing_key_rejected():
    res = client.get("/protected")
    assert res.status_code == 401
    assert res.json() == REJECTED


def test_wrong_key_rejected():
    res = client.get("/protected", headers={"X-API-Key": "wrong"})
    assert res.status_code == 401
    assert res.json() == REJECTED


def test_non_ascii_key_rejected_not_500():
    res = client.get("/protected", headers={"X-API-Key": "é".encode("latin-1")})
    assert res.status_code == 401


def test_right_key_passes():
    res = client.get("/protected", headers={"X-API-Key": os.environ["API_KEY"]})
    assert res.status_code == 200


def test_every_route_except_health_requires_auth():
    # Guard for later phases: a new route without the dependency fails here.
    # /status is for browsers, so it uses the status password instead of the API key.
    for route in app.routes:
        if isinstance(route, APIRoute) and route.path != "/health":
            calls = [d.call for d in route.dependant.dependencies]
            expected = require_status_password if route.path == "/status" else require_api_key
            assert expected in calls, f"{route.path} is missing {expected.__name__}"


def test_startup_fails_without_api_key():
    env = {k: v for k, v in os.environ.items() if k != "API_KEY"}
    res = subprocess.run([sys.executable, "-c", "import app.main"], env=env, capture_output=True, text=True)
    assert res.returncode != 0
    assert "API_KEY environment variable is required" in res.stderr
