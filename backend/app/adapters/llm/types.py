"""Provider-neutral model requests and responses.

A request is everything that determines the answer: model, system prompt, messages
(text, attachments, function calls and their results), the response JSON schema and
the tool declarations. Its `fingerprint` (SHA-256 of a canonical JSON form) keys the
response cache and the recorded fixtures FakeLLM replays.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

Role = Literal["user", "model", "tool"]
Tier = Literal["agent", "fast"]


class LLMError(Exception):
    """A model call failed for good (bad request, refused, schema never met)."""


class LLMTransientError(LLMError):
    """Worth retrying: rate limited, server error, timeout."""


class FixtureMissingError(LLMError):
    """FakeLLM has no recording and no scripted answer for this request."""


@dataclass(frozen=True)
class Attachment:
    mime_type: str
    data: bytes = field(repr=False)  # an invoice or a voice must not end up in a log

    @property
    def digest(self) -> str:
        return hashlib.sha256(self.data).hexdigest()


@dataclass(frozen=True)
class FunctionCall:
    name: str
    args: dict[str, Any]
    id: str | None = None


@dataclass(frozen=True)
class Message:
    role: Role
    text: str = ""
    attachments: tuple[Attachment, ...] = ()
    function_calls: tuple[FunctionCall, ...] = ()
    # role == "tool": the result of one function call
    tool_name: str | None = None
    tool_result: dict[str, Any] | None = None
    # The provider's own form of a model turn (e.g. Gemini content carrying thought
    # signatures), passed back verbatim on the next turn. Not part of the fingerprint.
    raw: Any = field(default=None, compare=False, repr=False)

    def canonical(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "text": self.text,
            "attachments": [[a.mime_type, a.digest] for a in self.attachments],
            "calls": [[c.name, c.args] for c in self.function_calls],
            "tool": [self.tool_name, self.tool_result] if self.role == "tool" else None,
        }


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    parameters: dict[str, Any]  # JSON schema of the arguments


@dataclass(frozen=True)
class LLMRequest:
    purpose: str
    tier: Tier
    model: str
    system: str
    messages: tuple[Message, ...]
    response_schema: dict[str, Any] | None = None
    tools: tuple[ToolSpec, ...] = ()
    temperature: float = 0.2

    def fingerprint(self) -> str:
        body = {
            "model": self.model,
            "system": self.system,
            "messages": [m.canonical() for m in self.messages],
            "schema": self.response_schema,
            "tools": [[t.name, t.description, t.parameters] for t in self.tools],
            "temperature": self.temperature,
        }
        blob = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
        return hashlib.sha256(blob.encode()).hexdigest()

    @property
    def prompt_text(self) -> str:
        """All user-visible text of the request (used by FakeLLM's scripted answers)."""
        return "\n".join(m.text for m in self.messages if m.text)


@dataclass(frozen=True)
class LLMResponse:
    text: str
    function_calls: tuple[FunctionCall, ...] = ()
    tokens_in: int = 0
    tokens_out: int = 0
    model: str = ""
    raw: Any = field(default=None, compare=False, repr=False)

    def to_json(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "function_calls": [
                {"name": c.name, "args": c.args, "id": c.id} for c in self.function_calls
            ],
            "tokens_in": self.tokens_in,
            "tokens_out": self.tokens_out,
            "model": self.model,
        }

    @classmethod
    def from_json(cls, d: dict[str, Any]) -> LLMResponse:
        return cls(
            text=str(d.get("text", "")),
            function_calls=tuple(
                FunctionCall(str(c["name"]), dict(c.get("args") or {}), c.get("id"))
                for c in d.get("function_calls") or []
            ),
            tokens_in=int(d.get("tokens_in", 0)),
            tokens_out=int(d.get("tokens_out", 0)),
            model=str(d.get("model", "")),
        )


# Receives the answer's text piece by piece while the model writes it. None means "drop
# what you have": the attempt failed half way and starts again.
OnText = Callable[[str | None], None]


class LLMBackend(Protocol):
    """One provider. `generate` makes exactly one model call (no retries, no cache):
    the wrapper in `app.adapters.llm.client` adds those."""

    name: str

    def generate(self, request: LLMRequest) -> LLMResponse: ...


@runtime_checkable
class StreamingBackend(Protocol):
    """A provider that can also hand out the text while it is written. The returned
    response is the same as `generate`'s."""

    def stream(self, request: LLMRequest, on_text: OnText) -> LLMResponse: ...


def estimate_tokens(text: str) -> int:
    """About four characters per token: used by FakeLLM to fill the usage columns."""
    return max(1, len(text) // 4)
