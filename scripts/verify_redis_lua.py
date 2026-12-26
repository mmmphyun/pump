#!/usr/bin/env python3
"""Verify pump.redis Lua scripts directly against a live redis-server via RESP2.

Extracts `ACQUIRE_LUA`, `COMPLETE_LUA`, `ABORT_LUA`, and `GCRA_LUA` verbatim from
Blood source files (single source of truth; no script duplication).
"""

from __future__ import annotations

import argparse
import pathlib
import re
import socket
import sys


def extract_blood_const_str(path: pathlib.Path, name: str) -> str:
    text = path.read_text(encoding="utf-8")
    pattern = rf'const\s+{re.escape(name)}:\s*str\s*=\s*\n?\s*"((?:[^"\\]|\\.)*)"'
    match = re.search(pattern, text)
    if not match:
        raise ValueError(f"could not extract {name} from {path.as_posix()}")
    raw = match.group(1)
    return raw.encode("utf-8").decode("unicode_escape")


class Resp2Client:
    def __init__(self, host: str, port: int, timeout: float = 3.0) -> None:
        self.sock = socket.create_connection((host, port), timeout=timeout)
        self.buf = bytearray()

    def close(self) -> None:
        try:
            self.sock.close()
        except OSError:
            pass

    def _read_line(self) -> bytes:
        while True:
            idx = self.buf.find(b"\r\n")
            if idx != -1:
                line = bytes(self.buf[:idx])
                del self.buf[: idx + 2]
                return line
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("unexpected EOF from redis-server")
            self.buf.extend(chunk)

    def _read_exact(self, n: int) -> bytes:
        while len(self.buf) < n:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("unexpected EOF from redis-server")
            self.buf.extend(chunk)
        data = bytes(self.buf[:n])
        del self.buf[:n]
        return data

    def _read_value(self):
        prefix = self._read_exact(1)
        if prefix == b"+":
            return self._read_line().decode("utf-8")
        if prefix == b"-":
            raise RuntimeError(f"Redis error: {self._read_line().decode('utf-8', errors='replace')}")
        if prefix == b":":
            return int(self._read_line().decode("ascii"))
        if prefix == b"$":
            length = int(self._read_line().decode("ascii"))
            if length == -1:
                return None
            data = self._read_exact(length)
            crlf = self._read_exact(2)
            if crlf != b"\r\n":
                raise ProtocolError("missing CRLF after bulk string")
            return data.decode("utf-8")
        if prefix == b"*":
            count = int(self._read_line().decode("ascii"))
            if count == -1:
                return None
            return [self._read_value() for _ in range(count)]
        raise RuntimeError(f"unexpected RESP2 prefix: {prefix!r}")

    def cmd(self, *args: str):
        parts = [f"*{len(args)}\r\n".encode("ascii")]
        for arg in args:
            enc = arg.encode("utf-8")
            parts.append(f"${len(enc)}\r\n".encode("ascii"))
            parts.append(enc)
            parts.append(b"\r\n")
        self.sock.sendall(b"".join(parts))
        return self._read_value()


class ProtocolError(RuntimeError):
    pass


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify pump.redis Lua scripts against live Redis.")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=16379)
    parser.add_argument(
        "--root",
        type=pathlib.Path,
        default=pathlib.Path(__file__).resolve().parent.parent,
    )
    args = parser.parse_args()

    root = args.root.resolve()
    idem_src = root / "store_redis/src/redis_idempotency.blood"
    rl_src = root / "store_redis/src/redis_ratelimit.blood"

    acquire_lua = extract_blood_const_str(idem_src, "ACQUIRE_LUA")
    complete_lua = extract_blood_const_str(idem_src, "COMPLETE_LUA")
    abort_lua = extract_blood_const_str(idem_src, "ABORT_LUA")
    gcra_lua = extract_blood_const_str(rl_src, "GCRA_LUA")

    client = Resp2Client(args.host, args.port)
    try:
        assert client.cmd("PING") == "PONG"
        client.cmd("FLUSHDB")

        # 1. Verify GCRA_LUA burst, throttle, and corrupted tat sanitization (NaN/Inf/1e18/1e30)
        rl_key = "pump:test:gcra"
        # burst=2 => emission=1_000_000us (1s), burst_off=1_000_000us (1s)
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "1000000") == [1, 0]
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "1000000") == [1, 0]
        denied = client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "1000000")
        assert isinstance(denied, list) and len(denied) == 2 and denied[0] == 0 and denied[1] > 0, denied

        for poison in ("nan", "inf", "-inf", "1e18", "1e30", "garbage"):
            client.cmd("SET", rl_key, poison)
            res = client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "1000000")
            assert res == [1, 0], f"failed to recover from poison tat={poison!r}: {res!r}"
            stored = client.cmd("GET", rl_key)
            assert isinstance(stored, str) and stored.isdigit(), f"non-integer stored tat: {stored!r}"

        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "0", "0") == [-1, 0]
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "nan", "0") == [-1, 0]
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "inf", "0") == [-1, 0]
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "nan") == [-1, 0]
        assert client.cmd("EVAL", gcra_lua, "1", rl_key, "1000000", "inf") == [-1, 0]

        # 2. Verify idempotency Lua fencing: ACQUIRED -> CONFLICT -> stale COMPLETE=0 -> COMPLETE=1 -> REPLAY -> MISMATCH -> ABORT
        idem_key = "pump:test:idem"
        assert client.cmd("EVAL", acquire_lua, "1", idem_key, "fp-a", "owner:1", "60000") == ["ACQUIRED"]
        assert client.cmd("EVAL", acquire_lua, "1", idem_key, "fp-a", "owner:2", "60000") == ["CONFLICT"]
        assert client.cmd("EVAL", complete_lua, "1", idem_key, "owner:2", "completed", "fp-a", "deadbeef", "60000") == 0
        assert client.cmd("EVAL", complete_lua, "1", idem_key, "owner:1", "completed", "fp-a", "deadbeef", "60000") == 1
        assert client.cmd("EVAL", acquire_lua, "1", idem_key, "fp-a", "owner:3", "60000") == ["REPLAY", "deadbeef"]
        assert client.cmd("EVAL", acquire_lua, "1", idem_key, "fp-b", "owner:4", "60000") == ["MISMATCH"]

        abort_key = "pump:test:abort"
        assert client.cmd("EVAL", acquire_lua, "1", abort_key, "fp-a", "owner:10", "60000") == ["ACQUIRED"]
        assert client.cmd("EVAL", abort_lua, "1", abort_key, "owner:99") == 0
        assert client.cmd("EVAL", abort_lua, "1", abort_key, "owner:10") == 1
        assert client.cmd("EVAL", acquire_lua, "1", abort_key, "fp-a", "owner:11", "60000") == ["ACQUIRED"]

        print("PASS live redis-server Lua verification (GCRA + poison tat + idempotency fencing)")
        return 0
    finally:
        client.close()


if __name__ == "__main__":
    raise SystemExit(main())
