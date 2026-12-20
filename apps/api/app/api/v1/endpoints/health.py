"""Health check."""

from typing import Annotated

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app import __version__
from app.config import Environment, Settings, get_app_settings

router = APIRouter(tags=["health"])


class HealthResponse(BaseModel):
    """Liveness report: exactly three keys."""

    status: str
    environment: Environment
    version: str


@router.get("/healthz", response_model=HealthResponse)
async def health(
    settings: Annotated[Settings, Depends(get_app_settings)],
) -> HealthResponse:
    """Report that the process is serving and which environment it serves."""
    return HealthResponse(
        status="ok", environment=settings.environment, version=__version__
    )
