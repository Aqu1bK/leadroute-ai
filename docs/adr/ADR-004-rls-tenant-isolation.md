# ADR-004: Row-level security as backstop, repository filter as primary guard

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [architecture.md §8.1](../architecture.md#81-multi-tenancy) (and OQ-1 in §9)

## Context

Every tenant's leads sit in the same tables. One missing `WHERE tenant_id = …` in application code
would show one customer another customer's leads. The build plan calls for row-level security
(RLS) at the database plus a tenant filter in the repository layer.

How PostgreSQL row security actually behaves decides what this design can be. From its
documentation ([ddl-rowsecurity](https://www.postgresql.org/docs/current/ddl-rowsecurity.html)):

- When row security is enabled on a table, all normal access to it must be allowed by a policy,
  and with no policy the default is to deny everything.
- Superusers and roles with `BYPASSRLS` **always bypass** row security. Table owners normally
  bypass it too, unless the table is altered with `FORCE ROW LEVEL SECURITY`.
- Several permissive policies are combined with `OR`; restrictive policies are combined with `AND`.

Supabase adds two facts of its own
([row-level security](https://supabase.com/docs/guides/database/postgres/row-level-security)):
a table in an exposed schema without RLS "is readable and writable by any role with a grant on
it", and the `service_role` "bypasses RLS, so keep it server-side". Views bypass RLS by default.

The consequence is blunt: RLS protects nothing if the application connects as a role that bypasses it.

## Decision

Tenant isolation uses two independent guards, and each one is tested with the other switched off.

1. **Primary guard — repository layer.** Repositories accept a tenant context and add `tenant_id`
   to every statement. Services have no other way to reach the session.
2. **Backstop — PostgreSQL RLS.** Every tenant-scoped table enables RLS with `FORCE` and a policy
   that compares `tenant_id` with a per-transaction setting. The application connects as a role
   that is subject to RLS (neither table owner nor `BYPASSRLS`). Each transaction sets the tenant
   with `SET LOCAL`, so the value cannot survive on a pooled connection.
3. **Proof — isolation tests.** One test path runs with the repository filter removed and asserts
   zero cross-tenant rows through RLS alone. Another runs with an RLS-bypassing role and asserts
   the same through the repository layer alone.

The exact policy expression and the connection role are implemented in Phase 3.

## Consequences

**Positive**

- A missing filter in application code is stopped by the database.
- A wrong or missing policy is stopped by the repository layer.
- The policy reads a connection setting, not one auth vendor's token claims, so it does not depend
  on which identity provider is chosen (OQ-1).

**Negative**

- **A dedicated database role is required.** Connection and pooling behaviour on Supabase must be
  verified in Phase 3; it was not verified for this record.
- **Fail-closed is confusing at first.** If a transaction forgets to set the tenant, the query
  returns no rows rather than raising. Logging must make this obvious.
- **Migrations need care.** With `FORCE ROW LEVEL SECURITY` the owner is subject to policies too,
  so schema migrations run as a role allowed to administer them.
- **RLS does not cover views by default.** Any view over tenant tables needs its own treatment.

## Alternatives considered

| Alternative | Why not |
|---|---|
| Application-layer filtering only | One mistake away from a leak, with nothing behind it. |
| One schema per tenant | Migrations multiply by tenant count; not workable for one maintainer. |
| One database per tenant | Operational cost far beyond a free tier. |
| Policies based on Supabase Auth claims (`auth.uid()`) | Ties every policy to Supabase Auth, which conflicts with the identity decision still open in OQ-1. |

## Sources (accessed 2026-12-20)

- PostgreSQL row security: https://www.postgresql.org/docs/current/ddl-rowsecurity.html
- Supabase row-level security: https://supabase.com/docs/guides/database/postgres/row-level-security

## Revisit when

- The identity provider is decided (confirm the connection-setting approach still fits).
- Measured query latency shows the policy check matters at scale.
