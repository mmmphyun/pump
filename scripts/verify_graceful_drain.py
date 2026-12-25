"""Startup gate, live endpoint, and idle SIGTERM exit verification script for modular_app."""

from __future__ import annotations

import argparse
import http.client
import json
import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from typing import Dict, Optional, Tuple

USER_TOKEN = "drain-smoke-user-token-2026"
ADMIN_TOKEN = "drain-smoke-admin-token-2026"
STRIP_ENV_KEYS = ("PUMP_USER_TOKEN", "PUMP_ADMIN_TOKEN", "PUMP_ALLOW_DEMO_TOKENS", "PORT")


def base_env() -> Dict[str, str]:
    env = dict(os.environ)
    for key in STRIP_ENV_KEYS:
        env.pop(key, None)
    return env


def pick_free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return int(sock.getsockname()[1])


def media_type(headers: http.client.HTTPMessage) -> str:
    raw = headers.get("Content-Type", "")
    return raw.split(";", 1)[0].strip().lower()


def http_req(
    port: int,
    method: str,
    path: str,
    headers: Optional[Dict[str, str]] = None,
    body: Optional[bytes] = None,
) -> Tuple[int, http.client.HTTPMessage, bytes]:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    try:
        conn.request(method, path, body=body, headers=headers or {})
        res = conn.getresponse()
        data = res.read()
        return res.status, res.headers, data
    finally:
        conn.close()


def assert_exits_one(binary: str, extra_env: Dict[str, str], label: str) -> None:
    env = base_env()
    env.update(extra_env)
    proc = subprocess.run(
        [binary],
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
        timeout=5,
        check=False,
    )
    if proc.returncode != 1:
        raise AssertionError(f"{label}: expected exit 1, got {proc.returncode} (stderr={proc.stderr!r})")
    if not proc.stderr.strip():
        raise AssertionError(f"{label}: expected non-empty stderr")
    print(f"PASS {label}: exit=1")


def read_tmp_stderr(err_tmp) -> str:
    err_tmp.flush()
    err_tmp.seek(0)
    return err_tmp.read().decode("utf-8", "replace")


def wait_ready(
    port: int,
    proc: subprocess.Popen[bytes],
    err_tmp,
    deadline_sec: float = 5.0,
) -> Tuple[int, http.client.HTTPMessage, bytes]:
    deadline = time.monotonic() + deadline_sec
    last_err: Optional[Exception] = None
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            raise AssertionError(f"server exited early with code {proc.returncode}: {read_tmp_stderr(err_tmp)}")
        try:
            status, headers, body = http_req(port, "GET", "/readyz")
            if status == 200:
                return status, headers, body
        except OSError as exc:
            last_err = exc
        time.sleep(0.05)
    raise AssertionError(f"server did not become ready within {deadline_sec}s (last_err={last_err})")


def verify_live_endpoints(port: int) -> None:
    # /healthz and /readyz
    status, headers, _ = http_req(port, "GET", "/readyz")
    assert status == 200, f"/readyz status={status}"
    assert headers.get("Cache-Control") == "no-store", f"/readyz Cache-Control={headers.get('Cache-Control')!r}"

    status, headers, _ = http_req(port, "GET", "/healthz")
    assert status == 200, f"/healthz status={status}"
    assert headers.get("Cache-Control") == "no-store", f"/healthz Cache-Control={headers.get('Cache-Control')!r}"

    # /openapi.json auth gate + security headers
    status, headers, _ = http_req(port, "GET", "/openapi.json")
    assert status == 401, f"unauth /openapi.json status={status}"
    assert media_type(headers) == "application/problem+json", f"unauth /openapi.json type={headers.get('Content-Type')!r}"
    assert headers.get("WWW-Authenticate"), "missing WWW-Authenticate on 401"
    assert headers.get("X-Content-Type-Options") == "nosniff", "missing nosniff header"
    assert headers.get("X-Frame-Options") == "DENY", "missing X-Frame-Options header"
    assert headers.get("X-Request-Id"), "missing X-Request-Id header"

    user_auth = {"Authorization": f"Bearer {USER_TOKEN}"}
    admin_auth = {"Authorization": f"Bearer {ADMIN_TOKEN}"}

    status, _, body = http_req(port, "GET", "/openapi.json", headers=user_auth)
    assert status == 200, f"auth /openapi.json status={status}"
    assert "3.1.0" in body.decode("utf-8"), "missing OpenAPI 3.1.0 marker"

    # RBAC on /v1/users
    status, _, _ = http_req(port, "GET", "/v1/users", headers=user_auth)
    assert status == 403, f"user /v1/users status={status}"
    status, _, _ = http_req(port, "GET", "/v1/users", headers=admin_auth)
    assert status == 200, f"admin /v1/users status={status}"

    # Idempotency create, replay, and payload mismatch conflict
    create_headers = {
        "Authorization": f"Bearer {USER_TOKEN}",
        "Content-Type": "application/json",
        "Idempotency-Key": "drain-smoke-1",
    }
    smoke_body = json.dumps({"title": "smoke"}).encode("utf-8")
    status, headers, body = http_req(port, "POST", "/v1/tasks", headers=create_headers, body=smoke_body)
    assert status == 201, f"initial POST /v1/tasks status={status} body={body!r}"
    created = json.loads(body.decode("utf-8"))
    assert created["id"] == 1 and created["owner"] == "bob", f"unexpected created payload: {created!r}"
    assert headers.get("Idempotent-Replayed") is None, "initial POST must not set Idempotent-Replayed"

    status, headers, body = http_req(port, "POST", "/v1/tasks", headers=create_headers, body=smoke_body)
    assert status == 201, f"replay POST /v1/tasks status={status}"
    assert headers.get("Idempotent-Replayed") == "true", f"missing Idempotent-Replayed: true ({headers.get('Idempotent-Replayed')!r})"
    replayed = json.loads(body.decode("utf-8"))
    assert replayed["id"] == 1, f"unexpected replay payload: {replayed!r}"

    conflict_body = json.dumps({"title": "other"}).encode("utf-8")
    status, headers, _ = http_req(port, "POST", "/v1/tasks", headers=create_headers, body=conflict_body)
    assert status == 422, f"conflict POST /v1/tasks status={status}"
    assert media_type(headers) == "application/problem+json", f"conflict media type={headers.get('Content-Type')!r}"

    # BOLA check across admin/user ownership
    admin_create_headers = {
        "Authorization": f"Bearer {ADMIN_TOKEN}",
        "Content-Type": "application/json",
    }
    admin_body = json.dumps({"title": "admin-only"}).encode("utf-8")
    status, _, body = http_req(port, "POST", "/v1/tasks", headers=admin_create_headers, body=admin_body)
    assert status == 201, f"admin POST /v1/tasks status={status}"
    admin_id = json.loads(body.decode("utf-8"))["id"]

    status, headers, _ = http_req(port, "GET", f"/v1/tasks/{admin_id}", headers=user_auth)
    assert status == 404, f"BOLA user GET admin task status={status}"
    assert media_type(headers) == "application/problem+json", f"BOLA media type={headers.get('Content-Type')!r}"

    status, _, _ = http_req(port, "GET", f"/v1/tasks/{admin_id}", headers=admin_auth)
    assert status == 200, f"admin GET own task status={status}"

    print("PASS live endpoints: healthz/readyz/openapi/RBAC/idempotency/BOLA")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify modular_app startup gates, endpoints, and idle SIGTERM exit.")
    parser.add_argument("--binary", default="target/modular_app", help="Path to modular_app executable")
    parser.add_argument("--port", type=int, default=0, help="Loopback port (0 selects a free port)")
    args = parser.parse_args()

    binary = args.binary
    if not os.path.isfile(binary):
        raise SystemExit(f"binary not found: {binary}")

    # Startup fail-closed validation
    assert_exits_one(binary, {}, "missing tokens")
    assert_exits_one(
        binary,
        {"PUMP_USER_TOKEN": "same-tok", "PUMP_ADMIN_TOKEN": "same-tok"},
        "identical tokens",
    )
    for bad_port in ("invalid", "0", "65536", "+8080"):
        assert_exits_one(
            binary,
            {"PUMP_USER_TOKEN": USER_TOKEN, "PUMP_ADMIN_TOKEN": ADMIN_TOKEN, "PORT": bad_port},
            f"PORT={bad_port}",
        )

    port = args.port if args.port > 0 else pick_free_port()
    env = base_env()
    env["PUMP_USER_TOKEN"] = USER_TOKEN
    env["PUMP_ADMIN_TOKEN"] = ADMIN_TOKEN
    env["PORT"] = str(port)

    # Use temp files instead of OS pipes to avoid 64 KiB buffer deadlocks from AccessLog output.
    out_tmp = tempfile.TemporaryFile()
    err_tmp = tempfile.TemporaryFile()
    proc = subprocess.Popen(
        [binary],
        env=env,
        stdout=out_tmp,
        stderr=err_tmp,
    )
    try:
        wait_ready(port, proc, err_tmp, deadline_sec=5.0)
        verify_live_endpoints(port)

        if os.name == "nt":
            print("SKIP idle SIGTERM graceful exit: POSIX signal test runs on Linux CI")
            proc.terminate()
            proc.wait(timeout=5)
        else:
            proc.send_signal(signal.SIGTERM)
            rc = proc.wait(timeout=5)
            if rc != 0:
                raise AssertionError(f"idle SIGTERM expected exit 0, got {rc} (stderr={read_tmp_stderr(err_tmp)!r})")
            print("PASS idle SIGTERM graceful exit: exit=0")
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait(timeout=5)
        out_tmp.close()
        err_tmp.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
