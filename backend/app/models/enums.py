"""Enumerations shared by models, services and the API."""

from __future__ import annotations

import enum


class UserRole(enum.StrEnum):
    OWNER = "owner"
    BRANCH_STAFF = "branch_staff"


class WeatherSensitivity(enum.StrEnum):
    """Which weather signal moves a product's demand."""

    NONE = "none"
    DIARRHOEAL = "diarrhoeal"  # ORS, zinc, antidiarrhoeals: wet (and hot) spells
    RESPIRATORY = "respiratory"  # cough, cold and flu: cold, wet spells
    ALLERGY = "allergy"  # antihistamines: pollen season


class BatchStatus(enum.StrEnum):
    AVAILABLE = "available"
    QUARANTINED = "quarantined"
    RETURNED = "returned"
    WRITTEN_OFF = "written_off"
    DEPLETED = "depleted"


class SupplierPersona(enum.StrEnum):
    CHEAP_SLOW = "cheap_slow"
    RELIABLE_PRICEY = "reliable_pricey"
    SHORT_DATED = "short_dated"
    PARTIAL_CONFIRMER = "partial_confirmer"
    BALANCED = "balanced"
    INJECTION = "injection"


class POStatus(enum.StrEnum):
    DRAFT = "draft"
    APPROVED = "approved"
    SENT = "sent"
    CONFIRMED = "confirmed"
    PARTLY_CONFIRMED = "partly_confirmed"
    SHIPPED = "shipped"
    RECEIVED = "received"
    INVOICED = "invoiced"
    MATCHED = "matched"
    CLOSED = "closed"
    CANCELLED = "cancelled"


class RFQStatus(enum.StrEnum):
    DRAFT = "draft"
    SENT = "sent"
    QUOTED = "quoted"
    COUNTERED = "countered"
    AWARDED = "awarded"
    DECLINED = "declined"
    EXPIRED = "expired"
    WITHDRAWN = "withdrawn"  # never sent: a newer morning plan replaced it


class QuoteStatus(enum.StrEnum):
    RECEIVED = "received"
    COUNTERED = "countered"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    EXPIRED = "expired"


class TransferStatus(enum.StrEnum):
    PROPOSED = "proposed"
    APPROVED = "approved"
    IN_TRANSIT = "in_transit"
    RECEIVED = "received"
    CANCELLED = "cancelled"


class RecallMatchType(enum.StrEnum):
    LOT = "lot"
    INGREDIENT = "ingredient"


class RecallMatchStatus(enum.StrEnum):
    OPEN = "open"
    QUARANTINED = "quarantined"
    DISMISSED = "dismissed"
    RESOLVED = "resolved"


class ActionKind(enum.StrEnum):
    SEND_PO = "send_po"
    SEND_RFQ = "send_rfq"
    COUNTER_OFFER = "counter_offer"
    TRANSFER = "transfer"
    QUARANTINE = "quarantine"
    CLAIM_EMAIL = "claim_email"
    WRITE_OFF = "write_off"
    RETURN_TO_SUPPLIER = "return_to_supplier"
    FOLLOW_UP = "follow_up"


class ActionStatus(enum.StrEnum):
    PROPOSED = "proposed"
    PENDING_APPROVAL = "pending_approval"
    APPROVED = "approved"
    REJECTED = "rejected"
    FORBIDDEN = "forbidden"
    EXECUTED = "executed"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"  # by the agent, undecided: a newer plan replaced it


class PolicyDecision(enum.StrEnum):
    AUTO = "auto"
    NEEDS_APPROVAL = "needs_approval"
    FORBIDDEN = "forbidden"


class ApprovalDecision(enum.StrEnum):
    APPROVED = "approved"
    REJECTED = "rejected"


class JobStatus(enum.StrEnum):
    QUEUED = "queued"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    DEAD = "dead"


class MailDirection(enum.StrEnum):
    INBOUND = "inbound"
    OUTBOUND = "outbound"


class CalendarKind(enum.StrEnum):
    HOLIDAY = "holiday"
    FASTING = "fasting"
    SEASON = "season"
    LOCAL_EVENT = "local_event"
