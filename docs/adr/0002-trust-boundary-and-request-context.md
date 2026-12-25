# ADR 0002: Trust Boundary Ordering and Request Context Isolation

- **Status:** Accepted
- **Date:** 2026-12-25
- **Blood Toolchain:** `v0.0.22`

## Context

In Blood HTTP servers, an unhandled runtime trap terminates the entire process with status `101`, bypassing `defer` and graceful drain. Furthermore, Blood `service` layers are resolved statically via `provide`, so request-scoped data shared between middleware and handlers must prevent cross-request leakage and cross-thread sharing.

## Decision

1. **Canonical pipeline order** (outermost ingress to innermost handler):
   `AccessLog (pump.ops)` -> `Metrics (pump.ops)` -> `RequestId` -> `SecurityHeaders` -> `Cors` -> `ProblemErrors` -> `BodyLimit` -> `AuthGuard` -> `RateLimit` -> `Module / App Handler`.
2. **Strict `401 -> 404 -> 403` precedence** in `AuthGuard`:
   - Public routes are fail-closed by default.
   - Non-public routes authenticate credentials before route existence (`404`/`405`), before authorization (`403`), and before per-principal rate-limit deduction (`429`).
   - Authenticated unmatched routes return `404`/`405` before role/scope checks (`403`).
3. **Server-enforced `Principal`:** populated solely from `Authenticator.authenticate`, ignoring client identity headers.
4. **Non-`shareable` `RequestCtx`:** guarantees single-threaded reactor confinement at compile time. Both `RequestId` and `AuthGuard` reset/clear state on entry and via `defer` on exit.
5. **Monotonic `DrainState`:** lock-free `Atomic<u8>` state machine (`Starting -> Ready -> Draining -> Stopped`, or `Starting -> Draining -> Stopped`) rejecting reverse transitions.
6. **Bounded inputs and unseeded-map discipline:** `Validator` caps issues at `64`, `RequestId` restricts bytes to `[A-Za-z0-9._-]` within `1..=max_len`, and `RateLimit` caps key length and `max_keys`.

## Consequences

- Unauthenticated traffic cannot exhaust authenticated users' rate-limit buckets or enumerate protected routes' authorization rules.
- Formal `pkg/verify` model checks prove `401 -> 404 -> 403` precedence and `DrainState` monotonicity exhaustively.
- Pre-alpha Blood crypto/TLS stays isolated behind the pluggable `Authenticator` trait.
