"""Auth scaffold. OFF by default (REQUIRE_AUTH=false) for the skeleton.

HONEST STATUS: this enforces an API key when enabled, but multi-tenant ISOLATION is
NOT yet implemented — `tenant_id` is carried in contracts but not used to filter
Qdrant/Postgres/Neo4j. Do not present tenant isolation as done until that filtering exists.
"""
from __future__ import annotations

from fastapi import Header, HTTPException

from app.settings import get_settings


def require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    s = get_settings()
    if not s.require_auth:
        return  # disabled in skeleton
    if not x_api_key or x_api_key != s.api_key:
        raise HTTPException(status_code=401, detail="invalid or missing X-API-Key")
