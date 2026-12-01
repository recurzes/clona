"""The only place that talks to HighLevel (GHL). Docs: https://marketplace.gohighlevel.com/docs/"""

import json
import logging
import math
import os
import urllib.error
import urllib.parse
import urllib.request
import uuid

log = logging.getLogger("clona")

BASE_URL = "https://services.leadconnectorhq.com"
# The create-location docs list "v3"; older examples use "2021-07-28". Confirm in the spike.
API_VERSION = "v3"
TIMEOUT_SECONDS = 15

MODE = os.environ.get("GHL_MODE", "")
TOKEN = os.environ.get("GHL_API_TOKEN", "")
COMPANY_ID = os.environ.get("GHL_COMPANY_ID", "")
SNAPSHOT_ID = os.environ.get("GHL_SNAPSHOT_ID", "")

# No default on purpose: a deploy that silently used the mock would look like it worked.
if MODE not in ("live", "mock"):
    raise RuntimeError("GHL_MODE environment variable must be 'live' or 'mock'")
if MODE == "live" and not (TOKEN and COMPANY_ID):
    raise RuntimeError("GHL_API_TOKEN and GHL_COMPANY_ID are required when GHL_MODE=live")


class GhlError(Exception):
    """A failed GHL call. retry_after (seconds) is set only when retrying can help."""

    def __init__(self, code: str, message: str, retry_after: int | None = None):
        super().__init__(message)
        self.code = code
        self.message = message
        self.retry_after = retry_after


def create_location(name: str, run_id) -> str:
    """Create a sub-account (location) from the snapshot; returns its location ID."""
    if MODE == "mock":
        location_id = f"mock_{uuid.uuid4().hex[:20]}"
        log.info("run_id=%s ghl mock create_location -> %s", run_id, location_id)
        return location_id
    body = {"name": name, "companyId": COMPANY_ID}
    if SNAPSHOT_ID:
        body["snapshotId"] = SNAPSHOT_ID
    data = _request("POST", "/locations/", body, run_id)  # trailing slash required: without it GHL returns 404
    if not data.get("id"):
        # Not retryable: GHL may have created it, and a retry would make a second one.
        raise GhlError("ghl_bad_response", "GHL create-location response had no id")
    return data["id"]


def delete_location(location_id: str, run_id) -> None:
    """Delete a sub-account (rollback). Needs the locations.internal-access-only scope in live mode."""
    if MODE == "mock":
        log.info("run_id=%s ghl mock delete_location %s", run_id, location_id)
        return
    path = f"/locations/{urllib.parse.quote(location_id, safe='')}?deleteTwilioAccount=false"
    _request("DELETE", path, None, run_id)


def _rate_limit_wait(headers) -> int:
    """Seconds to wait after a 429. GHL sends no Retry-After; its docs say use these headers."""
    if headers.get("X-RateLimit-Daily-Remaining") == "0":
        try:
            return math.ceil(int(headers.get("X-RateLimit-Daily-Reset", "")) / 1000)
        except ValueError:
            pass
    return 10  # the burst window is 10 seconds


def _request(method: str, path: str, body: dict | None, run_id) -> dict:
    req = urllib.request.Request(
        BASE_URL + path,
        method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={
            "Authorization": f"Bearer {TOKEN}",
            "Version": API_VERSION,
            "Content-Type": "application/json",
            "Accept": "application/json",
            # GHL's Cloudflare blocks urllib's default User-Agent (error 1010, HTTP 403).
            "User-Agent": "clona/1.0",
        },
    )
    log.info("run_id=%s ghl %s %s", run_id, method, path)
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as res:
            raw = res.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:  # subclass of URLError, so it must come first
        detail = e.read().decode(errors="replace")[:500]
        log.warning("run_id=%s ghl %s %s -> %s %s", run_id, method, path, e.code, detail)
        if e.code == 429:
            raise GhlError("ghl_rate_limited", "GHL rate limit hit", retry_after=_rate_limit_wait(e.headers))
        if e.code >= 500:
            raise GhlError("ghl_unavailable", f"GHL returned {e.code}", retry_after=5)
        raise GhlError("ghl_rejected", f"GHL returned {e.code}: {detail}")
    except (TimeoutError, urllib.error.URLError) as e:
        timed_out = isinstance(e, TimeoutError) or isinstance(getattr(e, "reason", None), TimeoutError)
        log.warning("run_id=%s ghl %s %s -> %r", run_id, method, path, e)
        if timed_out:
            raise GhlError("ghl_timeout", f"GHL did not answer within {TIMEOUT_SECONDS}s", retry_after=5)
        raise GhlError("ghl_unavailable", f"Could not reach GHL: {getattr(e, 'reason', e)}", retry_after=5)
