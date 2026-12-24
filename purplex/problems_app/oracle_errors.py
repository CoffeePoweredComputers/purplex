"""Error codes for an oracle call that gave no answer.

The probe panel speaks of "the client", Refute of "the function"; the client
translates the code (``errors.api.<code>``) and fills in ``error_params``.
"""

from typing import Any

from purplex.utils.error_codes import ErrorCode

# Who the message is about: the prefix of the codes that differ.
CLIENT = "client"
FUNCTION = "function"

# ``error_type`` of OracleService.call to the end of the code.
_SUFFIXES = {
    "Timeout": "timeout",
    "MemoryError": "memory",
    "Busy": "busy",
    "SandboxError": "unavailable",
    "CompileError": "broken",
    "FunctionNotFound": "broken",
}

# The same for both.
_SHARED = {
    "InputTooLarge": ErrorCode.INPUT_TOO_LARGE,
    "SerializationError": ErrorCode.RESULT_UNUSABLE,
    "InvalidInput": ErrorCode.INVALID_INPUT,
}


def oracle_error_fields(
    subject: str, error_type: str | None, detail: str
) -> dict[str, Any]:
    """``code`` and ``error_params`` for a failed call.

    Args:
        subject: ``CLIENT`` or ``FUNCTION``.
        error_type: The outcome's ``error_type``.
        detail: The exception's own message, shown inside the translated one
            when the reference solution raised; without one (a bare
            ``assert``) the exception's name is.
    """
    if error_type in _SHARED:
        return {"code": _SHARED[error_type], "error_params": {}}
    if error_type in _SUFFIXES:
        return {"code": f"{subject}_{_SUFFIXES[error_type]}", "error_params": {}}
    return {
        "code": f"{subject}_error",
        "error_params": {"detail": detail or error_type or ""},
    }
