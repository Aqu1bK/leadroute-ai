# ADR-007: Better Auth as the identity provider, verified through its JWT plugin

- **Status**: Accepted · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-004](ADR-004-rls-tenant-isolation.md) · [architecture.md §9](../architecture.md#9-architecture-decisions) (resolves OQ-1)

## Context

The build plan named two identity systems: Better Auth in the web app, and "Supabase JWT
validation" in the API. Both cannot be right. Better Auth issues its own sessions and publishes a
guide for migrating *away* from Supabase Auth
([migration guide](https://better-auth.com/docs/guides/supabase-migration-guide)). Until the API
knows which system issues the token it verifies, authentication cannot be built. Open question OQ-1
asked for the decision; the project owner made it on 2026-12-20.

## Decision

**Better Auth is the identity provider.**

- The web app signs users in through Better Auth. Tenants map to Better Auth organizations; the
  organization plugin "allows you to manage your organization's members and teams" and to "assign
  roles and permissions" ([organization plugin](https://better-auth.com/docs/plugins/organization)).
- The API verifies JWTs issued by Better Auth's JWT plugin. That plugin "provides endpoints to
  retrieve a JWT token and a JWKS endpoint to verify the token"
  ([JWT plugin](https://better-auth.com/docs/plugins/jwt)).
- Supabase remains the PostgreSQL host. **Supabase Auth is not used.**

## Consequences

**Positive**

- **One identity system.** Web app and API agree on who the user is; there is one set of user
  tables.
- **Verification needs no per-request call.** In the plugin's words, "the token can be verified in
  your own service, without the need for an additional verify call or database check". The public
  key comes from the JWKS endpoint and, since it "is not subject to frequent changes", can be
  cached; on a token with an unknown `kid`, "it is recommended to fetch the JWKS again".
- **ADR-004 is unaffected.** Its policies read a connection setting, not Supabase token claims —
  which will not exist.

**Negative**

- **Key handling becomes our responsibility.** JWKS caching, key rotation by `kid`, and issuer and
  audience checks must be configured correctly. A mistake either locks every user out or accepts
  tokens that should be rejected.
- **Supabase Auth features are given up:** `auth.uid()` policies, Supabase's own sign-in UI, and
  client-side data access with Supabase-issued tokens.
- **A second set of auth tables.** Better Auth creates "the necessary tables in the `public`
  schema" (migration guide, above). These tables are not tenant-scoped the way leads are; how they
  are protected and migrated beside Alembic-managed schema is a Phase 4 design task.
- **Two token kinds to keep apart.** The plugin's JWTs "are separate from Better Auth's primary
  `session_token` cookie". The web app must obtain and send the JWT; the API must never accept the
  cookie as a credential.

## Alternatives considered

| Alternative | Why not |
|---|---|
| **Supabase Auth as the provider** (drop Better Auth) | Coherent on its own terms: "JWTs provide the foundation for Row Level Security" and Supabase publishes a JWKS endpoint ([Supabase JWT docs](https://supabase.com/docs/guides/auth/jwts)). It contradicts the plan's web stack and the owner's decision. |
| **Both systems** — Better Auth for the web app, Supabase Auth for the API | Two user stores and two token formats for one product. |
| **Supabase Third-Party Auth** | Supabase "can also accept JWTs from other authentication servers". It matters only when calling Supabase's data APIs with a user token; this API connects to PostgreSQL directly, so it adds nothing today. |

## Open details to settle in Phase 4

These were **not verified** for this record and must be read from the plugin's reference before
implementation:

- Whether the organization (tenant) id is in the JWT by default or needs custom claims.
- Token lifetime and refresh behaviour, and the exact issuer and audience values to enforce.
- The Python library and caching strategy for JWKS verification.
- The JWT plugin's own page says that readers who want JWTs *for authentication* should look at
  the Bearer plugin. The provider decision stands either way; which plugin issues the API's
  credential is to be confirmed against both pages in Phase 4.

## Sources (accessed 2026-12-20)

- Better Auth JWT plugin: https://better-auth.com/docs/plugins/jwt
- Better Auth organization plugin: https://better-auth.com/docs/plugins/organization
- Better Auth bearer plugin: https://better-auth.com/docs/plugins/bearer
- Better Auth: Migrating from Supabase Auth to Better Auth: https://better-auth.com/docs/guides/supabase-migration-guide
- Supabase: JSON Web Token (JWT): https://supabase.com/docs/guides/auth/jwts

## Revisit when

- Phase 4 finds that the tenant id cannot travel in the token in a way the API can trust.
- Key rotation or verification cost becomes an operational burden.
- The web app needs an identity feature Better Auth's plugins do not provide.
