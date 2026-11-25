import os
import secrets

from fastapi import Header, HTTPException

API_KEY = os.environ.get("API_KEY", "")
if not API_KEY:
    # An empty key would let a request with an empty header through.
    raise RuntimeError("API_KEY environment variable is required")


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    """Rejects the request unless X-API-Key matches API_KEY (constant-time compare)."""
    if x_api_key is None or not secrets.compare_digest(x_api_key.encode(), API_KEY.encode()):
        raise HTTPException(
            status_code=401,
            detail={"code": "invalid_api_key", "message": "Missing or invalid X-API-Key header"},
        )
