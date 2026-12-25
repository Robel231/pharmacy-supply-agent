"""Email drafts carry real line breaks, however the model escaped them."""

from __future__ import annotations

import pytest

from app.agent.schemas import EmailDraft


@pytest.mark.parametrize(
    "raw",
    [
        r'{"subject": "Quote", "body": "Dear Customer,\n\nThank you."}',
        r'{"subject": "Quote", "body": "Dear Customer,\\n\\nThank you."}',
        r'{"subject": "Quote", "body": "Dear Customer,\\r\\n\\r\\nThank you."}',
    ],
    ids=["escaped-once", "escaped-twice", "escaped-twice-crlf"],
)
def test_body_has_real_line_breaks(raw: str) -> None:
    assert EmailDraft.model_validate_json(raw).body == "Dear Customer,\n\nThank you."
