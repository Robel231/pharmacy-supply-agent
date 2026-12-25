"""FakeLLM: a deterministic stand-in for Gemini, so tests, evals and the whole demo
run without a key.

It answers a request from, in order:

1. **queued responses** pushed by a test for a purpose (`push`);
2. **recorded fixtures**: JSON files keyed by the request fingerprint, written by
   `RecordingBackend` from live runs (`backend/fixtures/llm/*.json`);
3. **scripted answers** (`app.adapters.llm.scripted`): small deterministic functions
   per purpose that fill the schema from the `<facts>` block of the prompt (emails,
   explanations, briefings), read the supplier simulator's own line format (quote
   parsing), or route a chat question to a tool by keywords.

The scripted answers are a test double, not a model: they make every pipeline run end
to end and make tests reproducible. Answer quality with real supplier emails comes
from Gemini (`LLM_PROVIDER=gemini`), which the evals measure in `--live` mode.
"""

from __future__ import annotations

import json
import re
from collections import defaultdict, deque
from pathlib import Path
from typing import Any

from app.adapters.llm.scripted import SCRIPTS
from app.adapters.llm.types import (
    FixtureMissingError,
    LLMBackend,
    LLMRequest,
    LLMResponse,
    OnText,
    estimate_tokens,
)

FIXTURES_DIR = Path(__file__).resolve().parents[3] / "fixtures" / "llm"


class FakeLLM:
    name = "fake"
    rate_limited = False  # replays cost nothing; see LLM._call

    def __init__(self, fixtures_dir: Path | None = FIXTURES_DIR, *, scripted: bool = True) -> None:
        self.recordings: dict[str, dict[str, Any]] = {}
        self.scripted = scripted
        self.queues: dict[str, deque[LLMResponse]] = defaultdict(deque)
        self.requests: list[LLMRequest] = []
        if fixtures_dir is not None and fixtures_dir.is_dir():
            for f in sorted(fixtures_dir.glob("*.json")):
                rec = json.loads(f.read_text())
                self.recordings[rec["fingerprint"]] = rec["response"]

    def push(self, purpose: str, response: LLMResponse | dict[str, Any] | str) -> None:
        """Queue the next answer for `purpose` (a dict is sent as JSON text)."""
        if isinstance(response, dict):
            response = LLMResponse(text=json.dumps(response))
        elif isinstance(response, str):
            response = LLMResponse(text=response)
        self.queues[purpose].append(response)

    def generate(self, request: LLMRequest) -> LLMResponse:
        self.requests.append(request)
        queue = self.queues.get(request.purpose)
        if queue:
            return self._usage(request, queue.popleft())
        rec = self.recordings.get(request.fingerprint())
        if rec is not None:
            return self._usage(request, LLMResponse.from_json(rec))
        script = SCRIPTS.get(request.purpose.split(".")[0]) if self.scripted else None
        if script is None:
            raise FixtureMissingError(
                f"no fixture for {request.purpose} ({request.fingerprint()[:12]})"
            )
        return self._usage(request, script(request))

    def stream(self, request: LLMRequest, on_text: OnText) -> LLMResponse:
        """The same answer, handed out a few words at a time."""
        resp = self.generate(request)
        words = re.findall(r"\s*\S+\s*", resp.text)
        for i in range(0, len(words), 4):
            on_text("".join(words[i : i + 4]))
        return resp

    @staticmethod
    def _usage(request: LLMRequest, resp: LLMResponse) -> LLMResponse:
        if resp.tokens_in or resp.tokens_out:
            return resp
        prompt = request.system + request.prompt_text
        out = resp.text + json.dumps([c.args for c in resp.function_calls])
        return LLMResponse(
            text=resp.text,
            function_calls=resp.function_calls,
            tokens_in=estimate_tokens(prompt),
            tokens_out=estimate_tokens(out),
            model=request.model,
        )


class RecordingBackend:
    """Wraps a live backend and saves every answer as a fixture FakeLLM can replay."""

    def __init__(self, inner: LLMBackend, fixtures_dir: Path = FIXTURES_DIR) -> None:
        self.inner = inner
        self.name = f"recording:{inner.name}"
        self.rate_limited: bool = getattr(inner, "rate_limited", True)
        self.dir = fixtures_dir

    def generate(self, request: LLMRequest) -> LLMResponse:
        resp = self.inner.generate(request)
        self.dir.mkdir(parents=True, exist_ok=True)
        fp = request.fingerprint()
        (self.dir / f"{request.purpose.replace(':', '_')}-{fp[:16]}.json").write_text(
            json.dumps(
                {"fingerprint": fp, "purpose": request.purpose, "response": resp.to_json()},
                indent=1,
                ensure_ascii=False,
            )
        )
        return resp
