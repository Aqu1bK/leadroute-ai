"""Repositories: the only layer that touches the ORM (ADR-004's primary guard).

Every query takes an explicit ``tenant_id`` — a missing filter is a bug here, not at
the call site. Row-level security is the backstop behind this layer (docs/adr/ADR-004).
"""
