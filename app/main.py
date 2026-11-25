from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import app.auth  # noqa: F401  fails at startup if API_KEY is missing

app = FastAPI(title="clona")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # n8n branches on {code, message}, so every HTTP error uses that shape.
    if isinstance(exc.detail, dict):
        body = exc.detail
    else:
        body = {"code": f"http_{exc.status_code}", "message": str(exc.detail)}
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


@app.get("/health")
def health() -> dict:
    """Liveness check for Dokploy and the watchdog. The only route without an API key."""
    return {"status": "ok"}
