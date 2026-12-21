"""Version 1 of the API."""

from fastapi import APIRouter

from app.api.v1.endpoints import health, leads, me, webhooks

api_router = APIRouter()
api_router.include_router(health.router)
api_router.include_router(me.router)
api_router.include_router(webhooks.router)
api_router.include_router(leads.router)
