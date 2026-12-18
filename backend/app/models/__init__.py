"""SQLAlchemy models. Importing this package registers every table on `Base.metadata`."""

from app.models.base import Base
from app.models.catalog import Batch, CalendarEvent, Product, ProductAlias, Sale, WeatherDaily
from app.models.operations import (
    Action,
    Approval,
    AuditLog,
    Job,
    LLMCall,
    MailboxMessage,
    Recall,
    RecallMatch,
)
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
    "Job",
    "LLMCall",
    "MailboxMessage",
    "POEvent",
    "POLine",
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
    "Tenant",
    "TenantSettings",
    "Transfer",
    "User",
    "WeatherDaily",
]
