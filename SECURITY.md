# Security Policy

## Pre-Alpha Upstream Warning

> **WARNING:** Blood (`v0.0.23`) is early pre-alpha software with no backward compatibility guarantees before 1.0. Blood's own cryptography and TLS (`std.crypto`, `std.hash` BLAKE3, `pkg/tls`, `pkg/jwt`) are **unaudited**. **Do not expose `pump` with Blood TLS or built-in cryptographic primitives directly to untrusted production traffic.**

`pump` separates authentication behind the pluggable `pump.Authenticator` service so callers can supply an externally audited verifier or terminate TLS and JWT verification at an edge proxy.

## Trust Boundary Invariants

1. **Auth & Throttle Precedence (`401 -> 404/405 -> 403`):**
   - Non-public routes authenticate credentials before checking route existence (`404`/`405`), before checking roles/scopes (`403`), and before deducting per-principal rate-limit tokens (`429`).
   - Public routes are fail-closed by default: zero routes are public unless explicitly allowlisted.
2. **Server-Enforced Identity:**
   - `Principal` is populated solely from `Authenticator.authenticate`. Client headers such as `X-User-Id`, `X-Tenant-Id`, `X-Roles`, or `X-Scopes` are never read or trusted.
   - `RequestCtx` is non-`shareable` and cleared on request entry and exit via `defer` to prevent cross-request state leakage.
3. **Header, Framing & Body Safety:**
   - Incoming `X-Request-Id` values are accepted by default (`accept_client_header: true`, opt-out via `false`) and strictly restricted to `[A-Za-z0-9._-]` within `1..=max_len` bytes; invalid or oversized values are discarded and replaced with a server-generated correlation ID.
   - `TraceContext` reuses `pkg/http`'s `http.TraceContext`, scans raw headers in one zero-alloc pass to reject duplicate/malformed/oversized (`> 128` bytes) `traceparent` headers, always mints a fresh server `span_id` (`http.TraceContext.child`), and falls back without trapping if `std.sys.Random` fails or returns all zeros.
   - `RateLimitKey.Header` scans raw headers to reject duplicate, malformed, empty/blank, non-HTAB CTL, non-UTF-8, or oversized (`> 55` bytes) header values with `400` before invoking `RateLimitStore`. `PrincipalSub` rejects blank subjects with `401`; `PrincipalTenant` rejects blank subjects with `401` and blank tenants with `400`.
   - `check_body_limit` rejects duplicate/empty `Content-Length`, `CL+TE`, non-chunked `Transfer-Encoding`, unterminated headers, and mismatched raw vs parsed `Content-Length` with `400`.
   - `ProblemErrors` strips arbitrary response headers on `4xx`/`5xx` normalization while preserving `Allow` (`405`), `WWW-Authenticate` (`401`), `Retry-After` (`429`/`503`), and allowlisted `Cache-Control: no-store` so draining `/readyz 503` responses are never cached.
   - `pump.ops` access logging redacts `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, and `Proxy-Authorization` unconditionally, attaches validated `std.log.SpanContext` natively, and never logs query strings or bodies.
4. **Overload Shedding & Readiness Safety:**
   - `ConcurrencyLimit` enforces a lock-free `Atomic<u64>` in-flight cap (`max_inflight == 0` fails initialization with `ZeroMaxInflight`), rejects excess requests immediately with RFC 9457 `503` + `Retry-After` (clamped `>= 1s`) before `AuthGuard`, and keeps `release_inflight_slot` private so `InflightCounter.share()` observers cannot bypass the cap.
   - `HealthRoutes` returns fixed `{"status":"not_ready"}` (or RFC 9457 `{"title":"Service Unavailable","status":503}` behind `ProblemErrors`) with `Cache-Control: no-store` and never exposes probe error strings (`HealthProbe.Fail`, `HealthProbe.AndFlag`, `RedisHealthProbe`).
5. **Trap Avoidance on Untrusted Input:**
   - Runtime traps in Blood HTTP handlers terminate the server process with exit code `101`, skipping `defer` and graceful drain. `pump` avoids unchecked indexing, unchecked overflow, and non-boundary UTF-8 slicing on request data.
6. **HashDoS Mitigation:**
   - `std.Map`/`std.Set` are unseeded. `pump` avoids unbounded unseeded maps on untrusted HTTP keys, relying on constant-time linear scans for bounded static token tables and bounded `max_keys` caps on in-memory rate limiters.

## Optional Package Security Notes

### `pump.jwt` (`auth_jwt/`)
- Built on Blood's **unaudited** pre-alpha `std.crypto` and `pkg/jwt`. Do not terminate untrusted production JWT verification with `pump.jwt` without external auditing.
- Enforces `std.sys.Clock.wall()` Unix epoch seconds (never monotonic `Clock.now()`), explicit non-empty `allowed_algorithms`, `alg: "none"` rejection, `require_exp: true`, `require_sub: true`, exact `kid` matching without fallback to keyless entries, and `MAX_JWT_LEEWAY_SECS = 300`.
- Rejects ASCII control characters and leading/trailing whitespace in `sub`, `tenant_id`, `roles`, and `scopes`, and bounds token/claim sizes. When placed behind `pump.AuthGuard`, `pump.MAX_CREDENTIAL_LEN` (`4096` bytes) applies before `MAX_JWT_TOKEN_BYTES` (`16_384` bytes).
- Gateway `Credentials.ApiKey` tokens are accepted only when `accept_api_key_header` is explicitly configured and matches the header name case-insensitively.

### `pump.redis` (`store_redis/`)
- `pkg/redis` performs **synchronous blocking I/O**. Calling `RedisIdempotencyStore`, `RedisRateLimitStore`, or `RedisHealthProbe` directly inside a single-worker HTTP reactor blocks the entire event loop for the duration of Redis round-trips (each `connect`/`read`/`write` timeout independently bounded to `1..=5000ms`). Use low-latency local/LAN Redis or multi-worker sharding.
- All three layers share a bounded `ClientPool` (`idle: Option<redis.Client>`, `active <= max_conns`, default `8`, hard cap `64`) with all `connect`/`eval`/`ping`/`close` calls outside `Mutex` to prevent unbounded TCP connect storms under burst traffic.
- Optional `rediss://` TLS connections rely on Blood's **unaudited** pre-alpha `pkg/tls` and `std.crypto`.
- **`RedisIdempotencyStore`:** All `acquire`/`complete`/`abort` transitions execute atomic Lua `EVAL` scripts fenced by a per-instance CSPRNG `owner_id` (32 hex chars) combined with monotonic request `token` (`owner_id:token`) to prevent cross-instance ABA collisions. Fails closed with `Unavailable503` on connection/timeout/protocol/corrupted-payload errors and whenever `policy.ttl_ns == 0`. Enforces `MAX_CACHED_BODY_BYTES_CAP = 1 MiB`, pre-allocation hex length caps in `decode_cached_response_hex`, strict RFC 9110 CTL checks (allowing only `HTAB` in replay header values), and duplicate header rejection across the 6 allowlisted replay headers. When `policy.inflight_lease_ns == 0`, substitutes `policy.ttl_ns` as the key expiration bound.
- **`RedisRateLimitStore`:** Executes an atomic GCRA Lua script using Redis server `TIME` (avoiding cross-instance clock skew) with conditional `redis.replicate_commands()` for Redis 5/6 compatibility. Sanitizes `ARGV` (`NaN`/`Inf`) and corrupted stored `tat` values (`NaN`, `Inf`, `< now`, `> now + burst_off + emission`) to prevent permanent lockouts or `503`s, formats stored `tat` with `string.format('%.0f', ...)`, bounds window size to `MAX_GCRA_WINDOW_US = 10^15 us`, and clamps minimum emission interval to `1us` (`1,000,000 RPS` ceiling). Uses domain-separated SHA-256 keys (`"pump-redis-rl-v1"` + variant tag + ASCII-lowercased header name). Separate `key_prefix` instances must be used when sharing Redis across distinct policies, and `RateLimitKey.Header` should sit behind `AuthGuard`. Fails closed with `Unavailable503` on errors, `Rate.zero()`, or pool exhaustion.
- **`RedisHealthProbe`:** Short-circuits fail-fast if an inner `pump.HealthProbe` fails. Protects unauthenticated `/readyz` against synchronous blocking `PING` amplification DoS with a TTL cache (`DEFAULT_HEALTH_CACHE_TTL_MS = 1000`, `MAX_HEALTH_CACHE_TTL_MS = 5000`, `0` opts out) plus a double-checked `Atomic<bool>` singleflight guard (cold concurrent misses fail closed). Accepts only ASCII case-insensitive `"PONG"`, discards sockets on errors/non-`PONG`, and always returns the fixed message `"redis health probe failed"`.
- Note: `RateLimitStore.InMemory` fails closed (`Unavailable503`) if invoked with a `policy` that differs from its initialized `config` (except `policy.burst == 0` -> `ExceedsBurst`).

## Reporting a Vulnerability

Please report security issues privately through GitHub Security Advisories (`mmmphyun/pump` -> Security -> Report a vulnerability). Do not open public issues for exploitable vulnerabilities.
