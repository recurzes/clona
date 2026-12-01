import os
import secrets

from fastapi import Depends, Header, HTTPException
from fastapi.security import HTTPBasic, HTTPBasicCredentials

API_KEY = os.environ.get("API_KEY", "")
if not API_KEY:
    # An empty key would let a request with an empty header through.
    raise RuntimeError("API_KEY environment variable is required")

# Optional: the status page is off (503) until this is set, so existing deploys still start.
STATUS_PASSWORD = os.environ.get("STATUS_PASSWORD", "")
_basic = HTTPBasic(auto_error=False)


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Rejects the request unless X-API-Key matches API_KEY (constant-time compare)."""
    if x_api_key is None or not secrets.compare_digest(x_api_key.encode(), API_KEY.encode()):
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_api_key", "message": "Missing or invalid X-API-Key header"},
        )


def require_status_password(credentials: HTTPBasicCredentials | None = Depends(_basic)) -> None:
    """Browser login for the status page: any username, password = STATUS_PASSWORD (constant-time compare)."""
    if not STATUS_PASSWORD:
        raise HTTPException(503, detail={"code": "status_page_disabled", "message": "Set STATUS_PASSWORD to enable /status"})
    if credentials is None or not secrets.compare_digest(credentials.password.encode(), STATUS_PASSWORD.encode()):
        raise HTTPException(
            401,
            detail={"code": "invalid_password", "message": "Missing or invalid status page password"},
            headers={"WWW-Authenticate": 'Basic realm="clona status"'},  # makes the browser show its login prompt
        )
