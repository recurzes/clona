import logging

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

import app.auth  # noqa: F401  fails at startup if API_KEY is missing
from app.runs import router as runs_router
from app.status import router as status_router

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")

app = FastAPI(title="clona")


@app.exception_handler(StarletteHTTPException)
async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
    # n8n branches on {code, message}, so every HTTP error uses that shape.
    if isinstance(exc.detail, dict):
        body = exc.detail
    else:
        body = {"code": f"http_{exc.status_code}", "message": str(exc.detail)}
    return JSONResponse(body, status_code=exc.status_code, headers=exc.headers)


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError) -> JSONResponse:
    message = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors())
    return JSONResponse({"code": "validation_error", "message": message}, status_code=422)


@app.exception_handler(Exception)
async def server_error(request: Request, exc: Exception) -> JSONResponse:
    return JSONResponse({"code": "internal_error", "message": "Internal server error"}, status_code=500)


@app.get("/health")
def health() -> dict:
    """Liveness check for Dokploy and the watchdog. The only route without an API key."""
    return {"status": "ok"}


app.include_router(runs_router)
app.include_router(status_router)
