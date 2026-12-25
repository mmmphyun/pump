# Security Policy

## Pre-Alpha Upstream Warning

> **WARNING:** Blood (`v0.0.22`) is early pre-alpha software with no backward compatibility guarantees before 1.0. Blood's own cryptography and TLS (`std.crypto`, `std.hash` BLAKE3, `pkg/tls`, `pkg/jwt`) are **unaudited**. **Do not expose `pump` with Blood TLS or built-in cryptographic primitives directly to untrusted production traffic.**

`pump` separates authentication behind the pluggable `pump.Authenticator` service so callers can supply an externally audited verifier or terminate TLS and JWT verification at an edge proxy.

## Trust Boundary Invariants

1. **Auth & Throttle Precedence (`401 -> 404 -> 403`):**
   - Non-public routes authenticate credentials before checking route existence (`404`/`405`), before checking roles/scopes (`403`), and before deducting per-principal rate-limit tokens (`429`).
   - Public routes are fail-closed by default: zero routes are public unless explicitly allowlisted.
2. **Server-Enforced Identity:**
   - `Principal` is populated solely from `Authenticator.authenticate`. Client headers such as `X-User-Id`, `X-Tenant-Id`, `X-Roles`, or `X-Scopes` are never read or trusted.
   - `RequestCtx` is non-`shareable` and cleared on request entry and exit via `defer` to prevent cross-request state leakage.
3. **Header & Body Safety:**
   - Incoming `X-Request-Id` values are accepted by default (`accept_client_header: true`, opt-out via `false`) and strictly restricted to `[A-Za-z0-9._-]` within `1..=max_len` bytes; invalid or oversized values are discarded and replaced with a server-generated correlation ID.
   - Response headers go through `pkg/http` validation to prevent CRLF injection.
   - `pump.ops` access logging redacts `Authorization`, `Cookie`, `Set-Cookie`, `X-Api-Key`, and `Proxy-Authorization` unconditionally and never logs bodies.
4. **Trap Avoidance on Untrusted Input:**
   - Runtime traps in Blood HTTP handlers terminate the server process with exit code `101`, skipping `defer` and graceful drain. `pump` avoids unchecked indexing, unchecked overflow, and non-boundary UTF-8 slicing on request data.
5. **HashDoS Mitigation:**
   - `std.Map`/`std.Set` are unseeded. `pump` avoids unbounded unseeded maps on untrusted HTTP keys, relying on constant-time linear scans for bounded static token tables and bounded `max_keys` caps on rate limiters.

## Reporting a Vulnerability

Please report security issues privately through GitHub Security Advisories (`mmmphyun/pump` -> Security -> Report a vulnerability). Do not open public issues for exploitable vulnerabilities.
