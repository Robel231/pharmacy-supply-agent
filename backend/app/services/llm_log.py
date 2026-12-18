"""The database side of the model wrapper: the response cache (`llm_cache`) and one
`llm_calls` row per call, both in the tenant's row-level-security scope."""

from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from app.adapters.llm.client import CallLog
from app.models import LLMCache, LLMCall


class DbRecorder:
    def __init__(self, session: Session, tenant_id: uuid.UUID) -> None:
        self.session = session
        self.tenant_id = tenant_id

    def get_cached(self, prompt_hash: str) -> dict[str, Any] | None:
        found: dict[str, Any] | None = self.session.scalar(
            select(LLMCache.response).where(LLMCache.prompt_hash == prompt_hash)
        )
        return found

    def put_cached(
        self, prompt_hash: str, model: str, purpose: str, response: dict[str, Any]
    ) -> None:
        self.session.execute(
            pg_insert(LLMCache)
            .values(
                tenant_id=self.tenant_id,
                prompt_hash=prompt_hash,
                model=model,
                purpose=purpose,
                response=response,
            )
            .on_conflict_do_nothing(index_elements=["tenant_id", "prompt_hash"])
        )

    def log(self, call: CallLog) -> None:
        self.session.add(
            LLMCall(
                tenant_id=self.tenant_id,
                model=call.model,
                purpose=call.purpose,
                prompt_hash=call.prompt_hash,
                tokens_in=call.tokens_in,
                tokens_out=call.tokens_out,
                latency_ms=call.latency_ms,
                cost_usd_micros=call.cost_usd_micros,
                cached=call.cached,
                error=call.error,
                ref=call.ref,
            )
        )
