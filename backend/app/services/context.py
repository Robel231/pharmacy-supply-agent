"""What every service call needs: the tenant-scoped session, the tenant's settings, the
model wrapper, the mail provider, the clock and who is acting.

`now` is passed in rather than read from the wall clock deep inside services, so the
order timeouts, RFQ deadlines and the end-to-end test can run on a simulated day."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime
from functools import lru_cache

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.adapters.llm import LLM, FakeLLM, ModelConfig
from app.adapters.llm.gemini import GeminiClient
from app.adapters.llm.types import LLMBackend
from app.adapters.mail import GmailProvider, LocalMailbox, MailProvider
from app.config import get_settings
from app.models import Tenant, TenantSettings
from app.services.llm_log import DbRecorder
from app.timeutil import now_utc


@dataclass
class Ctx:
    session: Session
    tenant_id: uuid.UUID
    tenant_name: str
    settings: TenantSettings
    llm: LLM
    mail: MailProvider
    now: datetime
    actor: str = "agent"  # agent | user:<id> | supplier | system
    user_id: int | None = None
    notes: list[str] = field(default_factory=list)

    @property
    def pharmacy_address(self) -> str:
        return self.settings.mail_from or f"procurement@{self.tenant_id.hex[:8]}.example"


def model_config() -> ModelConfig:
    s = get_settings()
    return ModelConfig(
        agent_model=s.gemini_model_agent,
        fast_model=s.gemini_model_fast,
        rpm_agent=s.llm_rpm_agent,
        rpm_fast=s.llm_rpm_fast,
        max_retries=s.llm_max_retries,
        price_agent=(s.llm_price_agent_in, s.llm_price_agent_out),
        price_fast=(s.llm_price_fast_in, s.llm_price_fast_out),
    )


@lru_cache
def default_backend() -> LLMBackend:
    """Gemini when a key is configured (or required), FakeLLM otherwise."""
    s = get_settings()
    if s.llm_provider == "fake" or (s.llm_provider == "auto" and not s.gemini_api_key):
        return FakeLLM()
    return GeminiClient(s.gemini_api_key, timeout_s=s.llm_timeout_s)


def default_mail(session: Session, tenant_id: uuid.UUID, address: str) -> MailProvider:
    s = get_settings()
    if s.mail_provider == "gmail":
        return GmailProvider(
            client_id=s.gmail_client_id,
            client_secret=s.gmail_client_secret,
            refresh_token=s.gmail_refresh_token,
            address=s.gmail_address,
        )
    return LocalMailbox(session, tenant_id, address)


def make_ctx(
    session: Session,
    *,
    now: datetime | None = None,
    backend: LLMBackend | None = None,
    mail: MailProvider | None = None,
    actor: str = "agent",
    user_id: int | None = None,
) -> Ctx:
    """Build a context for the tenant the session is scoped to (row-level security
    shows exactly one tenant)."""
    tenant = session.execute(select(Tenant)).scalar_one()
    settings = session.get(TenantSettings, tenant.id)
    if settings is None:
        raise LookupError(f"tenant {tenant.slug} has no settings")
    address = settings.mail_from or f"procurement@{tenant.slug}.example"
    llm = LLM(backend or default_backend(), model_config(), DbRecorder(session, tenant.id))
    return Ctx(
        session=session,
        tenant_id=tenant.id,
        tenant_name=tenant.name,
        settings=settings,
        llm=llm,
        mail=mail or default_mail(session, tenant.id, address),
        now=now or now_utc(),
        actor=actor,
        user_id=user_id,
    )
