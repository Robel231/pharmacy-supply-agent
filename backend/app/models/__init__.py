"""SQLAlchemy models. Importing this package registers every table on `Base.metadata`."""

from app.models.base import Base
from app.models.catalog import Batch, CalendarEvent, Product, ProductAlias, Sale, WeatherDaily
from app.models.operations import (
    Action,
    Approval,
    AuditLog,
    ChatMessage,
    Job,
    LLMCache,
    LLMCall,
    MailboxMessage,
    Recall,
    RecallMatch,
    SyncState,
)
from app.models.planning import PlanRun
from app.models.procurement import (
    RFQ,
    POEvent,
    POLine,
    PurchaseOrder,
    Quote,
    RFQLine,
    Supplier,
    SupplierDelivery,
    SupplierProduct,
    Transfer,
    TransferOrder,
)
from app.models.tenancy import Branch, Tenant, TenantSettings, User

__all__ = [
    "RFQ",
    "Action",
    "Approval",
    "AuditLog",
    "Base",
    "Batch",
    "Branch",
    "CalendarEvent",
    "ChatMessage",
    "Job",
    "LLMCache",
    "LLMCall",
    "MailboxMessage",
    "POEvent",
    "POLine",
    "PlanRun",
    "Product",
    "ProductAlias",
    "PurchaseOrder",
    "Quote",
    "RFQLine",
    "Recall",
    "RecallMatch",
    "Sale",
    "Supplier",
    "SupplierDelivery",
    "SupplierProduct",
    "SyncState",
    "Tenant",
    "TenantSettings",
    "Transfer",
    "TransferOrder",
    "User",
    "WeatherDaily",
]
