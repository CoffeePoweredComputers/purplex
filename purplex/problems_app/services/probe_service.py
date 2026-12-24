"""
Probe Service for Probeable Code and Probeable Spec problems.

Handles:
- Oracle execution (running reference_solution with student-provided inputs)
- Probe count tracking in Redis
- Probe limit enforcement based on probe_mode (see ``probe_modes.py``)

Students see a probe as a question to the client, so the messages here do too.
"""

import json
import logging
import math
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

import redis

from purplex.utils.error_codes import ErrorCode
from purplex.utils.redis_client import get_rate_limit_client

from ..languages import DEFAULT_LANGUAGE, ValueType, language_for
from ..languages.literals import (
    C_ELEMENT_TYPE_NAMES,
    C_LITERALS,
    ELEMENT_TYPE,
    JAVA_LITERALS,
    JAVA_TYPE_NAMES,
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
from ..oracle_errors import CLIENT, oracle_error_fields
from ..probe_modes import (
    COOLDOWN,
    EXPLORE,
    TIMED,
    probe_mode_of,
    probe_rules_snapshot,
)
from ..repositories import TestCaseRepository

if TYPE_CHECKING:
    from django.contrib.auth.models import User

    from purplex.problems_app.models import ProbeableCodeProblem

logger = logging.getLogger(__name__)

# Redis key prefixes
PROBE_COUNT_PREFIX = "probe:count:"
SUBMISSION_COUNT_PREFIX = "probe:submissions:"
PROBE_HISTORY_PREFIX = "probe:history:"
PROBE_BUCKET_PREFIX = "probe:bucket:"

# What the client reports with a submission when the problem has the reminder:
# not shown; shown and submitted anyway; shown and turned back, then submitted.
REMINDER_OUTCOMES = ("not_shown", "accepted", "declined")

# TTL for probe data (7 days)
PROBE_DATA_TTL = 60 * 60 * 24 * 7

# Timed mode: a token bucket per student and problem. The hash holds how many
# probes are out (``spent``) and when the refill interval now running began
# (``since``, ms). Storing what is spent, not what is left, makes a missing key
# a full bucket and a changed cap or interval apply at once. Each call first
# returns the probes that came back since the last one, then adds ``delta``:
# 1 takes a probe (refused when none is left), -1 gives one back, 0 only reads.
# KEYS: bucket. ARGV: now (ms), cap, interval (ms), delta, ttl.
# Returns {taken (0 or 1), spent, ms until the next probe comes back (0: full)}.
_BUCKET_SCRIPT = """
local now, cap, interval = tonumber(ARGV[1]), tonumber(ARGV[2]), tonumber(ARGV[3])
local delta = tonumber(ARGV[4])
local spent = math.min(tonumber(redis.call('HGET', KEYS[1], 'spent') or '0'), cap)
local since = math.min(tonumber(redis.call('HGET', KEYS[1], 'since') or now), now)
local back = math.floor((now - since) / interval)
spent = math.max(spent - back, 0)
since = since + back * interval
local taken = 1
if delta == 1 and spent >= cap then
  taken = 0
elseif delta ~= 0 then
  if spent == 0 then since = now end
  spent = math.max(spent + delta, 0)
end
if delta ~= 0 then
  redis.call('HSET', KEYS[1], 'spent', spent, 'since', string.format('%.0f', since))
  redis.call('EXPIRE', KEYS[1], ARGV[5])
end
if spent == 0 then return {taken, 0, 0} end
return {taken, spent, since + interval - now}
"""

# Cooldown mode: take one probe if the budget allows it.
# KEYS: probe count, submission count.
# ARGV: initial budget, submissions per refill, probes per refill, ttl.
_COOLDOWN_TAKE_SCRIPT = """
local used = tonumber(redis.call('GET', KEYS[1]) or '0')
local submissions = tonumber(redis.call('GET', KEYS[2]) or '0')
local budget = tonumber(ARGV[1])
  + math.floor(submissions / tonumber(ARGV[2])) * tonumber(ARGV[3])
if used >= budget then return 0 end
redis.call('INCR', KEYS[1])
redis.call('EXPIRE', KEYS[1], ARGV[4])
return 1
"""

ORACLE_TIMEOUT_ERROR = "The client took too long on these inputs. Try smaller values."
ORACLE_MEMORY_ERROR = (
    "The client ran out of memory on these inputs. Try smaller values."
)
ORACLE_INPUT_TOO_LARGE_ERROR = "These inputs are too large."
ORACLE_BUSY_ERROR = "The client is busy right now. Try again in a moment."
ORACLE_UNAVAILABLE_ERROR = (
    "The client is temporarily unavailable. Try again in a moment."
)
# The reference solution itself does not compile. Never the compiler's text: it
# quotes the source, which is the answer to the problem.
ORACLE_COMPILE_ERROR = (
    "The client for this problem is not working. Please tell your instructor."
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
            Dict with success, result, error, is_default and probe_status
            fields; without an answer also code and error_params (see
            ``error_codes``). The default question (``is_default``) is never
            charged.
        """
        is_default = probe_input == cls.default_question(problem)
        # Take the probe before the oracle runs, so concurrent requests cannot
        # all pass a check that only one of them may; give it back if it fails.
        if not is_default and not cls._take_probe(problem, user_id):
            probe_status = cls.get_probe_status(problem, user_id)
            return {
                "success": False,
                "result": None,
                "error": probe_status["message"],
                "code": ErrorCode.NO_PROBES_LEFT,
                "error_params": {},
                "is_default": False,
                "probe_status": probe_status,
            }

        result = {"success": False}
        try:
            result = cls._execute_oracle(
                problem.reference_solution,
                problem.function_name,
                probe_input,
                demo=demo,
                language=language_for(problem).key,
                signature=getattr(problem, "function_signature", None),
            )
        finally:
            if not is_default and not result["success"]:
                cls._return_probe(problem, user_id)

        if result["success"]:
            cls._record_probe(problem, user_id, probe_input, result["result"])

        return {
            **result,
            "is_default": is_default,
            "probe_status": cls.get_probe_status(problem, user_id),
        }

    @classmethod
    def default_question(cls, problem: "ProbeableCodeProblem") -> dict[str, Any] | None:
        """The inputs the student's question box starts with.

        The author's ``default_probe``, else the inputs of the first sample
        test case that is not hidden. Only inputs, never an expected value.

        Returns:
            Parameter name to value in signature order, or None when there is
            no such question or it does not fit the signature.
        """
        names = [
            p["name"]
            for p in parse_function_signature(problem.function_signature or "")
        ]
        if not names:
            return None
        question = problem.default_probe
        if question is None:
            question = cls._sample_question(problem, names)
        if (
            not isinstance(question, dict)
            or check_probe_input(
                problem.function_signature,
                question,
                language=language_for(problem).key,
            )
            is not None
        ):
            return None
        return {name: question[name] for name in names}

    @staticmethod
    def _sample_question(
        problem: "ProbeableCodeProblem", names: list[str]
    ) -> dict[str, Any] | None:
        """The question when the author set none: the first visible sample test."""
        inputs = TestCaseRepository.get_first_visible_sample_inputs(problem)
        if inputs is None or len(inputs) != len(names):
            return None
        return dict(zip(names, inputs, strict=True))

    @classmethod
    def get_probe_status(
        cls, problem: "ProbeableCodeProblem", user_id: int
    ) -> dict[str, Any]:
        """What the student may ask now, without asking anything.

        Returns:
            ``mode``, ``remaining`` (None when unlimited), ``used``,
            ``can_probe`` and ``message`` in every mode, and the settings the
            mode uses. Timed mode adds ``seconds_to_next_probe`` (rounded up,
            None when every probe is available), cooldown mode
            ``submissions_to_next_refill`` (None while probes are left).
        """
        mode = probe_mode_of(problem)
        used = cls._get_count(PROBE_COUNT_PREFIX, problem.id, user_id)
        if mode == TIMED:
            return cls._timed_status(problem, user_id, used)
        if mode == COOLDOWN:
            return cls._cooldown_status(problem, user_id, used)
        return {
            "mode": EXPLORE,
            "remaining": None,  # Unlimited
            "used": used,
            "can_probe": True,
            "message": "Unlimited questions",
        }

    @classmethod
    def record_submission(cls, problem_id: int, user_id: int) -> None:
        """
        Record a code submission for cooldown tracking.

        Called after a user submits code (not probe queries).
        """
        key = cls._key(SUBMISSION_COUNT_PREFIX, problem_id, user_id)

        try:
            client = get_rate_limit_client()
            client.incr(key)
            client.expire(key, PROBE_DATA_TTL)
            logger.debug(
                f"Recorded submission for problem {problem_id}, user {user_id}"
            )
        except redis.RedisError as error:
            logger.error("Failed to record submission count: %s", error)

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
        key = cls._key(PROBE_HISTORY_PREFIX, problem_id, user_id)

        try:
            # Get most recent entries
            history_json = get_rate_limit_client().lrange(key, 0, limit - 1)
            history = []
            for entry_json in history_json:
                try:
                    history.append(json.loads(entry_json))
                except json.JSONDecodeError:
                    continue
            return history
        except redis.RedisError as error:
            logger.error("Failed to get probe history: %s", error)
            return []

    @classmethod
    def probes_since_last_submission(
        cls,
        problem: "ProbeableCodeProblem",
        user_id: int,
        *,
        count_default: bool = True,
    ) -> int:
        """Answered probes since the student's last submission, or ever.

        ``count_default=False`` leaves out the default question, which the
        student did not think up.

        Read from the ``probe.execute`` events, not Redis: the Redis counters
        expire, and "you have not asked anything" must not become wrong a week
        later.
        """
        from purplex.submissions.activity_event_repository import (
            ActivityEventRepository,
        )
        from purplex.submissions.repositories import SubmissionRepository

        return ActivityEventRepository.count_answered_probes(
            user_id=user_id,
            problem_id=problem.id,
            since=SubmissionRepository.last_submitted_at(user_id, problem.id),
            count_default=count_default,
        )

    @classmethod
    def reminder_due(cls, problem: "ProbeableCodeProblem", user_id: int) -> bool:
        """Whether the reminder is on and nothing was asked since the last submission.

        The page also skips it while no question is left. It decides that
        itself, because a timed refill brings questions back between requests.
        """
        return (
            problem.probe_first_reminder
            and cls.probes_since_last_submission(problem, user_id) == 0
        )

    @classmethod
    def submission_context(
        cls, problem: "ProbeableCodeProblem", user: "User", reminder: Any = None
    ) -> dict[str, Any]:
        """What to store with a submission about probing (``Submission.probe_context``).

        Call it before the submission row exists. The rules in force are the
        author's configuration and are always stored. How the student behaved
        is stored for research only, so only with BEHAVIORAL_TRACKING consent.

        Args:
            problem: The problem being submitted to.
            user: The student.
            reminder: What the client reports about the reminder; anything
                that is not one of ``REMINDER_OUTCOMES`` is stored as None.
        """
        from purplex.users_app.models import ConsentType
        from purplex.users_app.services.consent_service import ConsentService

        context = {"schema_version": 1, **probe_rules_snapshot(problem)}
        if ConsentService.has_active_consent(user, ConsentType.BEHAVIORAL_TRACKING):
            context["probes_since_last_submission"] = cls.probes_since_last_submission(
                problem, user.id, count_default=False
            )
            if problem.probe_first_reminder:
                context["reminder"] = (
                    reminder if reminder in REMINDER_OUTCOMES else None
                )
        return context

    # --- Private Methods ---

    @staticmethod
    def _now_ms() -> int:
        """The clock of the timed refill (tests replace it)."""
        return int(time.time() * 1000)

    @staticmethod
    def _key(prefix: str, problem_id: int, user_id: int) -> str:
        return f"{prefix}{problem_id}:{user_id}"

    @classmethod
    def _bucket(
        cls, problem: "ProbeableCodeProblem", user_id: int, delta: int
    ) -> tuple[bool, int, int]:
        """Run ``_BUCKET_SCRIPT``: whether a probe was taken, how many are out,
        and the ms until the next one comes back (0 when none is out).

        Redis unavailable: every probe counts as available, because a limit
        must not lock a student out.
        """
        try:
            taken, spent, wait_ms = get_rate_limit_client().eval(
                _BUCKET_SCRIPT,
                1,
                cls._key(PROBE_BUCKET_PREFIX, problem.id, user_id),
                cls._now_ms(),
                max(problem.max_probes, 1),
                max(problem.refill_seconds, 1) * 1000,
                delta,
                PROBE_DATA_TTL,
            )
        except redis.RedisError as error:
            logger.error("Probe bucket unavailable: %s", error)
            return True, 0, 0
        return bool(taken), int(spent), int(wait_ms)

    @classmethod
    def _timed_status(
        cls, problem: "ProbeableCodeProblem", user_id: int, used: int
    ) -> dict[str, Any]:
        _, spent, wait_ms = cls._bucket(problem, user_id, 0)
        cap = max(problem.max_probes, 1)
        remaining = cap - spent
        seconds = math.ceil(wait_ms / 1000) if spent else None
        return {
            "mode": TIMED,
            "remaining": remaining,
            "used": used,
            "max_probes": cap,
            "can_probe": remaining > 0,
            "refill_seconds": problem.refill_seconds,
            "seconds_to_next_probe": seconds,
            "message": (
                cls._remaining_message(remaining)
                if remaining
                else f"No questions left. The next one comes back in {seconds} s."
            ),
        }

    @classmethod
    def _cooldown_status(
        cls, problem: "ProbeableCodeProblem", user_id: int, used: int
    ) -> dict[str, Any]:
        submissions = cls._get_count(SUBMISSION_COUNT_PREFIX, problem.id, user_id)
        attempts = max(problem.cooldown_attempts, 1)
        refill = max(problem.cooldown_refill, 1)

        # Start with max_probes, add cooldown_refill for each completed cycle
        budget = problem.max_probes + (submissions // attempts) * refill
        remaining = max(0, budget - used)

        to_next = None
        message = cls._remaining_message(remaining)
        if not remaining:
            # More than one refill away when probes were made without a limit
            # before the author chose this mode.
            refills = (used - budget) // refill + 1
            to_next = refills * attempts - submissions % attempts
            times = "time" if to_next == 1 else "times"
            message = f"No questions left. Submit {to_next} more {times} to ask more."
        return {
            "mode": COOLDOWN,
            "remaining": remaining,
            "used": used,
            "max_probes": problem.max_probes,
            "can_probe": remaining > 0,
            "cooldown_attempts": attempts,
            "cooldown_refill": refill,
            "submissions_since_refill": submissions,
            "submissions_to_next_refill": to_next,
            "message": message,
        }

    @staticmethod
    def _remaining_message(remaining: int) -> str:
        return f"{remaining} question{'' if remaining == 1 else 's'} left"

    @classmethod
    def _take_probe(cls, problem: "ProbeableCodeProblem", user_id: int) -> bool:
        """Charge one probe, atomically. False when none is available now."""
        mode = probe_mode_of(problem)
        count_key = cls._key(PROBE_COUNT_PREFIX, problem.id, user_id)
        try:
            client = get_rate_limit_client()
            if mode == COOLDOWN:
                return bool(
                    client.eval(
                        _COOLDOWN_TAKE_SCRIPT,
                        2,
                        count_key,
                        cls._key(SUBMISSION_COUNT_PREFIX, problem.id, user_id),
                        problem.max_probes,
                        max(problem.cooldown_attempts, 1),
                        max(problem.cooldown_refill, 1),
                        PROBE_DATA_TTL,
                    )
                )
            if mode == TIMED and not cls._bucket(problem, user_id, 1)[0]:
                return False
            client.incr(count_key)
            client.expire(count_key, PROBE_DATA_TTL)
        except redis.RedisError as error:
            logger.error("Failed to count probe: %s", error)
        return True

    @classmethod
    def _return_probe(cls, problem: "ProbeableCodeProblem", user_id: int) -> None:
        """Give back a probe that got no answer."""
        if probe_mode_of(problem) == TIMED:
            cls._bucket(problem, user_id, -1)
        try:
            get_rate_limit_client().decr(
                cls._key(PROBE_COUNT_PREFIX, problem.id, user_id)
            )
        except redis.RedisError as error:
            logger.error("Failed to give back probe: %s", error)

    @classmethod
    def _execute_oracle(
        cls,
        reference_code: str,
        function_name: str,
        args: dict[str, Any],
        *,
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
            demo: Run in the demo pool (see OracleService).
            language: The problem's programming language key.
            signature: The problem's canonical signature; a compiled language
                needs it.

        Returns:
            Dict with 'success', 'result', 'error' keys, and for a failure
            'code' and 'error_params'.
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
        elif error_type == "SandboxError":
            message = ORACLE_UNAVAILABLE_ERROR
        elif error_type == "CompileError":
            message = ORACLE_COMPILE_ERROR
        elif error_type == "TypeError":
            # Usually wrong number/type of arguments
            message = f"Invalid arguments: {error}"
        else:
            message = error

        return {
            "success": False,
            "result": None,
            "error": message,
            **oracle_error_fields(CLIENT, error_type, error),
        }

    @classmethod
    def _get_count(cls, prefix: str, problem_id: int, user_id: int) -> int:
        """A student's counter for a problem; 0 when Redis is unavailable."""
        try:
            count = get_rate_limit_client().get(cls._key(prefix, problem_id, user_id))
        except redis.RedisError as error:
            logger.error("Failed to read %s counter: %s", prefix, error)
            return 0
        return int(count) if count else 0

    @classmethod
    def _record_probe(
        cls,
        problem: "ProbeableCodeProblem",
        user_id: int,
        probe_input: dict[str, Any],
        result: Any,
    ) -> None:
        """Keep an answered probe in the student's Redis history (last 100)."""
        history_key = cls._key(PROBE_HISTORY_PREFIX, problem.id, user_id)
        entry = json.dumps(
            {
                "input": probe_input,
                "output": cls._serialize_result(result),
                "timestamp": cls._get_timestamp(),
            }
        )
        try:
            client = get_rate_limit_client()
            client.lpush(history_key, entry)
            client.ltrim(history_key, 0, 99)
            client.expire(history_key, PROBE_DATA_TTL)
        except redis.RedisError as error:
            logger.error("Failed to record probe: %s", error)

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


@dataclass(frozen=True)
class ProbeInputProblem:
    """Why a probe input is refused: the English text, and what translates it."""

    message: str
    code: str
    params: dict[str, str]


def _compiled_type_name(kind: ValueType, language: str) -> str:
    """How ``language`` writes a portable type (``int[]``)."""
    if language == "java":
        return JAVA_TYPE_NAMES[kind]
    if kind in ELEMENT_TYPE:
        return f"{C_ELEMENT_TYPE_NAMES[ELEMENT_TYPE[kind]]}[]"
    return C_ELEMENT_TYPE_NAMES[kind]


def _compiled_type_error(
    name: str, type_hint: str, value: Any, language: str
) -> ProbeInputProblem | None:
    """Why ``value`` cannot be passed to a Java or C function, or None.

    Args:
        name: The parameter's name.
        type_hint: The parameter's canonical type hint.
        value: The JSON-decoded probe value.
        language: ``"java"`` or ``"c"``.

    Returns:
        The expected type when the shape is wrong, or what does not fit (a
        32-bit overflow, a NUL in a C string) when only the value is.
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
        return ProbeInputProblem(
            f"Parameter '{name}' must be {_COMPILED_DESCRIPTIONS[kind]}",
            ErrorCode.WRONG_TYPE,
            {"name": name, "type": _compiled_type_name(kind, language)},
        )
    try:
        render_literal(_COMPILED_LITERALS[language], kind, value)
    except LiteralError as error:
        return ProbeInputProblem(
            f"Parameter '{name}' is not valid: {error}",
            error.code or ErrorCode.INVALID_INPUT,
            {"name": name},
        )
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
    language: str = DEFAULT_LANGUAGE,
) -> tuple[bool, str | None]:
    """``check_probe_input`` as (is_valid, English error message)."""
    problem = check_probe_input(signature, probe_input, language=language)
    return (True, None) if problem is None else (False, problem.message)


def check_probe_input(
    signature: str,
    probe_input: dict[str, Any],
    *,
    language: str = DEFAULT_LANGUAGE,
) -> ProbeInputProblem | None:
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
        language: The problem's programming language key.

    Returns:
        The first problem found, or None.
    """
    for name, value in probe_input.items():
        if not _is_finite(value):
            return ProbeInputProblem(
                f"Parameter '{name}' must not be NaN or infinite",
                ErrorCode.INPUT_NOT_FINITE,
                {"name": name},
            )

    params = parse_function_signature(signature)

    if not params and language == DEFAULT_LANGUAGE:
        # Can't validate without signature info
        return None

    param_names = {p["name"] for p in params}
    input_names = set(probe_input.keys())

    # Check for missing required parameters
    missing = param_names - input_names
    if missing:
        names = ", ".join(missing)
        return ProbeInputProblem(
            f"Missing required parameters: {names}",
            ErrorCode.MISSING_PARAMETERS,
            {"names": names},
        )

    # Check for extra parameters
    extra = input_names - param_names
    if extra:
        names = ", ".join(extra)
        return ProbeInputProblem(
            f"Unknown parameters: {names}",
            ErrorCode.UNKNOWN_PARAMETERS,
            {"names": names},
        )

    # Check primitive and container types in signature order
    for param in params:
        name = param["name"]
        value = probe_input[name]
        if language != DEFAULT_LANGUAGE:
            problem = _compiled_type_error(name, param["type"], value, language)
            if problem is None:
                continue
            return problem
        kind = normalize_primitive_type(param["type"])
        if kind is not None:
            if _matches_primitive(value, kind):
                continue
            return ProbeInputProblem(
                f"Parameter '{name}' must be {_KIND_ARTICLES[kind]} {kind}",
                ErrorCode.WRONG_TYPE,
                {"name": name, "type": kind},
            )
        spec = normalize_container_type(param["type"])
        if spec is None or _matches_container(value, spec):
            continue
        return ProbeInputProblem(
            f"Parameter '{name}' must be {_container_description(spec)}",
            ErrorCode.WRONG_TYPE,
            {"name": name, "type": param["type"].split("=")[0].strip()},
        )

    return None
