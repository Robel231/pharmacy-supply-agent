"""Mail adapters: `LocalMailbox` (Postgres) and `GmailProvider` (Gmail API)."""

from app.adapters.mail.gmail import GmailError, GmailProvider
from app.adapters.mail.local import LocalMailbox, to_message
from app.adapters.mail.types import MailMessage, MailProvider, OutgoingMail, message_id_for

__all__ = [
    "GmailError",
    "GmailProvider",
    "LocalMailbox",
    "MailMessage",
    "MailProvider",
    "OutgoingMail",
    "message_id_for",
    "to_message",
]
