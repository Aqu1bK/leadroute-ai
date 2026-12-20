# ADR-008: Supabase credentials — the newer key model only, no legacy keys

- **Status**: Accepted · 2026-12-21
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-007](ADR-007-better-auth-identity-provider.md) (Supabase remains the PostgreSQL host) · [ADR-004](ADR-004-rls-tenant-isolation.md) (RLS)

## Context

Supabase is in this project twice: as the PostgreSQL host (since the build plan, confirmed by
ADR-007) and potentially later for storage and other platform features. Supabase is migrating its
credential model. Its documentation ([API keys](https://supabase.com/docs/guides/api/api-keys),
accessed 2026-12-21) now describes publishable and secret keys and calls the JWT-based `anon` and
`service_role` keys their legacy predecessors, which Supabase "is deprecating … in early 2027".
Landing the legacy names now would mean renaming every environment variable and rotating every
issued key before that deprecation lands.

The owner set a project-wide rule on 2026-12-21: every Supabase integration uses the newer
credential types from day one, retroactively — nothing lands under a legacy name to be renamed
later.

## Decision

**Supabase integrations in this repository use the newer credential model exclusively.**

- A public, client-safe integration uses a **publishable key** (`sb_publishable_…`), the successor
  of the `anon` key, which Supabase documents as "Safe to expose online: web page, mobile or
  desktop app, GitHub actions, CLIs, source code".
- A privileged, server-only integration uses a **secret key** (`sb_secret_…`), the successor of
  `service_role`. Secret keys "bypass every Row Level Security policy" and are documented as never
  belonging in "a browser, even on localhost", web pages, source control, or URLs — the same
  server-side-only rule this project already applies.
- JWT verification uses Supabase's **JWT signing keys** (asymmetric; ES256 recommended, RS256
  discouraged in favour of P-256; HS256 "not recommended for production applications") when — and
  only when — a Supabase component issues JWTs. Public keys are published at the project's
  `.well-known/jwks.json`. Note the identity provider itself is Better Auth (ADR-007); Supabase
  signing keys matter only if a Supabase component ever issues a token this API must verify.
- Environment variables use the newer names (`SUPABASE_PUBLISHABLE_KEY`,
  `SUPABASE_SECRET_KEY`). **No legacy name (`SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`,
  "JWT secret") appears in tracked files, comments, or docstrings.**
- **Compatibility stop rule.** If an SDK method we need still expects a legacy key or token, the
  mismatch is treated as a real bug: work stops and the owner decides — no silent mixing of a
  newer key into a legacy interface.

**Scope note.** Phase 3 connects to Supabase PostgreSQL through a Postgres connection string
(role, password, host, database) and uses none of these API keys. The decision binds that
connection the same way: credentials travel in `.env` (git-ignored), never in tracked files.

## Consequences

**Positive**

- No renaming or key rotation forced by Supabase's early-2027 legacy deprecation.
- One vocabulary across `.env.example`, code, and documentation.
- The RLS threat model stays coherent: a secret key that bypasses RLS is a documented,
  server-side-only exception, never a frontend asset.

**Negative**

- **Newer keys are not JWTs.** Code that inspects a key's shape (the docs point at the `eyJ`
  prefix as the legacy tell) cannot treat Supabase keys as tokens.
- **Library support must be checked per integration.** Any client library still keying on legacy
  names triggers the stop rule above.
- Two credential systems can coexist on one Supabase project; disabling the legacy ones is a
  deliberate dashboard step left to the owner.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Keep `anon` / `service_role` names until Supabase removes them | Every rename then lands at once under deprecation pressure; the owner ruled it out on 2026-12-21. |
| Project-specific aliases over legacy keys | Hides the model behind a translation layer and still ships legacy-shaped secrets. |

## Sources (accessed 2026-12-21)

- Supabase API keys: https://supabase.com/docs/guides/api/api-keys
- Supabase JWT signing keys: https://supabase.com/docs/guides/auth/signing-keys

## Revisit when

- A needed SDK method rejects the newer keys (the stop rule fires — owner decides).
- Supabase changes the key format or adds a third credential class.
- A Supabase component begins issuing tokens this API must verify (then ADR-007's Phase 4 list
  and this record's signing-key clause apply together).
