# ADR 0001: Hybrid Layer Architecture on `pkg/http`

- **Status:** Accepted
- **Date:** 2026-12-25
- **Blood Toolchain:** `v0.0.22`

## Context

`anomalyco/blood` ships `pkg/http` with HTTP/1.1, HTTP/2, reactor pooling, routing, `@derive(http.Api)`, CORS/Bearer helpers, RFC 9457 `ProblemDetails`, and an in-memory `TestServer`. It also ships `pkg/ratelimit`, `pkg/log`, `pkg/metrics`, and `pkg/verify`.

Re-implementing transport protocols, routers, or a runtime IoC container (reflection-based DI as in FastAPI or NestJS) would discard Blood's compile-time monomorphization, zero-GC ownership model, and zero-allocation hot path.

## Decision

1. **Delegate transport and wire primitives** entirely to `pkg/http`, `pkg/ratelimit`, `std.json`, `pkg/log`, and `pkg/metrics`.
2. **Core package (`pump`)** provides composable `http.App` middleware layers (`RequestId`, `SecurityHeaders`, `Cors`, `BodyLimit`, `ProblemErrors`, `AuthGuard`, `RateLimit`), a zero-reflection `Validator`, an `OpenAPI 3.1.0` generator over `Vec<http.ApiContract>`, a zero-socket `TestClient`, and an optional static multi-module spine (`DrainState`, `HealthProbe`, `HealthRoutes`, disjoint `ModuleRouter`).
3. **Optional extension package (`pump.ops`)** isolates `std.Log` access logging, `pkg/metrics` instrumentation, and `http.serve_on_signals` lifecycle execution so core `pump` keeps minimal capabilities.
4. **Compile-time composition** replaces runtime DI: users wire only the layers they need via flat `provide { ... }` blocks, choosing FastAPI-like minimalism or NestJS-like multi-module boundaries without runtime cost.

## Consequences

- Zero reflection, zero hidden allocations on clean middleware fast paths, and full compile-time checking of missing services (`missing_provider`).
- Pre-alpha Blood `v0.0.22` is pinned via `toolchain: "0.0.22"` and `package.lock`.
