"""Gemini through the `google-genai` SDK.

One `generate_content` call per request (`generate_content_stream` when the chat shows
the answer while it is written). Structured output uses
`response_mime_type="application/json"` with `response_json_schema` (the Pydantic
model's JSON schema). Tools are declared with `parameters_json_schema`, and automatic
function calling is off: our agent loop runs every tool itself, so each call is
logged and checked. A model turn is passed back as the SDK's own `Content` object
(kept in `Message.raw`), which preserves Gemini's thought signatures between turns.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

import httpx
from google import genai
from google.genai import errors, types

from app.adapters.llm.types import (
    FunctionCall,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMTransientError,
    Message,
    OnText,
)

TRANSIENT_CODES = {408, 409, 429, 500, 502, 503, 504}


class GeminiClient:
    name = "gemini"

    def __init__(self, api_key: str, *, timeout_s: float = 60.0, client: Any = None) -> None:
        if client is None and not api_key:
            raise LLMError("GEMINI_API_KEY is not set")
        self._client = client or genai.Client(
            api_key=api_key, http_options=types.HttpOptions(timeout=int(timeout_s * 1000))
        )

    def generate(self, request: LLMRequest) -> LLMResponse:
        with _classified_errors():
            resp = self._client.models.generate_content(**_arguments(request))
        return from_response(resp, request.model)

    def stream(self, request: LLMRequest, on_text: OnText) -> LLMResponse:
        """The same call, handing out text as it is written. Every part of every chunk is
        kept in order, so the turn goes back to the model with its thought signatures."""
        parts: list[types.Part] = []
        usage = feedback = None
        answered = False
        with _classified_errors():
            for chunk in self._client.models.generate_content_stream(**_arguments(request)):
                usage = chunk.usage_metadata or usage
                feedback = chunk.prompt_feedback or feedback
                for candidate in (chunk.candidates or [])[:1]:
                    answered = True
                    for part in (candidate.content.parts or []) if candidate.content else []:
                        if part.text or part.function_call or part.thought_signature:
                            parts.append(part)
                        if part.text and not part.thought:
                            on_text(part.text)
        content = types.Content(role="model", parts=parts)
        whole = types.GenerateContentResponse(
            candidates=[types.Candidate(content=content)] if answered else [],
            usage_metadata=usage,
            prompt_feedback=feedback,
        )
        return from_response(whole, request.model)


@contextmanager
def _classified_errors() -> Iterator[None]:
    """SDK and network errors as ours: worth retrying, or not."""
    try:
        yield
    except errors.APIError as e:
        if e.code in TRANSIENT_CODES:
            raise LLMTransientError(f"gemini {e.code}: {e.message}") from e
        raise LLMError(f"gemini {e.code}: {e.message}") from e
    except (httpx.TimeoutException, httpx.TransportError) as e:
        raise LLMTransientError(f"gemini transport: {e}") from e


def _arguments(request: LLMRequest) -> dict[str, Any]:
    config = types.GenerateContentConfig(
        system_instruction=request.system or None,
        temperature=request.temperature,
        automatic_function_calling=types.AutomaticFunctionCallingConfig(disable=True),
    )
    if request.response_schema is not None:
        config.response_mime_type = "application/json"
        config.response_json_schema = request.response_schema
    if request.tools:
        config.tools = [
            types.Tool(
                function_declarations=[
                    types.FunctionDeclaration(
                        name=t.name,
                        description=t.description,
                        parameters_json_schema=t.parameters,
                    )
                    for t in request.tools
                ]
            )
        ]
    return {
        "model": request.model,
        "contents": [to_content(m) for m in request.messages],
        "config": config,
    }


def to_content(m: Message) -> types.Content:
    if m.raw is not None and isinstance(m.raw, types.Content):
        return m.raw
    if m.role == "tool":
        return types.Content(
            role="user",
            parts=[
                types.Part.from_function_response(
                    name=m.tool_name or "tool", response=m.tool_result or {}
                )
            ],
        )
    parts: list[types.Part] = []
    if m.text:
        parts.append(types.Part.from_text(text=m.text))
    for a in m.attachments:
        parts.append(types.Part.from_bytes(data=a.data, mime_type=a.mime_type))
    for c in m.function_calls:
        parts.append(
            types.Part(function_call=types.FunctionCall(name=c.name, args=c.args, id=c.id))
        )
    return types.Content(role="model" if m.role == "model" else "user", parts=parts)


def from_response(resp: Any, model: str) -> LLMResponse:
    texts: list[str] = []
    calls: list[FunctionCall] = []
    content = None
    candidates = getattr(resp, "candidates", None) or []
    if candidates:
        content = candidates[0].content
        for part in content.parts if content and content.parts else []:
            if getattr(part, "thought", False):
                continue
            if part.function_call is not None:
                fc = part.function_call
                calls.append(FunctionCall(fc.name or "", dict(fc.args or {}), fc.id))
            elif part.text:
                texts.append(part.text)
    usage = getattr(resp, "usage_metadata", None)
    t_in = (usage.prompt_token_count or 0) if usage else 0
    t_out = (
        ((usage.candidates_token_count or 0) + (usage.thoughts_token_count or 0)) if usage else 0
    )
    if not candidates:
        feedback = getattr(resp, "prompt_feedback", None)
        raise LLMError(f"gemini returned no candidates ({feedback})")
    return LLMResponse(
        text="".join(texts),
        function_calls=tuple(calls),
        tokens_in=t_in,
        tokens_out=t_out,
        model=model,
        raw=content,
    )
