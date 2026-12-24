"""Per-transaction tenant binding for row-level security (docs/adr/ADR-004).

The policies read the custom setting ``app.current_tenant`` — the name fixed by
ADR-004's amendment — and compare it with the row's ``tenant_id``. ``set_config`` with
``is_local = true`` scopes the value to the current transaction: it is the ``SET LOCAL``
equivalent, so a pooled connection cannot carry one request's tenant into the next.

A transaction that never binds sees no tenant rows at all: the policies wrap the
setting in ``NULLIF(current_setting('app.current_tenant', true), '')`` — because a
custom setting, once set in a session, can read back as an empty string after its
transaction ends — so both an absent and an empty setting become NULL, every
comparison is NULL, and the policy rejects every row. Fail-closed by design
(ADR-004's noted consequence).

**The binding survives commits automatically (2026-12-24 follow-up).** A commit ends
the transaction and with it every ``is_local`` setting; relying on each commit site to
remember the re-bind is exactly how the enrichment service lost its GUC (the
``enriching`` commit silently unbound the tenant — invisible to owner-run tests,
which BYPASSRLS). So the ``set_current_*`` helpers record their values in
``session.info`` and a session-class ``after_begin`` hook re-applies them at the
start of every new transaction. No future commit site can forget: bind once, commit
as often as needed. Sessions that never bind stay fail-closed — the hook applies
nothing.
"""

from uuid import UUID

from sqlalchemy import Connection, event, text
from sqlalchemy.orm import Session, SessionTransaction

# session.info key holding the GUCs bound on this session: {setting: value}.
_GUC_INFO_KEY = "leadroute_gucs"

_GUC_NAMES = {
    "tenant": "app.current_tenant",
    "subject": "app.current_better_auth_id",
    "slug": "app.current_tenant_slug",
}


def _apply(connection: Connection, gucs: dict[str, str]) -> None:
    """Apply the session's bound GUCs on the connection's fresh transaction."""
    for kind, value in gucs.items():
        connection.execute(
            text(f"SELECT set_config('{_GUC_NAMES[kind]}', :value, true)"),
            {"value": value},
        )


def _reapply_on_begin(
    session: Session, transaction: SessionTransaction, connection: Connection
) -> None:
    """Session-class hook: every new transaction re-applies what this session
    bound. Runs for every Session in the process; a session without bindings
    gets nothing (fail-closed stays the default)."""
    gucs = session.info.get(_GUC_INFO_KEY)
    if gucs:
        _apply(connection, gucs)


event.listen(Session, "after_begin", _reapply_on_begin)


def _bind(session: Session, kind: str, value: str) -> None:
    """Record the GUC on the session (so commits survive) and apply it now —
    the current transaction may already be open, in which case ``after_begin``
    has already fired."""
    session.info.setdefault(_GUC_INFO_KEY, {})[kind] = value
    _apply(session.connection(), {kind: value})


def set_current_tenant(session: Session, tenant_id: UUID) -> None:
    """Bind ``tenant_id`` — for this transaction and, automatically, every later
    one on this session. Switch tenants by binding again (the sweeper does)."""
    _bind(session, "tenant", str(tenant_id))


def set_current_better_auth_id(session: Session, better_auth_id: str) -> None:
    """Bind the token subject.

    The ``users`` policy also admits the row whose ``better_auth_id`` equals this
    setting (migration 0002): identity resolution must find the caller's row
    *before* the caller's tenant is known.
    """
    _bind(session, "subject", better_auth_id)


def set_current_tenant_slug(session: Session, slug: str) -> None:
    """Bind the webhook path's tenant slug.

    The ``tenants`` policy also admits the row whose slug equals this setting
    (migration 0004): webhook authentication must find the tenant row before any
    tenant setting is bound. The signature check after the lookup is what actually
    authenticates the caller.
    """
    _bind(session, "slug", slug)
