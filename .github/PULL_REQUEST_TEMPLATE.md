## Summary

- What changed and why.

## Trust Boundary Checklist

- [ ] No duplication of `std`, `pkg/http`, `pkg/ratelimit`, `pkg/log`, or `pkg/metrics`.
- [ ] Preserves `401 -> 404 -> 403` auth precedence and avoids unauthenticated rate-limit burns.
- [ ] No runtime traps on untrusted input (`[i]`, unchecked overflow, bad UTF-8 slicing).
- [ ] No `dbg(...)` calls and no sensitive header/body logging.
- [ ] Capability ceilings (`caps`) remain minimal.

## Verification

- [ ] `blood check`
- [ ] `blood lint`
- [ ] `blood test`
- [ ] `blood test --release` (if hot-path or concurrency changed)
