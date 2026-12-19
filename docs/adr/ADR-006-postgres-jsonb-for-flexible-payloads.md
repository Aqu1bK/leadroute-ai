# ADR-006: PostgreSQL `jsonb` for raw lead payloads

- **Status**: Accepted (build plan v1.0) · 2026-12-20
- **Deciders**: Mohd Aquib Khan (project owner)
- **Related**: [ADR-004](ADR-004-rls-tenant-isolation.md) · [architecture.md §4](../architecture.md#4-solution-strategy)

## Context

Leads arrive from forms the tenant controls. Their fields differ per tenant and change without
notice. The system must keep each submission as it was sent, while routing rules, filters and
scoring depend on a small set of reliable fields.

PostgreSQL documents two JSON types
([datatype-json](https://www.postgresql.org/docs/current/datatype-json.html)). The `json` type
"stores an exact copy of the input text". The `jsonb` type is "stored in a decomposed binary format
that makes it slightly slower to input due to added conversion overhead, but significantly faster
to process". In exchange, `jsonb` "does not preserve white space, does not preserve the order of
keys within a JSON object", and keeps only the last of duplicate keys. The same page advises that
"most applications should prefer to store JSON data as `jsonb`".

## Decision

- `leads.payload` is a `jsonb` column holding the validated submission.
- A small set of typed columns — email, company name, company size, and whatever else rules and
  scoring read — is filled at intake by an explicit mapping.
- Shape is enforced at the boundary with Pydantic. The column itself enforces nothing.
- Indexes on payload keys are added when a measured query needs one.

## Consequences

**Positive**

- A tenant can add a form field without a migration.
- The submission is kept for audit and for re-processing.
- Fields that rules depend on stay typed, constrained and indexable.

**Negative**

- **Not a byte-for-byte archive.** `jsonb` drops formatting, key order and duplicate keys. If a
  verbatim record is ever required, it must be stored separately.
- **No shape enforcement in the database.** A bug can write a payload of any structure; only the
  boundary validation stands in the way.
- **Unindexed queries are slow on large tables.** Filtering inside `payload` needs an index, and
  indexes are decided by measurement.
- **Personal data accumulates.** Raw payloads can hold more personal data than the typed columns;
  retention is an open item (risk R-6 in the architecture document).

## Alternatives considered

| Alternative | Why not |
|---|---|
| Fully relational columns for every field | A migration per new form field, and a schema that grows with every tenant's form. |
| Entity–attribute–value tables | Queries become joins and self-joins; constraints are hard to express. |
| A document database alongside PostgreSQL | A second datastore to run, back up and secure for one maintainer. |

## Sources (accessed 2026-12-20)

- PostgreSQL JSON types: https://www.postgresql.org/docs/current/datatype-json.html

## Revisit when

- A legal or audit requirement demands verbatim storage.
- A payload key is queried often enough to deserve a typed column or an index.
