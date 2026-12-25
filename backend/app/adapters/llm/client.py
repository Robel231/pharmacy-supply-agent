"""The one wrapper every model call goes through.

`LLM` adds to a provider backend (Gemini or FakeLLM):

- **structured output**: the response must validate against a Pydantic schema; one
  retry on a malformed answer, then `LLMError`;
- **retries with exponential backoff** on transient errors (rate limits, 5xx,
  timeouts), with seeded jitter;
- **a token-bucket rate limiter** per model tier, shared by the whole process;
- **a response cache** keyed by the request fingerprint (`llm_cache`): a repeated
  request costs nothing and returns the same answer;
- **a log row per call** (`llm_calls`): model, purpose, tokens in and out, latency,
  estimated cost, cache hit, error, and what it was for (`ref`).

The cache and the log are behind `LLMRecorder` so this module needs no database; the
service layer passes a recorder bound to the tenant's session.
"""

from __future__ import annotations

import json
import random
import time
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Protocol

from pydantic import BaseModel, ValidationError

from app.adapters.llm.ratelimit import TokenBucket, shared_bucket
from app.adapters.llm.types import (
    Attachment,
    LLMBackend,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMTransientError,
    Message,
    OnText,
    StreamingBackend,
    Tier,
    ToolSpec,
)


@dataclass(frozen=True)
class CallLog:
    model: str
    purpose: str
    prompt_hash: str
    tokens_in: int
    tokens_out: int
    latency_ms: int
    cost_usd_micros: int
    cached: bool
    error: str | None
    ref: str


class LLMRecorder(Protocol):
    def get_cached(self, prompt_hash: str) -> dict[str, Any] | None: ...

    def put_cached(
        self, prompt_hash: str, model: str, purpose: str, response: dict[str, Any]
    ) -> None: ...

    def log(self, call: CallLog) -> None: ...


class MemoryRecorder:
    """In-memory recorder for unit tests and scripts without a database."""

    def __init__(self) -> None:
        self.cache: dict[str, dict[str, Any]] = {}
        self.calls: list[CallLog] = []

    def get_cached(self, prompt_hash: str) -> dict[str, Any] | None:
        return self.cache.get(prompt_hash)

    def put_cached(
        self, prompt_hash: str, model: str, purpose: str, response: dict[str, Any]
    ) -> None:
        self.cache[prompt_hash] = response

    def log(self, call: CallLog) -> None:
        self.calls.append(call)


@dataclass(frozen=True)
class ModelConfig:
    agent_model: str
    fast_model: str
    rpm_agent: int = 10
    rpm_fast: int = 15
    max_retries: int = 4
    backoff_base_s: float = 1.0
    backoff_max_s: float = 30.0
    # USD per million tokens (input, output), per tier.
    price_agent: tuple[float, float] = (0.30, 2.50)
    price_fast: tuple[float, float] = (0.10, 0.40)


@dataclass
class Usage:
    tokens_in: int = 0
    tokens_out: int = 0
    cost_usd_micros: int = 0
    calls: int = 0
    cached_calls: int = 0

    def add(self, other: Usage) -> None:
        self.tokens_in += other.tokens_in
        self.tokens_out += other.tokens_out
        self.cost_usd_micros += other.cost_usd_micros
        self.calls += other.calls
        self.cached_calls += other.cached_calls


@dataclass(frozen=True)
class Structured[T: BaseModel]:
    value: T
    usage: Usage
    response: LLMResponse


@dataclass(frozen=True)
class Step:
    response: LLMResponse
    usage: Usage


@dataclass
class LLM:
    backend: LLMBackend
    config: ModelConfig
    recorder: LLMRecorder | None = None
    sleep: Callable[[float], None] = time.sleep
    seed: int = 0
    buckets: dict[str, TokenBucket] = field(default_factory=dict)
    requests: list[LLMRequest] = field(default_factory=list)  # every request made, for audits

    def __post_init__(self) -> None:
        self._rng = random.Random(self.seed)

    # ---------------------------------------------------------------- public API
    def structured[T: BaseModel](
        self,
        *,
        purpose: str,
        tier: Tier,
        system: str,
        prompt: str,
        schema: type[T],
        attachments: Sequence[Attachment] = (),
        ref: str = "",
        cache: bool = True,
        temperature: float = 0.2,
    ) -> Structured[T]:
        """Ask for one JSON object that validates against `schema`. No tools: this is
        the path for reading untrusted input (supplier emails, invoice photos)."""
        req = LLMRequest(
            purpose=purpose,
            tier=tier,
            model=self._model(tier),
            system=system,
            messages=(Message("user", prompt, tuple(attachments)),),
            response_schema=schema.model_json_schema(),
            temperature=temperature,
        )
        usage = Usage()
        last_error = ""
        for attempt in range(2):
            resp, u = self._call(req, ref=ref, use_cache=cache and attempt == 0)
            usage.add(u)
            try:
                value = schema.model_validate(_json_payload(resp.text))
            except (ValidationError, ValueError) as e:
                last_error = f"schema: {str(e)[:300]}"
                self._log_error(req, ref, last_error)
                continue
            if attempt == 0 and cache and not u.cached_calls:
                self._put_cache(req, resp)
            return Structured(value, usage, resp)
        raise LLMError(f"{purpose}: response did not match the schema ({last_error})")

    def step(
        self,
        *,
        purpose: str,
        system: str,
        messages: Sequence[Message],
        tools: Sequence[ToolSpec],
        ref: str = "",
        temperature: float = 0.2,
        on_text: OnText | None = None,
    ) -> Step:
        """One turn of a function-calling conversation with the agent model: the
        answer is text, function calls, or both. Not cached: tool results change.
        `on_text` gets the text while it is written; the returned step is complete
        either way and is the one to keep."""
        req = LLMRequest(
            purpose=purpose,
            tier="agent",
            model=self._model("agent"),
            system=system,
            messages=tuple(messages),
            tools=tuple(tools),
            temperature=temperature,
        )
        resp, usage = self._call(req, ref=ref, use_cache=False, on_text=on_text)
        return Step(resp, usage)

    # ---------------------------------------------------------------- internals
    def _model(self, tier: Tier) -> str:
        return self.config.agent_model if tier == "agent" else self.config.fast_model

    def _bucket(self, tier: Tier) -> TokenBucket:
        if tier not in self.buckets:
            rpm = self.config.rpm_agent if tier == "agent" else self.config.rpm_fast
            self.buckets[tier] = shared_bucket(f"{self.backend.name}:{tier}", rpm)
        return self.buckets[tier]

    def cost_micros(self, tier: Tier, tokens_in: int, tokens_out: int) -> int:
        p_in, p_out = self.config.price_agent if tier == "agent" else self.config.price_fast
        # USD per million tokens = micro-USD per token.
        return round(tokens_in * p_in + tokens_out * p_out)

    def _generate(self, req: LLMRequest, on_text: OnText | None) -> LLMResponse:
        if on_text is None:
            return self.backend.generate(req)
        if isinstance(self.backend, StreamingBackend):
            return self.backend.stream(req, on_text)
        resp = self.backend.generate(req)
        if resp.text:
            on_text(resp.text)
        return resp

    def _call(
        self, req: LLMRequest, *, ref: str, use_cache: bool, on_text: OnText | None = None
    ) -> tuple[LLMResponse, Usage]:
        self.requests.append(req)
        h = req.fingerprint()
        if use_cache and self.recorder is not None:
            hit = self.recorder.get_cached(h)
            if hit is not None:
                resp = LLMResponse.from_json(hit)
                self._log(req, h, resp, 0, cached=True, error=None, ref=ref)
                return resp, Usage(0, 0, 0, 1, 1)
        attempt = 0
        while True:
            # Replayed backends (FakeLLM) cost nothing and need no rate limit.
            if getattr(self.backend, "rate_limited", True):
                self._bucket(req.tier).acquire()
            t0 = time.perf_counter()
            try:
                resp = self._generate(req, on_text)
            except LLMTransientError as e:
                ms = int((time.perf_counter() - t0) * 1000)
                self._log(req, h, None, ms, cached=False, error=f"transient: {e}"[:500], ref=ref)
                if on_text is not None:
                    on_text(None)  # the next attempt writes the answer from the start
                if attempt >= self.config.max_retries:
                    raise LLMError(
                        f"{req.purpose}: gave up after {attempt + 1} attempts: {e}"
                    ) from e
                delay = min(self.config.backoff_max_s, self.config.backoff_base_s * 2**attempt)
                self.sleep(delay * (0.5 + self._rng.random() / 2))
                attempt += 1
                continue
            except LLMError as e:
                ms = int((time.perf_counter() - t0) * 1000)
                self._log(req, h, None, ms, cached=False, error=str(e)[:500], ref=ref)
                raise
            ms = int((time.perf_counter() - t0) * 1000)
            self._log(req, h, resp, ms, cached=False, error=None, ref=ref)
            cost = self.cost_micros(req.tier, resp.tokens_in, resp.tokens_out)
            return resp, Usage(resp.tokens_in, resp.tokens_out, cost, 1, 0)

    def _put_cache(self, req: LLMRequest, resp: LLMResponse) -> None:
        if self.recorder is not None:
            self.recorder.put_cached(req.fingerprint(), req.model, req.purpose, resp.to_json())

    def _log(
        self,
        req: LLMRequest,
        h: str,
        resp: LLMResponse | None,
        ms: int,
        *,
        cached: bool,
        error: str | None,
        ref: str,
    ) -> None:
        if self.recorder is None:
            return
        t_in = resp.tokens_in if resp and not cached else 0
        t_out = resp.tokens_out if resp and not cached else 0
        self.recorder.log(
            CallLog(
                model=req.model,
                purpose=req.purpose,
                prompt_hash=h,
                tokens_in=t_in,
                tokens_out=t_out,
                latency_ms=ms,
                cost_usd_micros=self.cost_micros(req.tier, t_in, t_out),
                cached=cached,
                error=error,
                ref=ref,
            )
        )

    def _log_error(self, req: LLMRequest, ref: str, error: str) -> None:
        self._log(req, req.fingerprint(), None, 0, cached=False, error=error, ref=ref)


def _json_payload(text: str) -> Any:
    """Parse a JSON answer, tolerating a Markdown code fence around it."""
    t = text.strip()
    if t.startswith("```"):
        t = t.split("\n", 1)[1] if "\n" in t else t[3:]
        t = t.rsplit("```", 1)[0]
    return json.loads(t)
