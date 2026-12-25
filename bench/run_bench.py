"""Cross-language single-worker HTTP benchmark harness for pump.

Measures:
- Deployable footprint (single native binary vs isolated dependency packages).
- Cold-start latency (median ms until GET /readyz returns 200).
- Steady RSS (MiB) after load (exact target process PID).
- Keep-alive HTTP/1.1 throughput (RPS) and latency percentiles (p50/p95/p99 ms)
  across scenarios S1 (401), S2 (422), S3 (200), and S4 (201).
"""

from __future__ import annotations

import argparse
import asyncio
import concurrent.futures
import json
import os
import platform
import shutil
import signal
import socket
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BENCH_TOKEN = "pump-bench-bearer-token-2026"

SCENARIOS = [
    ("S1_401_reject", "GET", "/v1/tasks/1", {}, b"", 401),
    (
        "S2_422_validate",
        "POST",
        "/v1/tasks",
        {"Authorization": f"Bearer {BENCH_TOKEN}", "Content-Type": "application/json"},
        b'{"title":"","priority":9}',
        422,
    ),
    ("S3_200_read", "GET", "/v1/tasks/1", {"Authorization": f"Bearer {BENCH_TOKEN}"}, b"", 200),
    (
        "S4_201_create",
        "POST",
        "/v1/tasks",
        {"Authorization": f"Bearer {BENCH_TOKEN}", "Content-Type": "application/json"},
        b'{"title":"bench task","priority":3}',
        201,
    ),
]


def build_raw_http_request(method: str, path: str, headers: dict[str, str], body: bytes) -> bytes:
    lines = [f"{method} {path} HTTP/1.1", "Host: 127.0.0.1", "Connection: keep-alive"]
    for k, v in headers.items():
        lines.append(f"{k}: {v}")
    if body:
        lines.append(f"Content-Length: {len(body)}")
    return ("\r\n".join(lines) + "\r\n\r\n").encode("ascii") + body


def wait_for_port_closed(host: str, port: int, timeout_s: float = 5.0) -> None:
    deadline = time.perf_counter() + timeout_s
    while time.perf_counter() < deadline:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.05)
        try:
            if sock.connect_ex((host, port)) != 0:
                return
        finally:
            sock.close()
        time.sleep(0.01)


def wait_for_ready_sync(host: str, port: int, timeout_s: float = 15.0) -> float:
    req = b"GET /readyz HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"
    t0 = time.perf_counter()
    deadline = t0 + timeout_s
    while time.perf_counter() < deadline:
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(0.1)
        try:
            if sock.connect_ex((host, port)) == 0:
                sock.sendall(req)
                data = sock.recv(4096)
                if b" 200 " in data.split(b"\r\n", 1)[0]:
                    return (time.perf_counter() - t0) * 1000.0
        except OSError:
            pass
        finally:
            sock.close()
        time.sleep(0.001)
    raise TimeoutError(f"Server on {host}:{port} did not become ready within {timeout_s}s")


def get_rss_mib(pid: int) -> float | None:
    if sys.platform.startswith("linux"):
        try:
            for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8").splitlines():
                if line.startswith("VmRSS:"):
                    return round(int(line.split()[1]) / 1024.0, 2)
        except OSError:
            return None
    elif sys.platform == "win32":
        try:
            ps_script = (
                f"$pids = @({pid}); "
                f"$queue = @({pid}); "
                "while ($queue.Count -gt 0) { "
                "$cur = $queue[0]; $queue = @($queue | Select-Object -Skip 1); "
                "$kids = Get-CimInstance Win32_Process -Filter \"ParentProcessId=$cur\" | Select-Object -ExpandProperty ProcessId; "
                "foreach ($k in $kids) { if ($pids -notcontains $k) { $pids += $k; $queue += $k } } "
                "} "
                "$sum = 0; "
                "foreach ($p in $pids) { try { $sum += (Get-Process -Id $p -ErrorAction Stop).WorkingSet64 } catch {} } "
                "Write-Output $sum"
            )
            out = subprocess.check_output(
                ["powershell", "-NoProfile", "-Command", ps_script],
                text=True,
                stderr=subprocess.DEVNULL,
            ).strip()
            return round(int(out) / (1024.0 * 1024.0), 2)
        except (subprocess.SubprocessError, ValueError):
            return None
    return None


def dir_size_bytes(path: Path) -> int:
    if not path.exists():
        return 0
    if path.is_file():
        return path.stat().st_size
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())


def stop_process_tree(proc: subprocess.Popen[bytes]) -> None:
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/T", "/F", "/PID", str(proc.pid)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            check=False,
        )
    else:
        try:
            os.killpg(os.getpgid(proc.pid), signal.SIGTERM)
        except ProcessLookupError:
            pass
    try:
        proc.wait(timeout=3.0)
    except subprocess.TimeoutExpired:
        if sys.platform != "win32":
            try:
                os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
            except ProcessLookupError:
                pass
        proc.kill()
        proc.wait(timeout=3.0)


def popen_group(cmd: list[str], env: dict[str, str], cwd: Path) -> subprocess.Popen[bytes]:
    if sys.platform == "win32":
        return subprocess.Popen(
            cmd,
            env=env,
            cwd=cwd,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP,
        )
    return subprocess.Popen(
        cmd,
        env=env,
        cwd=cwd,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )


async def read_http1_response(reader: asyncio.StreamReader) -> int:
    head = await reader.readuntil(b"\r\n\r\n")
    parts = head.split(b"\r\n", 1)[0].split(b" ")
    status = int(parts[1]) if len(parts) >= 2 else 0
    content_length = None
    chunked = False
    for raw_line in head.split(b"\r\n")[1:]:
        low = raw_line.lower()
        if low.startswith(b"content-length:"):
            content_length = int(raw_line.split(b":", 1)[1].strip())
        elif low.startswith(b"transfer-encoding:") and b"chunked" in low:
            chunked = True
    if chunked:
        while True:
            size_line = await reader.readuntil(b"\r\n")
            size = int(size_line.split(b";", 1)[0].strip(), 16)
            if size == 0:
                await reader.readuntil(b"\r\n")
                break
            await reader.readexactly(size + 2)
    elif content_length is not None and content_length > 0:
        await reader.readexactly(content_length)
    return status


async def _run_worker_group(
    port: int,
    raw_req: bytes,
    expected_status: int,
    concurrency: int,
    warmup_s: float,
    duration_s: float,
) -> tuple[int, int, list[float]]:
    latencies_ms: list[float] = []
    errors = 0
    count = 0

    async def worker(stop_at: float, record: bool) -> None:
        nonlocal errors, count
        reader, writer = await asyncio.open_connection("127.0.0.1", port)
        try:
            while time.perf_counter() < stop_at:
                t0 = time.perf_counter()
                writer.write(raw_req)
                await writer.drain()
                status = await read_http1_response(reader)
                dt_ms = (time.perf_counter() - t0) * 1000.0
                if record:
                    if status == expected_status:
                        count += 1
                        latencies_ms.append(dt_ms)
                    else:
                        errors += 1
        except (OSError, asyncio.IncompleteReadError, ValueError):
            if record:
                errors += 1
        finally:
            writer.close()
            try:
                await writer.wait_closed()
            except OSError:
                pass

    await asyncio.gather(*(worker(time.perf_counter() + warmup_s, False) for _ in range(concurrency)))
    t_start = time.perf_counter()
    await asyncio.gather(*(worker(t_start + duration_s, True) for _ in range(concurrency)))
    return count, errors, latencies_ms


def _worker_proc_entry(args: tuple[int, bytes, int, int, float, float]) -> tuple[int, int, list[float]]:
    return asyncio.run(_run_worker_group(*args))


def run_scenario_parallel(
    port: int,
    raw_req: bytes,
    expected_status: int,
    concurrency: int,
    warmup_s: float,
    duration_s: float,
    client_procs: int,
) -> dict[str, Any]:
    procs = max(1, min(client_procs, concurrency))
    base_c = concurrency // procs
    rem = concurrency % procs
    slices = [base_c + (1 if i < rem else 0) for i in range(procs)]

    t_start = time.perf_counter()
    if procs == 1:
        total_count, total_errors, all_lat = _worker_proc_entry(
            (port, raw_req, expected_status, concurrency, warmup_s, duration_s)
        )
        elapsed = duration_s
    else:
        total_count = 0
        total_errors = 0
        all_lat: list[float] = []
        with concurrent.futures.ProcessPoolExecutor(max_workers=procs) as pool:
            futs = [
                pool.submit(_worker_proc_entry, (port, raw_req, expected_status, c, warmup_s, duration_s))
                for c in slices
            ]
            for fut in futs:
                cnt, errs, lats = fut.result()
                total_count += cnt
                total_errors += errs
                all_lat.extend(lats)
        # Subtract warmup approximately; worker processes run concurrently.
        elapsed = max(0.001, duration_s)

    all_lat.sort()

    def pct(p: float) -> float:
        if not all_lat:
            return 0.0
        idx = min(len(all_lat) - 1, int(round((p / 100.0) * (len(all_lat) - 1))))
        return round(all_lat[idx], 3)

    return {
        "requests": total_count,
        "errors": total_errors,
        "elapsed_s": round(elapsed, 3),
        "rps": round(total_count / elapsed, 1),
        "p50_ms": pct(50.0),
        "p95_ms": pct(95.0),
        "p99_ms": pct(99.0),
        "wall_s": round(time.perf_counter() - t_start, 3),
    }


def setup_isolated_fastapi_venv(tmp_dir: Path) -> tuple[Path, int] | None:
    uv_exe = shutil.which("uv")
    if not uv_exe:
        return None
    venv_dir = tmp_dir / "fastapi-venv"
    subprocess.run([uv_exe, "venv", str(venv_dir)], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    py_exe = venv_dir / ("Scripts/python.exe" if sys.platform == "win32" else "bin/python")
    subprocess.run(
        [uv_exe, "pip", "install", "--python", str(py_exe), "--quiet", "fastapi==0.115.12", "uvicorn==0.34.2"],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    sp_dir = venv_dir / ("Lib/site-packages" if sys.platform == "win32" else next((venv_dir / "lib").glob("python*/site-packages")).relative_to(venv_dir))
    return py_exe, dir_size_bytes(sp_dir)


def measure_target(
    name: str,
    cmd: list[str],
    port: int,
    env: dict[str, str],
    cwd: Path,
    footprint_bytes: int,
    footprint_note: str,
    concurrency: int,
    warmup_s: float,
    duration_s: float,
    cold_runs: int,
    client_procs: int,
) -> dict[str, Any]:
    wait_for_port_closed("127.0.0.1", port)
    cold_samples: list[float] = []
    for _ in range(cold_runs):
        proc = popen_group(cmd, env, cwd)
        try:
            cold_samples.append(wait_for_ready_sync("127.0.0.1", port))
        finally:
            stop_process_tree(proc)
            wait_for_port_closed("127.0.0.1", port)

    proc = popen_group(cmd, env, cwd)
    try:
        wait_for_ready_sync("127.0.0.1", port)
        scenarios_out: dict[str, Any] = {}
        for s_name, method, path, headers, body, expected_status in SCENARIOS:
            raw_req = build_raw_http_request(method, path, headers, body)
            scenarios_out[s_name] = run_scenario_parallel(
                port, raw_req, expected_status, concurrency, warmup_s, duration_s, client_procs
            )
        rss_mib = get_rss_mib(proc.pid)
    finally:
        stop_process_tree(proc)
        wait_for_port_closed("127.0.0.1", port)

    return {
        "name": name,
        "footprint_mib": round(footprint_bytes / (1024.0 * 1024.0), 2),
        "footprint_note": footprint_note,
        "cold_start_median_ms": round(statistics.median(cold_samples), 2),
        "cold_start_samples_ms": [round(x, 2) for x in cold_samples],
        "steady_rss_mib": rss_mib,
        "scenarios": scenarios_out,
    }


def render_markdown(results: dict[str, Any]) -> str:
    env = results["environment"]
    lines = [
        "# `pump` 정량 벤치마크 결과 (`bench/RESULTS.md`)",
        "",
        f"- **OS / Arch:** `{env['os']}` / `{env['arch']}`",
        f"- **CPU Count:** `{env['cpu_count']}`",
        f"- **CI Run ID:** `{env['ci_run_id']}`",
        f"- **Concurrency:** `{env['concurrency']}` (`{env['client_procs']}` client procs) | **Warmup:** `{env['warmup_s']}s` | **Duration:** `{env['duration_s']}s`",
        "",
        "## 배포 크기 / 기동 / 메모리",
        "",
        "| 대상 | 배포 크기 (MiB) | 비고 | 콜드 스타트 중앙값 (ms) | 안정 RSS (MiB) |",
        "|---|---:|---|---:|---:|",
    ]
    for item in results["targets"]:
        rss = "-" if item["steady_rss_mib"] is None else f"{item['steady_rss_mib']:.2f}"
        lines.append(
            f"| {item['name']} | {item['footprint_mib']:.2f} | {item['footprint_note']} | {item['cold_start_median_ms']:.2f} | {rss} |"
        )

    lines.extend(["", "## 처리량 (RPS) 및 지연 (p50 / p95 / p99 ms)", ""])
    lines.append("| 대상 | S1 401 RPS (p50/p95/p99) | S2 422 RPS (p50/p95/p99) | S3 200 RPS (p50/p95/p99) | S4 201 RPS (p50/p95/p99) | 총 에러 |")
    lines.append("|---|---:|---:|---:|---:|---:|")
    for item in results["targets"]:
        cells = []
        total_err = 0
        for s_name, *_ in SCENARIOS:
            s = item["scenarios"][s_name]
            total_err += s["errors"]
            cells.append(f"{s['rps']:.1f} ({s['p50_ms']:.2f}/{s['p95_ms']:.2f}/{s['p99_ms']:.2f}ms)")
        lines.append(f"| {item['name']} | " + " | ".join(cells) + f" | {total_err} |")

    by_name = {t["name"]: t for t in results["targets"]}
    if "pump" in by_name and "raw_pkg_http" in by_name:
        lines.extend(["", "## `pump` 미들웨어 오버헤드 (`pump` / `raw_pkg_http`)", ""])
        for s_name, *_ in SCENARIOS:
            p_s = by_name["pump"]["scenarios"][s_name]
            r_s = by_name["raw_pkg_http"]["scenarios"][s_name]
            p_rps, r_rps = p_s["rps"], r_s["rps"]
            ratio = (p_rps / r_rps * 100.0) if r_rps > 0 else 0.0
            p50_ratio = (p_s["p50_ms"] / r_s["p50_ms"]) if r_s["p50_ms"] > 0 else 0.0
            p95_ratio = (p_s["p95_ms"] / r_s["p95_ms"]) if r_s["p95_ms"] > 0 else 0.0
            p99_ratio = (p_s["p99_ms"] / r_s["p99_ms"]) if r_s["p99_ms"] > 0 else 0.0
            lines.append(
                f"- `{s_name}`: `{ratio:.1f}%` RPS (`{p_rps:.1f}` vs `{r_rps:.1f}`), "
                f"p50 `{p50_ratio:.2f}x`, p95 `{p95_ratio:.2f}x`, p99 `{p99_ratio:.2f}x`"
            )

    for peer_key, peer_label in (
        ("go_net_http", "Go net/http (GOMAXPROCS=1)"),
        ("fastapi_uvicorn", "FastAPI + Uvicorn"),
        ("express_node", "Express / Node.js"),
    ):
        if "pump" in by_name and peer_key in by_name:
            lines.extend(["", f"## `pump` vs {peer_label}", ""])
            p_cold = by_name["pump"]["cold_start_median_ms"]
            o_cold = by_name[peer_key]["cold_start_median_ms"]
            if p_cold > 0:
                lines.append(f"- 콜드 스타트: `{o_cold / p_cold:.2f}x` (`{p_cold:.2f}ms` vs `{o_cold:.2f}ms`)")
            p_rss = by_name["pump"]["steady_rss_mib"]
            o_rss = by_name[peer_key]["steady_rss_mib"]
            if p_rss and o_rss and p_rss > 0:
                lines.append(f"- 안정 RSS: `{o_rss / p_rss:.1f}x` 낮음 (`{p_rss:.2f}` vs `{o_rss:.2f}` MiB)")
            for s_name, *_ in SCENARIOS:
                p_rps = by_name["pump"]["scenarios"][s_name]["rps"]
                o_rps = by_name[peer_key]["scenarios"][s_name]["rps"]
                speedup = (p_rps / o_rps) if o_rps > 0 else 0.0
                lines.append(f"- `{s_name}`: `{speedup:.2f}x` RPS (`{p_rps:.1f}` vs `{o_rps:.1f}`)")

    if results.get("skipped"):
        lines.extend(["", "## 건너뛴 비교군", ""])
        for s in results["skipped"]:
            lines.append(f"- {s}")

    return "\n".join(lines) + "\n"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--concurrency", type=int, default=16)
    parser.add_argument("--client-procs", type=int, default=4)
    parser.add_argument("--warmup", type=float, default=0.5)
    parser.add_argument("--duration", type=float, default=2.0)
    parser.add_argument("--cold-runs", type=int, default=5)
    parser.add_argument("--skip-baselines", action="store_true")
    parser.add_argument("--json-out", type=Path, default=ROOT / "bench" / "results.json")
    parser.add_argument("--md-out", type=Path, default=ROOT / "bench" / "RESULTS.md")
    args = parser.parse_args()

    ext = ".exe" if sys.platform == "win32" else ""
    pump_bin = ROOT / "target" / f"pump_bench_server{ext}"
    raw_bin = ROOT / "target" / f"raw_http_bench_server{ext}"

    targets: list[dict[str, Any]] = []
    skipped: list[str] = []
    base_env = os.environ.copy()

    if pump_bin.exists():
        targets.append(
            measure_target(
                "pump",
                [str(pump_bin)],
                18080,
                base_env | {"PORT": "18080"},
                ROOT,
                pump_bin.stat().st_size,
                "single native exe",
                args.concurrency,
                args.warmup,
                args.duration,
                args.cold_runs,
                args.client_procs,
            )
        )
    else:
        skipped.append(f"`pump` 바이너리 없음: {pump_bin}")

    if raw_bin.exists():
        targets.append(
            measure_target(
                "raw_pkg_http",
                [str(raw_bin)],
                18081,
                base_env | {"PORT": "18081"},
                ROOT,
                raw_bin.stat().st_size,
                "single native exe",
                args.concurrency,
                args.warmup,
                args.duration,
                args.cold_runs,
                args.client_procs,
            )
        )
    else:
        skipped.append(f"`raw_pkg_http` 바이너리 없음: {raw_bin}")

    if not args.skip_baselines:
        go_bin = ROOT / "target" / f"go_bench_server{ext}"
        if go_bin.exists():
            targets.append(
                measure_target(
                    "go_net_http",
                    [str(go_bin)],
                    18084,
                    base_env | {"PORT": "18084", "GOMAXPROCS": "1"},
                    ROOT,
                    go_bin.stat().st_size,
                    "single native exe (GOMAXPROCS=1)",
                    args.concurrency,
                    args.warmup,
                    args.duration,
                    args.cold_runs,
                    args.client_procs,
                )
            )
        else:
            skipped.append(f"`go_net_http` 바이너리 없음: {go_bin}")

        fastapi_dir = ROOT / "bench" / "baselines" / "fastapi_app"
        with tempfile.TemporaryDirectory(prefix="pump-bench-py-") as tmp:
            venv_info = setup_isolated_fastapi_venv(Path(tmp)) if (fastapi_dir / "app.py").exists() else None
            if venv_info is not None:
                py_exe, sp_bytes = venv_info
                targets.append(
                    measure_target(
                        "fastapi_uvicorn",
                        [
                            str(py_exe),
                            "-m",
                            "uvicorn",
                            "app:app",
                            "--host",
                            "127.0.0.1",
                            "--port",
                            "18082",
                            "--workers",
                            "1",
                            "--log-level",
                            "error",
                            "--no-access-log",
                        ],
                        18082,
                        base_env | {"PYTHONUNBUFFERED": "1"},
                        fastapi_dir,
                        sp_bytes + dir_size_bytes(fastapi_dir),
                        "site-packages only (excludes Python runtime)",
                        args.concurrency,
                        args.warmup,
                        args.duration,
                        args.cold_runs,
                        args.client_procs,
                    )
                )
            else:
                skipped.append("`fastapi_uvicorn`: `uv` 또는 `app.py` 없음")

        node_dir = ROOT / "bench" / "baselines" / "node_app"
        node_exe = shutil.which("node")
        if node_exe and (node_dir / "node_modules" / "express").exists():
            targets.append(
                measure_target(
                    "express_node",
                    [node_exe, "server.mjs"],
                    18083,
                    base_env | {"PORT": "18083"},
                    node_dir,
                    dir_size_bytes(node_dir),
                    "node_modules only (excludes Node runtime)",
                    args.concurrency,
                    args.warmup,
                    args.duration,
                    args.cold_runs,
                    args.client_procs,
                )
            )
        else:
            skipped.append("`express_node`: `node` 또는 `node_modules/express` 미설치")

    results = {
        "environment": {
            "os": platform.platform(),
            "arch": platform.machine(),
            "cpu_count": os.cpu_count(),
            "ci_run_id": os.environ.get("GITHUB_RUN_ID", "local"),
            "concurrency": args.concurrency,
            "client_procs": args.client_procs,
            "warmup_s": args.warmup,
            "duration_s": args.duration,
        },
        "targets": targets,
        "skipped": skipped,
    }
    args.json_out.write_text(json.dumps(results, indent=2), encoding="utf-8")
    args.md_out.write_text(render_markdown(results), encoding="utf-8")
    print(render_markdown(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
