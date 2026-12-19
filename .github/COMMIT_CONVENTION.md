# Commit convention

This project follows [Conventional Commits 1.0.0](https://www.conventionalcommits.org/en/v1.0.0/).

## Format

```
<type>[optional scope]: <description>

[optional body]

[optional footer(s)]
```

Examples of the format:

```
docs: record architecture decision records 001-006
feat(api): accept signed inbound lead webhooks
fix(routing): retry outbound webhooks with exponential backoff
refactor(services)!: require an explicit tenant context
```

## Types used here

| Type | Use for |
|---|---|
| `feat` | A new capability |
| `fix` | A bug fix |
| `docs` | Documentation only |
| `refactor` | A change that neither fixes a bug nor adds a capability |
| `perf` | A performance improvement |
| `test` | Adding or correcting tests |
| `build` | Build system or dependency changes |
| `ci` | CI configuration |
| `revert` | Reverting an earlier commit |
| `chore` | Maintenance with no production-code change |

The specification does not mandate types beyond `feat` and `fix`; the table is this project's
convention for the rest.

## Rules

- Write the description in the imperative ("add", not "added" or "adds").
- A breaking change gets a `!` after the type or scope, and/or a `BREAKING CHANGE:` footer.
- Keep the subject line short; put the reasoning in the body.
