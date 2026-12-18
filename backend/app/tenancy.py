"""Tenant identity helpers."""

from __future__ import annotations

import uuid

TENANT_NAMESPACE = uuid.UUID("5b2f0d8e-4a1c-4f4e-9d59-7c3f6a0b9e11")


def tenant_id_for(slug: str) -> uuid.UUID:
    """Deterministic tenant id for a slug (seeded tenants keep their id across re-seeds).
    The id of a tenant must be known before a session can be scoped to it, because the
    tenants table is itself protected by row-level security."""
    return uuid.uuid5(TENANT_NAMESPACE, slug)
