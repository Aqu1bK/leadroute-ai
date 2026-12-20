"""Per-transaction tenant binding for row-level security (docs/adr/ADR-004).

The policies read the custom setting ``app.current_tenant`` — the name fixed by
ADR-004's amendment — and compare it with the row's ``tenant_id``. ``set_config`` with
``is_local = true`` scopes the value to the current transaction: it is the ``SET LOCAL``
equivalent, so a pooled connection cannot carry one request's tenant into the next.

Call this as the first statement inside each transaction. A transaction that forgets to
call it sees no tenant rows at all: the policies wrap the setting in
``NULLIF(current_setting('app.current_tenant', true), '')`` — because a custom setting,
once set in a session, can read back as an empty string after its transaction ends — so
both an absent and an empty setting become NULL, every comparison is NULL, and the
policy rejects every row. Fail-closed by design (ADR-004's noted consequence).
"""

from uuid import UUID

from sqlalchemy import text
from sqlalchemy.orm import Session


def set_current_tenant(session: Session, tenant_id: UUID) -> None:
    """Bind ``tenant_id`` for the current transaction only."""
    session.execute(
        text("SELECT set_config('app.current_tenant', :tenant_id, true)"),
        {"tenant_id": str(tenant_id)},
    )
