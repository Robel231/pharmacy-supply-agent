"""Model adapter: one wrapper (`LLM`) over a provider backend (`GeminiClient` or
`FakeLLM`). Build one with `app.services.llm.build_llm`."""

from app.adapters.llm.client import LLM, MemoryRecorder, ModelConfig, Structured, Usage
from app.adapters.llm.fake import FakeLLM, RecordingBackend
from app.adapters.llm.types import (
    Attachment,
    FunctionCall,
    LLMError,
    LLMRequest,
    LLMResponse,
    LLMTransientError,
    Message,
    ToolSpec,
)

__all__ = [
    "LLM",
    "Attachment",
    "FakeLLM",
    "FunctionCall",
    "LLMError",
    "LLMRequest",
    "LLMResponse",
    "LLMTransientError",
    "MemoryRecorder",
    "Message",
    "ModelConfig",
    "RecordingBackend",
    "Structured",
    "ToolSpec",
    "Usage",
]
