"""GHL client: request shape and error mapping, with urlopen mocked (no network)."""

import email.message
import io
import json
import os
import subprocess
import sys
import urllib.error

import pytest

from app import ghl


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def http_error(code, body=b'{"statusCode": 0, "message": "fake"}', headers=None):
    msg = email.message.Message()
    for k, v in (headers or {}).items():
        msg[k] = v
    return urllib.error.HTTPError(ghl.BASE_URL + "/locations", code, "fake", msg, io.BytesIO(body))


@pytest.fixture
def live(monkeypatch):
    """Live mode with fake credentials. Set .result to a response body dict or an exception to raise."""
    monkeypatch.setattr(ghl, "MODE", "live")
    monkeypatch.setattr(ghl, "TOKEN", "fake-ghl-token")
    monkeypatch.setattr(ghl, "COMPANY_ID", "comp_test")
    monkeypatch.setattr(ghl, "SNAPSHOT_ID", "snap_test")

    class Calls(list):
        result = {"id": "loc_test_1"}

    calls = Calls()

    def fake_urlopen(req, timeout):
        calls.append((req, timeout))
        if isinstance(calls.result, BaseException):
            raise calls.result
        return FakeResponse(json.dumps(calls.result).encode())

    monkeypatch.setattr(ghl.urllib.request, "urlopen", fake_urlopen)
    return calls


def test_mock_mode_returns_fake_id_without_network(monkeypatch):
    monkeypatch.setattr(ghl.urllib.request, "urlopen", lambda *a, **k: pytest.fail("network call in mock mode"))
    assert ghl.create_location("Test Client", "run-1").startswith("mock_")


def test_live_create_sends_documented_request(live):
    assert ghl.create_location("Test Client", "run-1") == "loc_test_1"
    req, timeout = live[0]
    assert (req.get_method(), req.full_url) == ("POST", "https://services.leadconnectorhq.com/locations/")
    assert req.get_header("Authorization") == "Bearer fake-ghl-token"
    assert not req.get_header("User-agent", "").startswith("Python-urllib")  # blocked by GHL's Cloudflare
    assert req.get_header("Version") == ghl.API_VERSION
    assert json.loads(req.data) == {"name": "Test Client", "companyId": "comp_test", "snapshotId": "snap_test"}
    assert timeout == ghl.TIMEOUT_SECONDS


def test_live_create_without_snapshot_omits_it(live, monkeypatch):
    monkeypatch.setattr(ghl, "SNAPSHOT_ID", "")
    ghl.create_location("Test Client", "run-1")
    assert "snapshotId" not in json.loads(live[0][0].data)


def test_response_without_id_is_not_retryable(live):
    live.result = {"name": "Test Client"}
    with pytest.raises(ghl.GhlError) as e:
        ghl.create_location("Test Client", "run-1")
    assert (e.value.code, e.value.retry_after) == ("ghl_bad_response", None)


@pytest.mark.parametrize("error, code, retry_after", [
    (http_error(429), "ghl_rate_limited", 10),
    (http_error(429, headers={"X-RateLimit-Daily-Remaining": "0", "X-RateLimit-Daily-Reset": "3600500"}), "ghl_rate_limited", 3601),
    (http_error(429, headers={"X-RateLimit-Daily-Remaining": "0", "X-RateLimit-Daily-Reset": "junk"}), "ghl_rate_limited", 10),
    (http_error(502), "ghl_unavailable", 5),
    (TimeoutError("read timed out"), "ghl_timeout", 5),
    (urllib.error.URLError(TimeoutError("connect timed out")), "ghl_timeout", 5),
    (urllib.error.URLError(ConnectionRefusedError("refused")), "ghl_unavailable", 5),
])
def test_retryable_errors(live, error, code, retry_after):
    live.result = error
    with pytest.raises(ghl.GhlError) as e:
        ghl.create_location("Test Client", "run-1")
    assert (e.value.code, e.value.retry_after) == (code, retry_after)


@pytest.mark.parametrize("status", [400, 401, 403, 404, 422])
def test_client_errors_are_not_retryable(live, status):
    live.result = http_error(status, body=b'{"statusCode": 400, "message": "companyId is required"}')
    with pytest.raises(ghl.GhlError) as e:
        ghl.create_location("Test Client", "run-1")
    assert (e.value.code, e.value.retry_after) == ("ghl_rejected", None)
    assert f"GHL returned {status}" in e.value.message
    assert "companyId is required" in e.value.message  # GHL's reason reaches the step's last_error


def test_mock_delete_makes_no_network_call(monkeypatch):
    monkeypatch.setattr(ghl.urllib.request, "urlopen", lambda *a, **k: pytest.fail("network call in mock mode"))
    ghl.delete_location("mock_abc", "run-1")


def test_live_delete_sends_documented_request(live):
    live.result = {"success": True}
    ghl.delete_location("loc/1", "run-1")
    req, timeout = live[0]
    assert req.get_method() == "DELETE"
    assert req.full_url == "https://services.leadconnectorhq.com/locations/loc%2F1?deleteTwilioAccount=false"
    assert req.data is None
    assert req.get_header("Authorization") == "Bearer fake-ghl-token"
    assert timeout == ghl.TIMEOUT_SECONDS


def test_live_delete_accepts_empty_response(live, monkeypatch):
    monkeypatch.setattr(ghl.urllib.request, "urlopen", lambda req, timeout: FakeResponse(b""))
    ghl.delete_location("loc_1", "run-1")


def test_delete_errors_use_the_same_mapping(live):
    live.result = http_error(403, body=b'{"message": "scope missing"}')
    with pytest.raises(ghl.GhlError) as e:
        ghl.delete_location("loc_1", "run-1")
    assert (e.value.code, e.value.retry_after) == ("ghl_rejected", None)
    live.result = http_error(429)
    with pytest.raises(ghl.GhlError) as e:
        ghl.delete_location("loc_1", "run-1")
    assert e.value.retry_after == 10


def test_token_never_logged(live, caplog):
    live.result = http_error(401)
    with pytest.raises(ghl.GhlError):
        ghl.create_location("Test Client", "run-1")
    assert "fake-ghl-token" not in caplog.text


@pytest.mark.parametrize("env, error", [
    ({}, "GHL_MODE environment variable must be 'live' or 'mock'"),
    ({"GHL_MODE": "real"}, "GHL_MODE environment variable must be 'live' or 'mock'"),
    ({"GHL_MODE": "live"}, "GHL_API_TOKEN and GHL_COMPANY_ID are required when GHL_MODE=live"),
    ({"GHL_MODE": "live", "GHL_API_TOKEN": "t"}, "GHL_API_TOKEN and GHL_COMPANY_ID are required when GHL_MODE=live"),
])
def test_startup_fails_on_bad_ghl_config(env, error):
    base = {k: v for k, v in os.environ.items() if not k.startswith("GHL_")}
    res = subprocess.run([sys.executable, "-c", "import app.ghl"], env=base | env, capture_output=True, text=True)
    assert res.returncode != 0
    assert error in res.stderr
