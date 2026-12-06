"""AI editorial integration package for Economic Wire AI."""

from economic_wire.ai.gemini import (
    AIInvocationResult,
    AIQuotaExceededError,
    AIUnavailableError,
    EditorAIProtocol,
    GeminiEditorClient,
    MockAIAdapter,
    build_editor_prompt_payload,
    load_editor_prompt,
)
from economic_wire.ai.schemas import (
    PROMPT_VERSION,
    AIEditorResponseSchema,
    ClaimSchema,
    ImportanceComponentsSchema,
    KeyFigureSchema,
    parse_ai_editor_output,
)

__all__ = [
    "PROMPT_VERSION",
    "AIEditorResponseSchema",
    "AIInvocationResult",
    "AIQuotaExceededError",
    "AIUnavailableError",
    "ClaimSchema",
    "EditorAIProtocol",
    "GeminiEditorClient",
    "ImportanceComponentsSchema",
    "KeyFigureSchema",
    "MockAIAdapter",
    "build_editor_prompt_payload",
    "load_editor_prompt",
    "parse_ai_editor_output",
]
