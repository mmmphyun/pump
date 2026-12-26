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

## Local Markdown Preview

Use [`grip-live-diff`](https://github.com/babs/grip-live-diff) to preview `README.md`, Mermaid diagrams, word-level diffs (`?diff=head`), and inline review annotations locally before pushing:

```sh
grip-live-diff README.md
# Headless / agent preview without opening a system browser tab
grip-live-diff -b=false --port 6419 README.md
```

Operational notes:
- `grip-live-diff` binds all network interfaces (`:port`) even when `-H localhost` is passed. Block inbound port `6419` in your host firewall on shared or untrusted networks.
- Its `normal` content width (`896px`) is wider than GitHub's repository root (`~823-838px`). Keep tables within `<= 820px` and confirm final layout and Mermaid rendering on GitHub after pushing.
- Annotation sidecar files (`*.annotations.json5`, `*.annotations.d/`, `*.annotations.ready`) are excluded in `.gitignore`.

## Pull Requests

Use the provided pull request template and reference the exact `blood check` / `blood lint` / `blood test` results you executed.
