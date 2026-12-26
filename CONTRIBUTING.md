# Contributing to pump

`pump` targets **Blood `v0.0.23`** (pinned in `workspace.blood`). Do not assume API compatibility across pre-1.0 Blood releases.

## Development Workflow

1. Use LF line endings (`core.autocrlf=false`, `core.eol=lf`, `core.symlinks=false`).
2. Keep dependencies minimal and never duplicate functionality that already exists in `std`, `pkg/http`, `pkg/ratelimit`, `pkg/log`, `pkg/metrics`, `pkg/jwt`, or `pkg/redis`.
3. Write idiomatic Blood:
   - Use `//` and `///` comments only (`/* */` is rejected).
   - Put `needs` and `fails` after the return type (`fn f(x: T) -> U needs { S } fails { E }`).
   - Do not leave `dbg(...)` calls in library packages.
   - Avoid trapping operations (`v[i]`, unchecked arithmetic, non-boundary UTF-8 slicing) on untrusted request input.
4. Keep commits atomic (`<type>(<scope>): <summary>`). Every commit must pass:

```sh
blood check
blood lint
blood test
```

## Security & Trust Boundaries

Changes touching authentication, authorization, rate limiting, header parsing, or request context propagation must include negative tests (unauthenticated requests, header spoofing, oversized/CRLF inputs, state isolation) alongside happy-path tests. See [SECURITY.md](SECURITY.md).

## Pull Requests

Use the provided pull request template and reference the exact `blood check` / `blood lint` / `blood test` results you executed.
