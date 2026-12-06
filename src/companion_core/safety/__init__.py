"""Safety boundary utilities: path sandbox, Memory-as-Data (G4), and Mental Crisis Guard (G5)."""

from companion_core.safety.crisis_guard import (
    CRISIS_PATTERNS,
    GENTLE_CRISIS_RESPONSE,
    CrisisAssessment,
    MentalCrisisGuardMiddleware,
    assess_mental_crisis,
)
from companion_core.safety.memory_guard import (
    MEMORY_CONTEXT_RULE,
    PromptInjectionGuard,
    sanitize_memory_payload,
    wrap_memory_context,
)
from companion_core.safety.sandbox import (
    SandboxViolationError,
    resolve_sandboxed_path,
    validate_identifier,
)

__all__ = [
    "CRISIS_PATTERNS",
    "CrisisAssessment",
    "GENTLE_CRISIS_RESPONSE",
    "MEMORY_CONTEXT_RULE",
    "MentalCrisisGuardMiddleware",
    "PromptInjectionGuard",
    "SandboxViolationError",
    "assess_mental_crisis",
    "resolve_sandboxed_path",
    "sanitize_memory_payload",
    "validate_identifier",
    "wrap_memory_context",
]
