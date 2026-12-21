"""Lead reading for authenticated tenants (FR-2)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Query

from app.auth.dependencies import CurrentUser
from app.db.dependencies import DbSession
from app.schemas.lead import LeadListResponse, LeadResponse
from app.services.leads import get_lead, list_leads

router = APIRouter(tags=["leads"])

MAX_LIMIT = 200


@router.get("/leads", response_model=LeadListResponse)
def list_leads_route(
    user: CurrentUser,
    db: DbSession,
    status: Annotated[str | None, Query(max_length=32)] = None,
    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> LeadListResponse:
    """A page of the caller's tenant's leads, newest first (FR-2, PM-6)."""
    leads, total = list_leads(
        db, user.tenant_id, status=status, limit=limit, offset=offset
    )
    return LeadListResponse(
        items=[
            LeadResponse.model_validate(lead, from_attributes=True) for lead in leads
        ],
        total=total,
        limit=limit,
        offset=offset,
    )


@router.get("/leads/{lead_id}", response_model=LeadResponse)
def get_lead_route(
    lead_id: UUID,
    user: CurrentUser,
    db: DbSession,
) -> LeadResponse:
    """One lead with its raw payload; another tenant's id is a 404 (FR-2)."""
    lead = get_lead(db, user.tenant_id, lead_id)
    return LeadResponse.model_validate(lead, from_attributes=True)
