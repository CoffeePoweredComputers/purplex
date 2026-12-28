"""Check a Refute problem's claim against one input, while it is written.

The author's editor asks this before the problem is saved: does the reference
solution, called with a counterexample the author knows, make the claim's
predicate false? It is advice. Nothing is stored and nothing is graded.
"""

from typing import Any

from ..languages import get_language
from .admin_service import AdminProblemService
from .oracle_service import OracleService
from .probe_service import validate_probe_input
from .validation_service import ProblemValidationService


class ClaimCheckError(ValueError):
    """The request cannot be used: a part is missing or does not fit."""


class ClaimCheckService:
    """Runs an unsaved reference solution once and evaluates a claim predicate."""

    @staticmethod
    def check(data: dict[str, Any]) -> dict[str, Any]:
        """Call the reference solution with ``inputs`` and judge the claim.

        Args:
            data: ``programming_language`` (default Python),
                ``function_signature``, ``reference_solution``,
                ``claim_predicate`` (may be blank) and ``inputs`` (parameter
                name to JSON value).

        Returns:
            ``{"ok": True, "result", "claim_holds", "predicate_error"}`` when
            the function returned. ``claim_holds`` is None without a predicate,
            or with one that cannot be evaluated; ``predicate_error`` then says
            why. Grading's fallback to the words of the claim is never used.
            ``{"ok": False, "error"}`` when the function did not return.

        Raises:
            ClaimCheckError: A field is missing or does not fit the signature.
        """
        # Imported here: the handler imports the services package.
        from ..handlers.refute.handler import (
            claim_holds,
            function_to_call,
            json_result,
            received_args,
        )

        if not isinstance(data, dict):
            raise ClaimCheckError("The request must be a JSON object")
        key, _, error = AdminProblemService.resolve_test_run_language(data)
        if error:
            raise ClaimCheckError(error)
        signature = _text(data, "function_signature", required=True)
        reference = _text(data, "reference_solution", required=True)
        predicate = _text(data, "claim_predicate").strip()
        inputs = data.get("inputs")
        if not isinstance(inputs, dict):
            raise ClaimCheckError(
                "inputs must be an object mapping parameter names to values"
            )
        fits, message = validate_probe_input(signature, inputs, language=key)
        if not fits:
            raise ClaimCheckError(message)

        language = get_language(key)
        name = function_to_call(language, signature, reference)
        outcome = OracleService.call(
            reference, name, inputs, language=key, signature=signature
        )
        if not outcome["ok"]:
            return {
                "ok": False,
                "error": _failure_text(outcome, key, signature, reference, name),
            }

        result = outcome["result"]
        holds, predicate_error = None, None
        if predicate:
            predicate_error = ProblemValidationService.validate_claim_predicate(
                predicate, signature
            )
            if predicate_error is None:
                try:
                    holds = claim_holds(
                        predicate, received_args(language, signature, inputs), result
                    )
                except Exception as e:
                    # Any error of the author's own expression, told to its author
                    predicate_error = f"{type(e).__name__}: {e}"
        return {
            "ok": True,
            "result": json_result(result),
            "claim_holds": holds,
            "predicate_error": predicate_error,
        }


def _text(data: dict[str, Any], field: str, *, required: bool = False) -> str:
    """A text field of the request, as sent."""
    value = data.get(field) or ""
    if not isinstance(value, str):
        raise ClaimCheckError(f"{field} must be text")
    if required and not value.strip():
        raise ClaimCheckError(f"{field} is required to check the claim")
    return value


def _failure_text(
    outcome: dict[str, Any], language: str, signature: str, reference: str, name: str
) -> str:
    """Why the function did not return, for the author of its code."""
    kind, text = outcome["error_type"], outcome["error"]
    if kind == "FunctionNotFound":
        return f"The reference solution does not define a function named '{name}'."
    if kind == "CompileError":
        # The compiler's own message: whoever asks wrote the code
        detail = OracleService.compile_error(
            reference, name, language=language, signature=signature
        )
        return f"{text}\n{detail}" if detail else text
    if kind in ("SandboxError", "Busy", "Timeout", "InputTooLarge", "InvalidInput"):
        return text
    return f"{kind}: {text}" if text else kind
