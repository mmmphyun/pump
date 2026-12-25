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
   - `check_body_limit` rejects duplicate/empty `Content-Length`, `CL+TE`, non-chunked `Transfer-Encoding`, unterminated headers, and mismatched raw vs parsed `Content-Length` with `400`.
   - `ProblemErrors` strips arbitrary response headers on `4xx`/`5xx` normalization while preserving strictly allowlisted `Cache-Control: no-store` so draining `/readyz 503` responses are never cached.
   - `pump.ops` access logging redacts `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, and `Proxy-Authorization` unconditionally and never logs bodies.
4. **Trap Avoidance on Untrusted Input:**
   - Runtime traps in Blood HTTP handlers terminate the server process with exit code `101`, skipping `defer` and graceful drain. `pump` avoids unchecked indexing, unchecked overflow, and non-boundary UTF-8 slicing on request data.
5. **HashDoS Mitigation:**
   - `std.Map`/`std.Set` are unseeded. `pump` avoids unbounded unseeded maps on untrusted HTTP keys, relying on constant-time linear scans for bounded static token tables and bounded `max_keys` caps on rate limiters.

## Optional Package Security Notes

### `pump.jwt` (`auth_jwt/`)
- Built on Blood's **unaudited** pre-alpha `std.crypto` and `pkg/jwt`. Do not terminate untrusted production JWT verification with `pump.jwt` without external auditing.
- Enforces `std.sys.Clock.wall()` Unix epoch seconds (never monotonic `Clock.now()`), explicit non-empty `allowed_algorithms`, `alg: "none"` rejection, `require_exp: true`, `require_sub: true`, exact `kid` matching without fallback to keyless entries, and `MAX_JWT_LEEWAY_SECS = 300`.
- Rejects ASCII control characters and leading/trailing whitespace in `sub`, `tenant_id`, `roles`, and `scopes`, and bounds token/claim sizes. When placed behind `pump.AuthGuard`, `pump.MAX_CREDENTIAL_LEN` (`4096` bytes) applies before `MAX_JWT_TOKEN_BYTES` (`16_384` bytes).
- Gateway `Credentials.ApiKey` tokens are accepted only when `accept_api_key_header` is explicitly configured and matches the header name case-insensitively.

### `pump.redis` (`store_redis/`)
- `pkg/redis` performs **synchronous blocking I/O**. Calling `RedisIdempotencyStore` directly inside a single-worker HTTP reactor blocks the entire event loop for the duration of Redis round-trips (bounded by `1..=5000ms` timeouts). Use low-latency local/LAN Redis or multi-worker sharding.
- Optional `rediss://` TLS connections rely on Blood's **unaudited** pre-alpha `pkg/tls` and `std.crypto`.
- All `acquire`/`complete`/`abort` transitions execute atomic Lua `EVAL` scripts fenced by a per-instance CSPRNG `owner_id` (32 hex chars) combined with monotonic request `token` (`owner_id:token`) to prevent cross-instance ABA collisions.
- `Mutex` holds only `Option<redis.Client>` swap operations; `connect`, `eval`, and `close` run outside the lock.
- Fails closed with `Unavailable503` on connection/timeout/protocol/corrupted-payload errors and whenever `policy.ttl_ns == 0`. Enforces `MAX_CACHED_BODY_BYTES_CAP = 1 MiB`, pre-allocation hex length caps in `decode_cached_response_hex`, strict RFC 9110 CTL checks (allowing only `HTAB` in replay header values), and duplicate header rejection across the 6 allowlisted replay headers.
- When `policy.inflight_lease_ns == 0`, `RedisIdempotencyStore` substitutes `policy.ttl_ns` as the key expiration bound to prevent permanent key leaks after process crashes.

## Reporting a Vulnerability

Please report security issues privately through GitHub Security Advisories (`mmmphyun/pump` -> Security -> Report a vulnerability). Do not open public issues for exploitable vulnerabilities.
