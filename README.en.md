<div align="center">

# pump

**Zero-allocation hybrid backend library for Blood `v0.0.23`**

[Get started](#get-started) · [Examples](#examples) · [Architecture](#architecture) · [Packages](#packages) · [Benchmarks](#benchmarks) · [Security](SECURITY.md)

</div>

<p align="center">
  <a href="README.md">한국어</a> | <b>English</b>
</p>

> [!WARNING]
> **Blood (`v0.0.23`) is early pre-alpha software, and its built-in cryptography and TLS (`std.crypto`, `pkg/tls`, `pkg/jwt`) are unaudited.**
> Do not terminate untrusted production traffic with Blood TLS or built-in cryptographic primitives. `pump.redis` wraps `pkg/redis`, which performs **synchronous blocking I/O**; in a single-worker HTTP reactor, remote Redis round-trips block the event loop for their duration. See [SECURITY.md](SECURITY.md) for the full trust-boundary breakdown and operational caveats.

`pump` does not re-implement `pkg/http`'s HTTP/1.1 or HTTP/2 reactor, router, or `@derive(http.Api)`. It layers compile-time `service`/`layer` composition on top for trust-boundary middleware, linear-time validation, OpenAPI `3.1.0` generation, a test kit, and an optional static multi-module spine.

- **Zero-allocation hot paths.** Role checks (`Principal.has_role`), request IDs, `traceparent` and raw header framing scans, concurrency counters, readiness flags, retry-after math, and idempotency key checks are verified with `@budget(max_heap_allocs: 0)`.
- **Compile-time dependency injection.** `service`/`layer` wiring replaces runtime DI containers and reflection. Separating `core/` from optional packages (`ops/`, `auth_jwt/`, `store_redis/`) keeps `.Env` and `.Stdio` out of core consumers.
- **Model checking and live socket tests.** `AuthGuard` (`31` states), `Idempotency` (`23` states), `DrainState` (`5` states + `16`-edge exhaustive loop), and `ConcurrencyLimit` (`5` states) are exhaustively explored with `pkg/verify`, while CI also runs live in-flight `SIGTERM` drain and real `redis-server` Lua script checks.
- **Tiny native binaries.** On Linux x86-64 `--release`, the full middleware benchmark server compiles to `963K` (`0.94 MiB`) — `6.3x` smaller than a single-worker Go `net/http` binary (`GOMAXPROCS=1`) with `4.5x` lower steady RSS. ([CI Run `51904152169`](#benchmarks))
- **Automated version-sync gate.** `scripts/verify_version_sync.py` treats `workspace.blood` and `core/package.blood` as the single sources of truth and blocks drift across manifests, `VERSION` constants, CI, both READMEs, and `CHANGELOG.md`.

## Get started

Add only the packages your project needs by Git tag with Blood `v0.0.23` installed. Because each subdirectory differs from its package name, pass `--name` explicitly.

```sh
blood pkg add github:mmmphyun/pump@v0.4.0 --path core --name pump
# Optional: structured logs, Prometheus metrics, and live drain runner
blood pkg add github:mmmphyun/pump@v0.4.0 --path ops --name pump.ops
# Optional: JWT/JWS authenticator (built on unaudited pre-alpha pkg/jwt)
blood pkg add github:mmmphyun/pump@v0.4.0 --path auth_jwt --name pump.jwt
# Optional: Redis idempotency, GCRA rate limiting, and PING health probe (blocking pkg/redis)
blood pkg add github:mmmphyun/pump@v0.4.0 --path store_redis --name pump.redis
blood pkg lock
```

- Using `pump` alone requires no `.Env` or `.Stdio` capabilities. Installing `pump.ops` standalone resolves its sibling `pump` from the same commit via `Grant { via: ["pump.ops", "pump"], caps: [...] }`.
- Both `http` and `redis` depend on `tls` and `tls.io`, so list `tls` and `tls.io` only once in `grants` inside `workspace.blood` or consumer manifests. Duplicate entries are rejected by `blood pkg lock`.

## Examples

### Minimal API (FastAPI style)

[`examples/minimal_api/src/main.blood`](examples/minimal_api/src/main.blood) pairs `@derive(http.Api)` with `pump.Validator` and `pump.build_openapi_31`.

```blood
@derive(http.Api)
pub service Notes {
    @http.get(path: "/notes")
    fn list() -> Vec<Note>

    @http.get(path: "/notes/{id}")
    fn get(id: u64) -> Note fails { std.NotFound }

    @http.post(path: "/notes", status: 201)
    @http.body(note)
    fn create(note: NewNote) -> http.Response
}
```

- In Blood `v0.0.23`, `@derive(http.Api)` generates `Notes.Http.App` and `Notes.Http.contract()`.
- `pump.Validator` scans inputs in linear time without reflection or regexes, collects up to `64` field issues, and returns RFC 9457 `422` via `pump.validation_problem`.
- **OpenAPI 3.1 schema limit:** `pkg/http`'s `EndpointContract` only exposes `response_type: str` and `ParamContract.type_name: str`. `build_openapi_31` emits paths, methods, and parameter metadata, but does not auto-expand struct field JSON Schemas.

### Modular API (NestJS style)

[`examples/modular_app/src/main.blood`](examples/modular_app/src/main.blood) mounts `UsersTable` and `TasksTable` onto non-overlapping `route_id` ranges with `pump.mount_table` and wires the full security, observability, and graceful-drain stack.

- Route collisions fail immediately at compile/startup with `http.RouteConflict`.
- `pump.merge_module_contracts` merges contracts from multiple domain modules into a single OpenAPI `3.1.0` document.
- `pump.ops.serve_with_drain` links `DrainState` (`Starting -> Ready -> Draining -> Stopped`) to `http.SignalCycle`, flipping `/readyz` to `503` (`Cache-Control: no-store`) the instant `SIGTERM` arrives and exiting only after in-flight requests finish.

### Distributed Redis & Chained Health Probes

```blood
provide {
    pump.HealthProbe.AlwaysOk,
    pump.HealthProbe.AndFlag(db_ready_flag, "db-not-ready"),
    pump.redis.RedisHealthProbe(pump.redis.HealthConfig.basic("127.0.0.1", 6379u16)),
    pump.redis.RedisRateLimitStore(pump.redis.RateLimitConfig.basic("127.0.0.1", 6379u16)),
    pump.redis.RedisIdempotencyStore(pump.redis.Config.basic("127.0.0.1", 6379u16)),
    App,
    pump.IdempotencyWithStore(pump.IdempotencyConfig {}),
    pump.RateLimitWithStore(rl_cfg),
    pump.AuthGuard(auth_policy),
    pump.ConcurrencyLimit(pump.ConcurrencyLimitConfig {}),
    pump.HealthRoutes(drain_routes),
} {
    // serve_with_drain or TestClient
}
```

- `RedisIdempotencyStore`, `RedisRateLimitStore`, and `RedisHealthProbe` share a bounded `ClientPool` (default `8`, cap `64`) and perform all `connect`, `eval`, `ping`, and `close` calls outside `Mutex`.
- `RedisRateLimitStore` runs an atomic GCRA Lua script against Redis server `TIME`. When sharing one Redis instance across distinct policies, give each policy its own `key_prefix`.
- `RedisHealthProbe` caches `PING` results (default `1000ms`, cap `5000ms`) behind a double-checked `singleflight` guard to stop unauthenticated `/readyz` floods from amplifying blocking `PING` calls.

## Architecture

Blood enters `provide { Base, Inner, ..., Outer }` from right (`Outer`) to left (`Base`). This is the recommended `pump` pipeline order:

```mermaid
flowchart LR
    Req["HTTP Request"] --> RequestId["RequestId"]
    RequestId --> TraceContext["TraceContext"]
    TraceContext --> AccessLog["AccessLog (pump.ops)"]
    AccessLog --> Metrics["Metrics (pump.ops)"]
    Metrics --> SecurityHeaders["SecurityHeaders"]
    SecurityHeaders --> Cors["Cors"]
    Cors --> ProblemErrors["ProblemErrors"]
    ProblemErrors --> BodyLimit["BodyLimit"]
    BodyLimit --> HealthRoutes["HealthRoutes (/healthz, /readyz)"]
    HealthRoutes --> ConcurrencyLimit["ConcurrencyLimit"]
    ConcurrencyLimit --> AuthGuard["AuthGuard (401 -> 404/405 -> 403)"]
    AuthGuard --> RateLimit["RateLimit / RateLimitWithStore"]
    RateLimit --> Idempotency["Idempotency / IdempotencyWithStore"]
    Idempotency --> OpenApiRoute["OpenApiRoute (/openapi.json)"]
    OpenApiRoute --> App["App / Module Router"]
```

- Placing `RequestId` and `TraceContext` outside `AccessLog` ensures both `request_id` and native `std.log.SpanContext` are logged before `defer` clears the request slot.
- Placing `ConcurrencyLimit` inside `HealthRoutes` and outside `AuthGuard` keeps `/healthz` and `/readyz` responsive during overload while shedding excess traffic with `503` + `Retry-After` before auth or validation runs.
- In production configurations, keep `OpenApiRoute` inside `AuthGuard` and expose only `/healthz` and `/readyz` publicly.
- Keep `PrincipalSub`, `PrincipalTenant`, and `Header` rate limiters inside `AuthGuard` so unauthenticated callers cannot drain buckets or exhaust key space.
- `ProblemErrors` preserves `Allow` (`405`), `WWW-Authenticate` (`401`), `Retry-After` (`429`/`503`), and allowlisted `Cache-Control: no-store` during `4xx`/`5xx` normalization so draining `/readyz 503` responses are never cached by proxies.

## Packages

| Package | Path | Features | Declared `caps` |
|---|---|---|---|
| `pump` | `core/` | `RequestCtx`, `Validator`, `ProblemErrors`, `RequestId`, `TraceContext`, `SecurityHeaders`, `Cors`, `BodyLimit`, `ConcurrencyLimit`, `AuthGuard`, `RateLimit`, `RateLimitStore`, `RateLimitWithStore`, `Idempotency`, `IdempotencyStore`, `IdempotencyWithStore`, `DrainState`, `HealthRoutes`, `HealthProbe` combinators, `mount_table`, `build_openapi_31`, `TestClient` | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` (`http` manifest ceiling) |
| `pump.ops` | `ops/` | `AccessLog` (redacted headers + `SpanContext`), `Metrics` (`pkg/metrics`), `serve_with_drain` (`http.SignalCycle` live drain) | `pump` ceiling + `.Env`, `.Stdio` (`log` manifest ceiling) |
| `pump.jwt` | `auth_jwt/` | `JwtAuthenticator` (`pkg/jwt` + `std.sys.Clock.wall()`, `kid` rotation, gateway `ApiKey` header) | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` |
| `pump.redis` | `store_redis/` | `RedisIdempotencyStore`, `RedisRateLimitStore` (GCRA Lua), `RedisHealthProbe` (`PING` + TTL cache), bounded `ClientPool` | `.Clock`, `.Fs`, `.Net`, `.Process`, `.Random`, `.Scheduler` |

## Trust Boundaries

See [SECURITY.md](SECURITY.md) for full invariants and vulnerability reporting instructions.

| Boundary | Invariant | Verification |
|---|---|---|
| Auth precedence | Unauthenticated private requests always return `401` even on missing routes (`401 -> 404/405 -> 403`) | `pkg/verify` `31`-state exhaustion ([`core/src/auth_tests.blood`](core/src/auth_tests.blood)) |
| Overload shedding | Lock-free `Atomic<u64>` cap returns `503 + Retry-After`; private `release_inflight_slot` prevents observer bypass | `pkg/verify` `5` states + `PoolTasks` contention ([`core/src/concurrency_tests.blood`](core/src/concurrency_tests.blood)) |
| Distributed tracing | Reuses `http.TraceContext`, drops duplicate/malformed/`> 128B` headers, always mints fresh server `span_id`, trap-free `Random` fallback | Unit/negative + `AccessLog` `SpanContext` tests ([`core/src/trace_tests.blood`](core/src/trace_tests.blood), [`ops/src/access_log_tests.blood`](ops/src/access_log_tests.blood)) |
| Rate limiting (`pump` / `pump.redis`) | Raw `Header` scan (duplicate/blank/non-HTAB CTL/`> 55B` -> `400`), `InMemory` policy mismatch `503`, Redis GCRA `replicate_commands()` + `NaN`/`Inf`/future `tat` reset | Unit/negative + loopback RESP2 + live `redis-server` Lua check ([`core/src/ratelimit_tests.blood`](core/src/ratelimit_tests.blood), [`store_redis/src/redis_ratelimit_tests.blood`](store_redis/src/redis_ratelimit_tests.blood), [`scripts/verify_redis_lua.py`](scripts/verify_redis_lua.py)) |
| Idempotency (`pump` / `pump.redis`) | Principal-scoped keys, SHA-256 mismatch `422`, `InFlight` `409`, `ttl_ns == 0` fail-closed `503`, `owner_id:token` Lua fencing, `1 MiB` pre-alloc hex cap | `pkg/verify` `23` states + spy/loopback/live Lua checks ([`core/src/idempotency_tests.blood`](core/src/idempotency_tests.blood), [`store_redis/src/redis_idempotency_tests.blood`](store_redis/src/redis_idempotency_tests.blood)) |
| Drain & readiness | Monotonic `DrainState` (`0->1`, `0->2`, `1->2`, `2->3`), hidden probe errors, `RedisHealthProbe` TTL cache + double-checked `singleflight` | `pkg/verify` + live in-flight `SIGTERM` test ([`scripts/verify_graceful_drain.py`](scripts/verify_graceful_drain.py), [`store_redis/src/redis_health_tests.blood`](store_redis/src/redis_health_tests.blood)) |
| JWT auth (`pump.jwt`) | `Clock.wall()` Unix seconds, `alg: none` blocked, exact `kid` match, `leeway_secs <= 300`, CTL/whitespace claim rejection | Unit/negative tests ([`auth_jwt/src/jwt_auth_tests.blood`](auth_jwt/src/jwt_auth_tests.blood)) |
| Access log redaction | Never logs `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, `Proxy-Authorization`, query strings, or bodies | `log.Ring` integration tests ([`ops/src/access_log_tests.blood`](ops/src/access_log_tests.blood)) |
| Framing & trap safety | Duplicate/empty `Content-Length`, `CL+TE`, bare CR/LF, obs-fold, non-`tchar` names -> `400`; `5xx` bodies stripped | Negative tests + `std.Tape` fuzzing ([`core/src/middleware_tests.blood`](core/src/middleware_tests.blood), [`core/src/validate_fuzz_tests.blood`](core/src/validate_fuzz_tests.blood)) |

## Benchmarks

Targets and fairness rules live in [bench/TARGETS.md](bench/TARGETS.md), the harness in [bench/run_bench.py](bench/run_bench.py), and full Linux results in [bench/RESULTS.md](bench/RESULTS.md). Numbers below come from Linux x86-64 CI Run `51904152169` on code commit `025c7e6`.

### Deterministic Metrics (hardware-independent, Blood `0.0.23` `--release`, CI Run `51904152169`)

| Artifact | Linux x86-64 size | Notes |
|---|---:|---|
| `target/raw_http_bench_server` | `896K` (`0.87 MiB`) | Bare `pkg/http` baseline server |
| `target/pump_bench_server` | `963K` (`0.94 MiB`) | Full `pump` middleware stack (`+67K`) |
| `target/minimal_api` | `950K` | FastAPI-style minimal example |
| `target/modular_app` | `1.1M` | NestJS-style modular example + `TraceContext` + `ConcurrencyLimit` + `pump.ops` |
| `target/go_bench_server` | `5.89 MiB` | Go `1.26.12` `net/http` (`-trimpath -ldflags="-s -w"`, `GOMAXPROCS=1`) |

- Checks: `pkg: 11 verified dependencies`, `blood check` ok, `blood lint` `0` findings, `blood test` `172/172`, `blood test --release --skip-tag vm-fuzz` `171/171`.
- Live smoke: `PASS in-flight SIGTERM drain: readyz=503, inflight=201, exit=0`, `PASS live redis-server Lua verification`, all 5 external consumers (`core_only`, `with_ops`, `ops_only`, `with_jwt`, `with_redis`) passed `lock`/`check`/`test`.

### Micro-benchmarks (`blood bench -k bench_dispatch`, `-O3`, shared VM, CI Run `51904152169`)

| Benchmark | Median (ns/iter) | p95 (ns/iter) | Peak RSS |
|---|---:|---:|---:|
| `bench_middleware.bench_dispatch_bare_app` | `41.29` | `41.48` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_401` | `871.2` | `885.1` | `2.4 MiB` |
| `bench_middleware.bench_dispatch_pump_stack_authed` | `937.9` | `975.4` | `2.4 MiB` |

### E2E Cross-Language Benchmarks (includes shared-VM variance, `ubuntu-latest` 4 vCPU, `concurrency=16`, `3` client procs, `0` errors, CI Run `51904152169`)

| Target | Footprint | Cold start median | Steady RSS | S1 401 RPS (p50/p95/p99) | S2 422 RPS (p50/p95/p99) | S3 200 RPS (p50/p95/p99) | S4 201 RPS (p50/p95/p99) |
|---|---:|---:|---:|---:|---:|---:|---:|
| `pump` | `0.94 MiB` | `1.24 ms` | `2.92 MiB` | `61,064.0` (`0.27/0.38/0.41ms`) | `60,983.7` (`0.25/0.40/0.58ms`) | `66,999.0` (`0.23/0.33/0.36ms`) | `64,892.7` (`0.23/0.35/0.40ms`) |
| `raw_pkg_http` | `0.87 MiB` | `1.23 ms` | `2.82 MiB` | `69,725.7` (`0.19/0.35/0.42ms`) | `67,483.7` (`0.20/0.35/0.39ms`) | `72,065.0` (`0.20/0.34/0.40ms`) | `68,551.0` (`0.19/0.34/0.37ms`) |
| `go_net_http` | `5.89 MiB` | `2.44 ms` | `13.12 MiB` | `30,575.3` (`0.51/0.93/1.06ms`) | `26,491.7` (`0.59/1.07/1.28ms`) | `31,005.7` (`0.51/0.91/1.03ms`) | `25,786.7` (`0.61/1.11/1.30ms`) |
| `express_node` | `2.36 MiB`* | `98.68 ms` | `113.32 MiB` | `16,389.0` (`0.91/1.70/2.05ms`) | `10,171.7` (`1.44/2.69/3.58ms`) | `11,947.0` (`1.20/2.31/3.00ms`) | `11,775.7` (`1.24/2.48/2.97ms`) |
| `fastapi_uvicorn` | `9.81 MiB`* | `251.95 ms` | `94.75 MiB` | `4,159.0` (`3.80/4.39/5.32ms`) | `1,684.3` (`9.42/10.80/12.62ms`) | `2,350.3` (`6.69/7.60/7.79ms`) | `1,664.0` (`9.64/10.56/10.74ms`) |

`*` Dependency directory only, excluding runtime (`node_modules` / isolated `site-packages`).

- `pump` vs `raw_pkg_http`: **all 4 scenarios hit the `>= 85%` RPS target** (`S1 87.6%`, `S2 90.4%`, `S3 93.0%`, `S4 94.7%`). `p99` met `<= 1.2x` on `S1` (`0.97x`), `S3` (`0.90x`), and `S4` (`1.07x`), while `S2` hit `1.51x` (`0.58ms` vs `0.39ms`) including shared-VM tail variance.
- `pump` vs `go_net_http` (`GOMAXPROCS=1`): `6.3x` smaller binary, `1.97x` faster cold start, `4.5x` lower RSS, `2.00x`-`2.52x` RPS.
- `pump` vs `express_node`: `79.58x` faster cold start, `38.8x` lower RSS, `3.73x`-`6.00x` RPS.
- `pump` vs `fastapi_uvicorn`: `203.19x` faster cold start, `32.4x` lower RSS, `14.68x`-`39.00x` RPS.

## Verification Commands

```sh
python3 scripts/verify_version_sync.py
blood check
blood lint
blood test
# Release native tests excluding VM-only `@tag("vm-fuzz")` property tests
blood test --release --skip-tag vm-fuzz
blood bench -k bench_dispatch
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for workflow guidelines and [CHANGELOG.md](CHANGELOG.md) for release history.

## License

[MIT](LICENSE) — Copyright (c) 2026 mmmphyun.
