"""Startup gate, live endpoint, and in-flight SIGTERM drain verification script for modular_app."""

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
        except (OSError, http.client.HTTPException) as exc:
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


MAX_HTTP_RESPONSE_BYTES = 1_048_576


def recv_http_response(sock: socket.socket, timeout: float = 5.0) -> Tuple[int, Dict[str, str], bytes]:
    deadline = time.monotonic() + timeout
    buf = bytearray()
    header_end = -1
    content_length: Optional[int] = None
    while True:
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            raise AssertionError(f"timed out reading HTTP response ({len(buf)} bytes buffered)")
        sock.settimeout(remaining)
        chunk = sock.recv(4096)
        if not chunk:
            break
        if len(buf) + len(chunk) > MAX_HTTP_RESPONSE_BYTES:
            raise AssertionError("HTTP response exceeded maximum buffer size")
        buf.extend(chunk)
        if header_end < 0:
            idx = buf.find(b"\r\n\r\n")
            if idx >= 0:
                header_end = idx + 4
                head_text = buf[:idx].decode("iso-8859-1")
                seen_cl = False
                for line in head_text.split("\r\n")[1:]:
                    if ":" not in line:
                        continue
                    k, v = line.split(":", 1)
                    kl = k.strip().lower()
                    vs = v.strip()
                    if kl == "transfer-encoding":
                        raise AssertionError(f"unexpected Transfer-Encoding in response: {vs!r}")
                    if kl == "content-length":
                        if seen_cl:
                            raise AssertionError("duplicate Content-Length in response")
                        if not vs.isascii() or not vs.isdigit():
                            raise AssertionError(f"invalid Content-Length in response: {vs!r}")
                        content_length = int(vs)
                        seen_cl = True
        if header_end >= 0 and content_length is not None and len(buf) - header_end >= content_length:
            break
    if header_end < 0:
        raise AssertionError(f"incomplete HTTP response headers: {bytes(buf)!r}")
    head_lines = buf[: header_end - 4].decode("iso-8859-1").split("\r\n")
    parts = head_lines[0].split(" ", 2)
    if (
        len(parts) < 2
        or not parts[0].startswith("HTTP/1.")
        or len(parts[1]) != 3
        or not parts[1].isascii()
        or not parts[1].isdigit()
    ):
        raise AssertionError(f"malformed status line: {head_lines[0]!r}")
    status = int(parts[1])
    headers: Dict[str, str] = {}
    for line in head_lines[1:]:
        if ":" in line:
            k, v = line.split(":", 1)
            kl = k.strip().lower()
            vs = v.strip()
            headers[kl] = f"{headers[kl]}, {vs}" if kl in headers else vs
    raw_body = bytes(buf[header_end:])
    if content_length is not None:
        if len(raw_body) < content_length:
            raise AssertionError(f"truncated HTTP body: got {len(raw_body)} < {content_length}")
        body = raw_body[:content_length]
    else:
        body = raw_body
    return status, headers, body


def verify_inflight_sigterm_drain(port: int, proc: subprocess.Popen[bytes], err_tmp) -> None:
    payload = json.dumps({"title": "inflight-drain-ok"}).encode("utf-8")
    raw_head = (
        f"POST /v1/tasks HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Authorization: Bearer {USER_TOKEN}\r\n"
        f"Content-Type: application/json\r\n"
        f"Idempotency-Key: drain-inflight-1\r\n"
        f"Content-Length: {len(payload)}\r\n"
        f"Connection: keep-alive\r\n"
        f"\r\n"
    ).encode("ascii")

    # Socket A holds an in-flight POST request with body withheld.
    sock_a = socket.create_connection(("127.0.0.1", port), timeout=5)
    # Socket B holds an in-flight GET /readyz missing its final CRLF so begin_drain_core
    # marks it close_after_write instead of closing it as an idle keep-alive socket.
    sock_b = socket.create_connection(("127.0.0.1", port), timeout=5)
    readyz_head = (
        f"GET /readyz HTTP/1.1\r\n"
        f"Host: 127.0.0.1:{port}\r\n"
        f"Connection: keep-alive\r\n"
    ).encode("ascii")
    try:
        sock_a.sendall(raw_head)
        sock_b.sendall(readyz_head)
        time.sleep(0.05)

        proc.send_signal(signal.SIGTERM)
        time.sleep(0.25)
        assert proc.poll() is None, f"server exited while requests were in-flight (rc={proc.returncode})"

        # Finish Socket B's /readyz request: must immediately observe Draining (503).
        sock_b.sendall(b"\r\n")
        status_b, headers_b, body_b = recv_http_response(sock_b, timeout=5.0)
        assert status_b == 503, f"draining /readyz status={status_b} body={body_b!r}"
        assert headers_b.get("cache-control") == "no-store", (
            f"draining /readyz Cache-Control={headers_b.get('cache-control')!r}"
        )
        assert headers_b.get("connection", "").lower() == "close", (
            f"draining /readyz Connection={headers_b.get('connection')!r}"
        )
        ctype_b = headers_b.get("content-type", "").split(";", 1)[0].strip().lower()
        assert ctype_b == "application/problem+json", (
            f"draining /readyz Content-Type={headers_b.get('content-type')!r}"
        )
        assert json.loads(body_b.decode("utf-8"))["status"] == 503, (
            f"unexpected draining /readyz body: {body_b!r}"
        )

        # Complete Socket A's withheld body and confirm the in-flight write finishes with 201.
        sock_a.sendall(payload)
        status_a, headers_a, body_a = recv_http_response(sock_a, timeout=5.0)
        assert status_a == 201, f"in-flight POST status={status_a} body={body_a!r}"
        assert headers_a.get("connection", "").lower() == "close", (
            f"in-flight POST Connection={headers_a.get('connection')!r}"
        )
        created_a = json.loads(body_a.decode("utf-8"))
        assert created_a["title"] == "inflight-drain-ok" and created_a["owner"] == "bob", (
            f"unexpected in-flight payload: {created_a!r}"
        )
    finally:
        sock_a.close()
        sock_b.close()

    rc = proc.wait(timeout=5)
    stderr_text = read_tmp_stderr(err_tmp)
    if rc != 0:
        raise AssertionError(f"in-flight SIGTERM expected exit 0, got {rc} (stderr={stderr_text!r})")
    stderr_lower = stderr_text.lower()
    for bad_marker in ("panic", "runtime trap", "exit 101"):
        if bad_marker in stderr_lower:
            raise AssertionError(f"unexpected error marker {bad_marker!r} in stderr: {stderr_text!r}")
    print("PASS in-flight SIGTERM drain: readyz=503, inflight=201, exit=0")


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify modular_app startup gates, endpoints, and in-flight SIGTERM drain.")
    parser.add_argument("--binary", default="target/modular_app", help="Path to modular_app executable")
    parser.add_argument("--port", type=int, default=0, help="Loopback port (0 selects a free port)")
    args = parser.parse_args()

    binary = args.binary
    if not os.path.isfile(binary):
        raise SystemExit(f"binary not found: {binary}")

    # Startup fail-closed validation
    assert_exits_one(binary, {}, "missing tokens")
    assert_exits_one(binary, {"PUMP_USER_TOKEN": USER_TOKEN}, "single user token only")
    assert_exits_one(binary, {"PUMP_ADMIN_TOKEN": ADMIN_TOKEN}, "single admin token only")
    assert_exits_one(
        binary,
        {"PUMP_USER_TOKEN": "   ", "PUMP_ADMIN_TOKEN": ADMIN_TOKEN},
        "blank user token",
    )
    assert_exits_one(
        binary,
        {"PUMP_USER_TOKEN": USER_TOKEN, "PUMP_ADMIN_TOKEN": "   "},
        "blank admin token",
    )
    assert_exits_one(
        binary,
        {"PUMP_USER_TOKEN": "same-tok", "PUMP_ADMIN_TOKEN": "same-tok"},
        "identical tokens",
    )
    for bad_port in ("invalid", "0", "08080", "65536", "+8080"):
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
    out_tmp = None
    err_tmp = None
    proc: Optional[subprocess.Popen[bytes]] = None
    try:
        out_tmp = tempfile.TemporaryFile()
        err_tmp = tempfile.TemporaryFile()
        proc = subprocess.Popen(
            [binary],
            env=env,
            stdout=out_tmp,
            stderr=err_tmp,
        )
        wait_ready(port, proc, err_tmp, deadline_sec=5.0)
        verify_live_endpoints(port)

        if os.name == "nt":
            print("SKIP in-flight SIGTERM drain: POSIX signal test runs on Linux CI")
            proc.terminate()
            proc.wait(timeout=5)
        else:
            verify_inflight_sigterm_drain(port, proc, err_tmp)
    finally:
        if proc is not None and proc.poll() is None:
            try:
                proc.kill()
                proc.wait(timeout=5)
            except ProcessLookupError:
                pass
        if out_tmp is not None:
            out_tmp.close()
        if err_tmp is not None:
            err_tmp.close()

    return 0


if __name__ == "__main__":
    sys.exit(main())
