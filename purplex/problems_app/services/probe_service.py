"""
Probe Service for Probeable Code problems.

Handles:
- Oracle execution (running reference_solution with student-provided inputs)
- Probe count tracking in Redis
- Probe limit enforcement based on probe_mode
"""

import json
import logging
import math
from typing import TYPE_CHECKING, Any

from purplex.utils.redis_client import get_rate_limit_client

from ..languages import DEFAULT_LANGUAGE, ValueType, language_for
from ..languages.literals import (
    C_LITERALS,
    JAVA_LITERALS,
    LiteralError,
    LiteralSyntax,
    render_literal,
)
from ..languages.signature import (
    normalize_container_type,
    normalize_primitive_type,
    parse_function_signature,
    value_type,
)

if TYPE_CHECKING:
    from purplex.problems_app.models import ProbeableCodeProblem

logger = logging.getLogger(__name__)

# Redis key prefixes
PROBE_COUNT_PREFIX = "probe:count:"
SUBMISSION_COUNT_PREFIX = "probe:submissions:"
PROBE_HISTORY_PREFIX = "probe:history:"

# TTL for probe data (7 days)
PROBE_DATA_TTL = 60 * 60 * 24 * 7

# Shown instead of the raw oracle exception when the signature is hidden, so the
# error text cannot reveal parameter types the instructor chose to hide.
HIDDEN_ORACLE_ERROR = "These inputs could not be evaluated. Try different values."

# Shown in both reveal modes: neither reveals anything about parameter types.
ORACLE_TIMEOUT_ERROR = "The oracle took too long on these inputs. Try smaller values."
ORACLE_MEMORY_ERROR = (
    "The oracle ran out of memory on these inputs. Try smaller values."
)
ORACLE_INPUT_TOO_LARGE_ERROR = "Probe inputs are too large."
ORACLE_BUSY_ERROR = "The oracle is busy right now. Try again in a moment."
# The reference solution itself does not compile. Never the compiler's text: it
# quotes the source, which is the answer to the problem.
ORACLE_COMPILE_ERROR = (
    "The oracle for this problem is not working. Please tell your instructor."
)

# Indefinite article per canonical kind, for error messages.
_KIND_ARTICLES: dict[str, str] = {
    "int": "an",
    "float": "a",
    "bool": "a",
    "str": "a",
}


class ProbeService:
    """Service for handling probe queries in Probeable Code problems."""

    @classmethod
    def execute_probe(
        cls,
        problem: "ProbeableCodeProblem",
        user_id: int,
        probe_input: dict[str, Any],
        *,
        demo: bool = False,
    ) -> dict[str, Any]:
        """
        Execute a probe query against the oracle (reference_solution).

        Args:
            problem: The ProbeableCodeProblem instance
            user_id: ID of the user making the probe
            probe_input: Dictionary of input parameter values
            demo: An anonymous demo visitor's probe: the oracle runs in the
                separate demo pool (see OracleService).

        Returns:
            Dict with success, result, error, and probe_status fields
        """
        # Check probe limits first
        can_probe, probe_status = cls.check_probe_limit(problem, user_id)
        if not can_probe:
            return {
                "success": False,
                "result": None,
                "error": probe_status.get("message", "Probe limit reached"),
                "probe_status": probe_status,
            }

        # Execute the oracle
        result = cls._execute_oracle(
            problem.reference_solution,
            problem.function_name,
            probe_input,
            reveal_types=getattr(problem, "show_function_signature", True),
            demo=demo,
            language=language_for(problem).key,
            signature=getattr(problem, "function_signature", None),
        )

        if result["success"]:
            # Increment probe count and store in history
            cls._record_probe(problem, user_id, probe_input, result["result"])

        # Get updated probe status
        _, updated_status = cls.check_probe_limit(problem, user_id)

        return {
            "success": result["success"],
            "result": result["result"],
            "error": result.get("error"),
            "probe_status": updated_status,
        }

    @classmethod
    def validate_input(
        cls, problem: "ProbeableCodeProblem", probe_input: dict[str, Any]
    ) -> tuple[bool, str | None]:
        """Validate probe input against the problem's function signature.

        Type names appear in error messages only when the problem shows its
        signature to students.

        Args:
            problem: The probeable problem being probed.
            probe_input: Dictionary of parameter name -> value.

        Returns:
            Tuple of (is_valid, error_message).
        """
        return validate_probe_input(
            problem.function_signature,
            probe_input,
            reveal_types=getattr(problem, "show_function_signature", True),
            language=language_for(problem).key,
        )

    @classmethod
    def check_probe_limit(
        cls, problem: "ProbeableCodeProblem", user_id: int
    ) -> tuple[bool, dict[str, Any]]:
        """
        Check if user can make another probe based on probe_mode.

        Args:
            problem: The ProbeableCodeProblem instance
            user_id: ID of the user

        Returns:
            Tuple of (can_probe: bool, status: dict)
            Status includes: remaining_probes, total_used, mode, message
        """
        mode = problem.probe_mode
        max_probes = problem.max_probes

        if mode == "explore":
            # Unlimited probing
            probes_used = cls._get_probe_count(problem.id, user_id)
            return True, {
                "mode": "explore",
                "remaining": None,  # Unlimited
                "used": probes_used,
                "can_probe": True,
                "message": "Unlimited probes available",
            }

        probes_used = cls._get_probe_count(problem.id, user_id)

        if mode == "block":
            # N probes total, then disabled
            remaining = max(0, max_probes - probes_used)
            can_probe = remaining > 0

            return can_probe, {
                "mode": "block",
                "remaining": remaining,
                "used": probes_used,
                "max_probes": max_probes,
                "can_probe": can_probe,
                "message": (
                    f"{remaining} probes remaining"
                    if can_probe
                    else "No probes remaining"
                ),
            }

        elif mode == "cooldown":
            # N probes -> submit X times -> get M more probes
            submissions_since_refill = cls._get_submission_count_since_refill(
                problem.id, user_id
            )
            cooldown_attempts = problem.cooldown_attempts
            cooldown_refill = problem.cooldown_refill

            # Calculate effective probe budget
            # Start with max_probes, add cooldown_refill for each completed cooldown cycle
            refill_cycles = submissions_since_refill // cooldown_attempts
            effective_budget = max_probes + (refill_cycles * cooldown_refill)
            remaining = max(0, effective_budget - probes_used)
            can_probe = remaining > 0

            # Calculate submissions needed for next refill
            submissions_to_next_refill = cooldown_attempts - (
                submissions_since_refill % cooldown_attempts
            )

            return can_probe, {
                "mode": "cooldown",
                "remaining": remaining,
                "used": probes_used,
                "max_probes": max_probes,
                "can_probe": can_probe,
                "cooldown_attempts": cooldown_attempts,
                "cooldown_refill": cooldown_refill,
                "submissions_since_refill": submissions_since_refill,
                "submissions_to_next_refill": (
                    submissions_to_next_refill if not can_probe else None
                ),
                "message": cls._build_cooldown_message(
                    remaining, submissions_to_next_refill, can_probe
                ),
            }

        # Unknown mode - default to allowing
        logger.warning(f"Unknown probe_mode: {mode} for problem {problem.id}")
        return True, {
            "mode": mode,
            "remaining": None,
            "used": probes_used,
            "can_probe": True,
            "message": "Probing allowed",
        }

    @classmethod
    def record_submission(cls, problem_id: int, user_id: int) -> None:
        """
        Record a code submission for cooldown tracking.

        Called after a user submits code (not probe queries).
        """
        redis = get_rate_limit_client()
        key = f"{SUBMISSION_COUNT_PREFIX}{problem_id}:{user_id}"

        try:
            redis.incr(key)
            redis.expire(key, PROBE_DATA_TTL)
            logger.debug(
                f"Recorded submission for problem {problem_id}, user {user_id}"
            )
        except Exception as e:
            logger.error(f"Failed to record submission count: {e}")

    @classmethod
    def get_probe_history(
        cls, problem_id: int, user_id: int, limit: int = 50
    ) -> list[dict[str, Any]]:
        """
        Get the user's probe history for a problem.

        Args:
            problem_id: The problem ID
            user_id: The user ID
            limit: Maximum number of history entries to return

        Returns:
            List of probe history entries (most recent first)
        """
        redis = get_rate_limit_client()
        key = f"{PROBE_HISTORY_PREFIX}{problem_id}:{user_id}"

        try:
            # Get most recent entries
            history_json = redis.lrange(key, 0, limit - 1)
            history = []
            for entry_json in history_json:
                try:
                    history.append(json.loads(entry_json))
                except json.JSONDecodeError:
                    continue
            return history
        except Exception as e:
            logger.error(f"Failed to get probe history: {e}")
            return []

    @classmethod
    def get_probe_status(
        cls, problem: "ProbeableCodeProblem", user_id: int
    ) -> dict[str, Any]:
        """
        Get current probe status without executing a probe.

        Useful for frontend to display probe availability.
        """
        _, status = cls.check_probe_limit(problem, user_id)
        return status

    # --- Private Methods ---

    @classmethod
    def _execute_oracle(
        cls,
        reference_code: str,
        function_name: str,
        args: dict[str, Any],
        *,
        reveal_types: bool = True,
        demo: bool = False,
        language: str = DEFAULT_LANGUAGE,
        signature: str | None = None,
    ) -> dict[str, Any]:
        """
        Execute the oracle (reference_solution) with provided arguments.

        Runs isolated and resource-limited (see OracleService) so a slow or
        memory-hungry oracle cannot stall the web worker.

        Args:
            reference_code: The reference solution code
            function_name: Name of the function to call
            args: Arguments to pass to the function
            reveal_types: When False (signature hidden), oracle exceptions are
                replaced by HIDDEN_ORACLE_ERROR so their text cannot leak
                parameter types.
            demo: Run in the demo pool (see OracleService).
            language: The problem's programming language key.
            signature: The problem's canonical signature; a compiled language
                needs it.

        Returns:
            Dict with 'success', 'result', 'error' keys.
        """
        from .oracle_service import OracleService

        outcome = OracleService.call(
            reference_code,
            function_name,
            args,
            language=language,
            signature=signature,
            demo=demo,
        )
        if outcome["ok"]:
            return {"success": True, "result": outcome["result"], "error": None}

        error_type = outcome.get("error_type")
        error = outcome.get("error", "")

        if error_type == "FunctionNotFound":
            message = f"Function '{function_name}' not defined in reference solution"
        elif error_type == "Timeout":
            message = ORACLE_TIMEOUT_ERROR
        elif error_type == "MemoryError":
            message = ORACLE_MEMORY_ERROR
        elif error_type == "InputTooLarge":
            message = ORACLE_INPUT_TOO_LARGE_ERROR
        elif error_type == "Busy":
            message = ORACLE_BUSY_ERROR
        elif error_type == "CompileError":
            message = ORACLE_COMPILE_ERROR
        elif not reveal_types:
            logger.info("Oracle %s hidden from student: %s", error_type, error)
            message = HIDDEN_ORACLE_ERROR
        elif error_type == "TypeError":
            # Usually wrong number/type of arguments
            message = f"Invalid arguments: {error}"
        else:
            message = error

        return {"success": False, "result": None, "error": message}

    @classmethod
    def _get_probe_count(cls, problem_id: int, user_id: int) -> int:
        """Get the number of probes used by a user for a problem."""
        redis = get_rate_limit_client()
        key = f"{PROBE_COUNT_PREFIX}{problem_id}:{user_id}"

        try:
            count = redis.get(key)
            return int(count) if count else 0
        except Exception as e:
            logger.error(f"Failed to get probe count: {e}")
            return 0

    @classmethod
    def _get_submission_count_since_refill(cls, problem_id: int, user_id: int) -> int:
        """Get the number of code submissions since last probe refill."""
        redis = get_rate_limit_client()
        key = f"{SUBMISSION_COUNT_PREFIX}{problem_id}:{user_id}"

        try:
            count = redis.get(key)
            return int(count) if count else 0
        except Exception as e:
            logger.error(f"Failed to get submission count: {e}")
            return 0

    @classmethod
    def _record_probe(
        cls,
        problem: "ProbeableCodeProblem",
        user_id: int,
        probe_input: dict[str, Any],
        result: Any,
    ) -> None:
        """Record a successful probe in Redis."""
        redis = get_rate_limit_client()
        problem_id = problem.id

        try:
            # Increment probe count
            count_key = f"{PROBE_COUNT_PREFIX}{problem_id}:{user_id}"
            redis.incr(count_key)
            redis.expire(count_key, PROBE_DATA_TTL)

            # Add to history (LPUSH for most recent first)
            history_key = f"{PROBE_HISTORY_PREFIX}{problem_id}:{user_id}"
            history_entry = json.dumps(
                {
                    "input": probe_input,
                    "output": cls._serialize_result(result),
                    "timestamp": cls._get_timestamp(),
                }
            )
            redis.lpush(history_key, history_entry)
            redis.ltrim(history_key, 0, 99)  # Keep last 100 probes
            redis.expire(history_key, PROBE_DATA_TTL)

            logger.debug(
                f"Recorded probe for problem {problem_id}, user {user_id}: "
                f"input={probe_input}"
            )
        except Exception as e:
            logger.error(f"Failed to record probe: {e}")

    @staticmethod
    def _serialize_result(result: Any) -> Any:
        """Serialize a probe result for storage/transmission."""
        # Handle common types that need special serialization
        if isinstance(result, (set, frozenset)):
            return list(result)
        if isinstance(result, bytes):
            return result.decode("utf-8", errors="replace")
        # Default: return as-is (json.dumps will handle most cases)
        return result

    @staticmethod
    def _get_timestamp() -> str:
        """Get current timestamp as ISO string."""
        from datetime import datetime

        return datetime.utcnow().isoformat() + "Z"

    @staticmethod
    def _build_cooldown_message(
        remaining: int, submissions_to_next: int, can_probe: bool
    ) -> str:
        """Build a user-friendly message for cooldown mode."""
        if can_probe:
            return f"{remaining} probes remaining"
        else:
            if submissions_to_next == 1:
                return f"No probes remaining. Submit {submissions_to_next} more time to unlock more probes."
            return f"No probes remaining. Submit {submissions_to_next} more times to unlock more probes."


def _matches_primitive(value: Any, kind: str) -> bool:
    """Check whether a JSON-decoded value satisfies a canonical primitive kind.

    ``bool`` is a subclass of ``int`` in Python, so it is excluded explicitly
    from the numeric kinds.

    Args:
        value: The probe value.
        kind: Canonical kind from normalize_primitive_type.

    Returns:
        True if the value is acceptable for the kind.
    """
    if kind == "int":
        return isinstance(value, int) and not isinstance(value, bool)
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "str":
        return isinstance(value, str)
    return True


def _matches_container(value: Any, spec: dict[str, Any]) -> bool:
    """Check a JSON-decoded value against a normalize_container_type spec.

    list, tuple and set values arrive as JSON arrays. Dict keys arrive as JSON
    object keys, which are always strings, so keys are only checked against a
    ``str`` key kind; other key kinds are not checkable on the wire.

    Args:
        value: The probe value.
        spec: Output of normalize_container_type.

    Returns:
        True if the value has the container shape and every checked item,
        key and value matches its primitive kind.
    """
    if spec["kind"] == "dict":
        if not isinstance(value, dict):
            return False
        key_kind, value_kind = spec["key"], spec["value"]
        if key_kind == "str" and not all(_matches_primitive(k, "str") for k in value):
            return False
        if value_kind and not all(
            _matches_primitive(v, value_kind) for v in value.values()
        ):
            return False
        return True

    if not isinstance(value, list):
        return False
    item_kind = spec["item"]
    if item_kind and not all(_matches_primitive(v, item_kind) for v in value):
        return False
    return True


def _container_description(spec: dict[str, Any]) -> str:
    """Describe a container spec for a revealed-type error message.

    Args:
        spec: Output of normalize_container_type.

    Returns:
        Text such as ``"a list of str"``, ``"a dict of str to int"`` or
        ``"a list"`` when the item kinds are unchecked.
    """
    kind = spec["kind"]
    if kind == "dict":
        if spec["key"] and spec["value"]:
            return f"a dict of {spec['key']} to {spec['value']}"
        return "a dict"
    if spec["item"]:
        return f"a {kind} of {spec['item']}"
    return f"a {kind}"


# How the compiled languages write each argument. Used only to check that a
# value can be written at all (a C string cannot hold NUL); the oracle receives
# its arguments as data, never as these literals.
_COMPILED_LITERALS: dict[str, LiteralSyntax] = {
    "java": JAVA_LITERALS,
    "c": C_LITERALS,
}

# What each portable type is called in messages for Java and C problems.
_COMPILED_DESCRIPTIONS: dict[ValueType, str] = {
    ValueType.INT: "an int",
    ValueType.FLOAT: "a double",
    ValueType.BOOL: "true or false",
    ValueType.STR: "a string",
    ValueType.LIST_OF_INT: "an array of int",
    ValueType.LIST_OF_FLOAT: "an array of double",
    ValueType.LIST_OF_BOOL: "an array of true and false",
    ValueType.LIST_OF_STR: "an array of strings",
}


def _compiled_type_error(type_hint: str, value: Any, language: str) -> str | None:
    """Why ``value`` cannot be passed to a Java or C function, or None.

    Args:
        type_hint: The parameter's canonical type hint.
        value: The JSON-decoded probe value.
        language: ``"java"`` or ``"c"``.

    Returns:
        The end of a sentence that starts with the parameter's name: the
        expected type when the shape is wrong, or what does not fit (a 32-bit
        overflow, a NUL in a C string) when only the value is.
    """
    kind = value_type(type_hint)
    if kind not in _COMPILED_DESCRIPTIONS:
        return None  # authoring rejects these; the oracle call reports it
    primitive = normalize_primitive_type(type_hint)
    if primitive is not None:
        right_shape = _matches_primitive(value, primitive)
    else:
        right_shape = _matches_container(value, normalize_container_type(type_hint))
    if not right_shape:
        return f"must be {_COMPILED_DESCRIPTIONS[kind]}"
    try:
        render_literal(_COMPILED_LITERALS[language], kind, value)
    except LiteralError as error:
        return f"is not valid: {error}"
    return None


def _is_finite(value: Any) -> bool:
    """False if a JSON-decoded value is or contains NaN or an infinity."""
    if isinstance(value, float):
        return math.isfinite(value)
    if isinstance(value, dict):
        return all(_is_finite(item) for item in value.values())
    return not isinstance(value, list) or all(_is_finite(item) for item in value)


def validate_probe_input(
    signature: str,
    probe_input: dict[str, Any],
    *,
    reveal_types: bool = True,
    language: str = DEFAULT_LANGUAGE,
) -> tuple[bool, str | None]:
    """
    Validate probe input against function signature.

    Parameter names are checked first (missing, then unknown). Then, in
    signature order, each parameter with a primitive type hint (int, float,
    bool, str and their aliases) is checked against its value, and each
    one-level container hint (list/tuple/set/dict, see
    normalize_container_type) is checked for shape and primitive items.
    Other hints (Any, Optional, nested item types, classes) are not checked.
    NaN and infinity are refused whatever the hint: JSON has neither, but a
    number such as 1e999 decodes to one, and nothing could send it back.

    Java and C problems use the same name checks, then the value rules of
    ``languages/literals.py`` that their harnesses apply: 32-bit ints, exact
    floats, no NUL in a C string.

    Args:
        signature: The function signature
        probe_input: Dictionary of parameter name -> value
        reveal_types: When False, type-mismatch messages do not name the
            expected type (used when the signature is hidden from students).
        language: The problem's programming language key.

    Returns:
        Tuple of (is_valid, error_message)
    """
    for name, value in probe_input.items():
        if not _is_finite(value):
            return False, f"Parameter '{name}' must not be NaN or infinite"

    params = parse_function_signature(signature)

    if not params and language == DEFAULT_LANGUAGE:
        # Can't validate without signature info
        return True, None

    param_names = {p["name"] for p in params}
    input_names = set(probe_input.keys())

    # Check for missing required parameters
    missing = param_names - input_names
    if missing:
        return False, f"Missing required parameters: {', '.join(missing)}"

    # Check for extra parameters
    extra = input_names - param_names
    if extra:
        return False, f"Unknown parameters: {', '.join(extra)}"

    # Check primitive and container types in signature order
    for param in params:
        name = param["name"]
        value = probe_input[name]
        if language != DEFAULT_LANGUAGE:
            problem_text = _compiled_type_error(param["type"], value, language)
            if problem_text is None:
                continue
            if not reveal_types:
                return False, f"That value is not valid for parameter '{name}'"
            return False, f"Parameter '{name}' {problem_text}"
        kind = normalize_primitive_type(param["type"])
        if kind is not None:
            if _matches_primitive(value, kind):
                continue
            if not reveal_types:
                return False, f"That value is not valid for parameter '{name}'"
            return False, f"Parameter '{name}' must be {_KIND_ARTICLES[kind]} {kind}"
        spec = normalize_container_type(param["type"])
        if spec is None or _matches_container(value, spec):
            continue
        if not reveal_types:
            return False, f"That value is not valid for parameter '{name}'"
        return False, f"Parameter '{name}' must be {_container_description(spec)}"

    return True, None
