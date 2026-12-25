"""FastAPI + Pydantic v2 single-worker benchmark baseline matching pump S1-S4."""

from __future__ import annotations

import hmac
import itertools
import re
import time
from typing import Dict

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, field_validator

BENCH_TOKEN = "pump-bench-bearer-token-2026"
# Python 정규식 `$`의 후행 `\n` 허용을 막기 위해 `\A`/`\Z`를 사용한다.
REQ_ID_RE = re.compile(r"\A[A-Za-z0-9._-]{1,128}\Z")
_req_seq = itertools.count(1)


class TokenBucket:
    """Simple per-subject token bucket matching pump's GCRA burst allowance."""

    def __init__(self, rate_per_sec: float, burst: float) -> None:
        self.rate = rate_per_sec
        self.burst = burst
        self.buckets: Dict[str, tuple[float, float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        tokens, last = self.buckets.get(key, (self.burst, now))
        elapsed = max(0.0, now - last)
        tokens = min(self.burst, tokens + elapsed * self.rate)
        if tokens < 1.0:
            self.buckets[key] = (tokens, now)
            return False
        self.buckets[key] = (tokens - 1.0, now)
        return True


class TaskInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    priority: int = Field(ge=1, le=5)

    @field_validator("title")
    @classmethod
    def title_must_not_be_blank(cls, v: str) -> str:
        # 공백 전용 제목을 거부해 pump Validator.trimmed_non_empty 규칙과 일치시킨다.
        if not v.strip():
            raise ValueError("title must not be blank")
        return v


limiter = TokenBucket(rate_per_sec=1_000_000.0, burst=1_000_000.0)
tasks_store: Dict[int, dict] = {1: {"id": 1, "title": "alpha", "priority": 2}}
_next_id = itertools.count(2)
MAX_BENCH_TASKS = 1024

app = FastAPI(title="pump-bench-fastapi", version="0.1.0", docs_url=None, redoc_url=None)


def problem_response(status: int, title: str, detail: str, headers: dict | None = None) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        content={
            "type": "about:blank",
            "title": title,
            "status": status,
            "detail": detail,
        },
        headers=headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(_request: Request, exc: RequestValidationError) -> JSONResponse:
    errors = [
        {
            "field": ".".join(str(p) for p in err.get("loc", [])),
            "code": str(err.get("type", "invalid")),
            "message": str(err.get("msg", "invalid value")),
        }
        for err in exc.errors()[:64]
    ]
    return JSONResponse(
        status_code=422,
        media_type="application/problem+json",
        content={
            "type": "https://pump.blood/problems/validation-error",
            "title": "Validation Failed",
            "status": 422,
            "detail": "request validation failed",
            "errors": errors,
            "truncated": len(exc.errors()) > 64,
        },
    )


@app.middleware("http")
async def trust_boundary_middleware(request: Request, call_next):
    raw_id = request.headers.get("x-request-id")
    if raw_id and REQ_ID_RE.match(raw_id):
        req_id = raw_id
    else:
        req_id = f"py-req-{next(_req_seq)}"

    path = request.url.path
    if path == "/healthz" or path == "/readyz":
        response = await call_next(request)
    else:
        auth = request.headers.get("authorization", "")
        if not auth.lower().startswith("bearer "):
            response = problem_response(401, "Unauthorized", "authentication required", {"WWW-Authenticate": 'Bearer realm="bench"'})
        else:
            token = auth[7:].strip()
            if not hmac.compare_digest(token.encode("utf-8"), BENCH_TOKEN.encode("utf-8")):
                response = problem_response(401, "Unauthorized", "authentication required", {"WWW-Authenticate": 'Bearer realm="bench"'})
            elif not limiter.allow("bench-user"):
                response = problem_response(429, "Too Many Requests", "rate limit exceeded", {"Retry-After": "1"})
            else:
                response = await call_next(request)

    response.headers["X-Request-Id"] = req_id
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    response.headers.setdefault("Cross-Origin-Opener-Policy", "same-origin")
    origin = request.headers.get("origin")
    if origin == "https://app.example":
        response.headers["Access-Control-Allow-Origin"] = origin
        response.headers["Vary"] = "Origin"
    return response


@app.get("/healthz")
async def healthz():
    return JSONResponse({"status": "ok"}, headers={"Cache-Control": "no-store"})


@app.get("/readyz")
async def readyz():
    return JSONResponse({"status": "ready"}, headers={"Cache-Control": "no-store"})


@app.get("/v1/tasks/{task_id}")
async def get_task(task_id: int):
    item = tasks_store.get(task_id)
    if item is None:
        return problem_response(404, "Not Found", "task not found")
    return item


@app.post("/v1/tasks", status_code=201)
async def create_task(payload: TaskInput):
    task_id = next(_next_id)
    slot = 2 + ((task_id - 2) % (MAX_BENCH_TASKS - 1))
    created = {"id": task_id, "title": payload.title, "priority": payload.priority}
    tasks_store[slot] = created
    return created
