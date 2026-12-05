"""Safety boundary utilities: path sandbox and Memory-as-Data isolation."""

from companion_core.safety.memory_guard import (
    MEMORY_CONTEXT_RULE,
    sanitize_memory_payload,
    wrap_memory_context,
)
from companion_core.safety.sandbox import (
    SandboxViolationError,
    resolve_sandboxed_path,
    validate_identifier,
)

__all__ = [
    "MEMORY_CONTEXT_RULE",
    "SandboxViolationError",
    "resolve_sandboxed_path",
    "sanitize_memory_payload",
    "validate_identifier",
    "wrap_memory_context",
]
