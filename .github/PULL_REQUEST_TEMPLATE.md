## Summary

<!-- What does this change do, and why? One or two sentences. -->

## Related issue or decision

<!-- Link the issue, or the ADR in docs/adr/ this change follows. -->

## Type of change

- [ ] Documentation
- [ ] Tooling / configuration
- [ ] Feature
- [ ] Bug fix
- [ ] Refactor (no behaviour change)
- [ ] Architecture decision (ADR added or updated)

## Checklist

- [ ] The change stays within one concern.
- [ ] I ran `make check` (every API gate, in CI's order) before pushing. Types were checked with `make typecheck`, not a bare `mypy` — it always uses a fresh cache.
- [ ] New or changed behaviour has a test, or the PR says why not.
- [ ] No secrets, keys or real customer data are included.
- [ ] Documentation and `.env.example` are updated where the change affects them.
- [ ] The commit messages follow Conventional Commits.

## How to verify

<!-- Exact commands a reviewer can run, and the output to expect. -->
