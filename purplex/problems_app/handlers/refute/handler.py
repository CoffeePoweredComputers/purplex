"""
Refute (Counterexample) Handler.

Handles problems where students must find input that disproves a claim about a function.
Processing is synchronous - no Celery needed: one oracle call runs the function.
The claim predicate is a Python expression evaluated on the host over the returned
value, whatever language the function is written in.
"""

import ast
import json
import logging
import re
from typing import TYPE_CHECKING, Any

from ...languages import (
    DEFAULT_LANGUAGE,
    Language,
    ValueType,
    default_function_name,
    language_for,
)
from ...languages.literals import check_value
from ...languages.signature import parse_function_signature, value_type
from ...oracle_errors import FUNCTION, oracle_error_fields
from .. import register_handler
from ..authoring import (
    BASICS,
    COMPLETION_FIELDS,
    SYSTEM_FIELDS,
    Authoring,
    Tab,
    function_pane,
)
from ..base import (
    ActivityHandler,
    ProcessingResult,
    SubmissionOutcome,
    ValidationResult,
)
from . import outcome_cache

if TYPE_CHECKING:
    from purplex.problems_app.models import RefuteProblem
    from purplex.submissions.models import Submission

logger = logging.getLogger(__name__)


def _ensure_refute_problem(problem: Any) -> "RefuteProblem":
    """
    Ensure we have a RefuteProblem instance.

    This handles the case where we might receive a base Problem
    that needs to be cast to RefuteProblem.
    """
    from purplex.problems_app.models import RefuteProblem

    if isinstance(problem, RefuteProblem):
        return problem

    # If it's a base Problem, try to get the RefuteProblem
    if hasattr(problem, "refuteproblem"):
        return problem.refuteproblem

    raise TypeError(
        f"Expected RefuteProblem, got {type(problem).__name__}. "
        f"Problem slug: {getattr(problem, 'slug', 'unknown')}"
    )


# Function name of a signature, with or without the canonical ``def``.
_SIGNATURE_NAME_RE = re.compile(r"\s*(?:def\s+)?(\w+)\s*\(")


def _defined_names(code: str) -> set[str]:
    """Names a Python module binds with ``def``, ``class`` or an assignment.

    Empty when the code does not parse.
    """
    try:
        pending: list[ast.AST] = list(ast.parse(code).body)
    except (SyntaxError, ValueError):
        return set()
    names = set()
    while pending:
        node = pending.pop()
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.Name) and isinstance(node.ctx, ast.Store):
            names.add(node.id)
        elif not isinstance(node, (ast.Lambda, ast.comprehension)):
            pending.extend(ast.iter_child_nodes(node))
    return names


def reference_function_name(refute: "RefuteProblem") -> str:
    """Name of the reference function of a stored problem (see ``function_to_call``)."""
    return function_to_call(
        language_for(refute), refute.function_signature, refute.reference_solution
    )


def function_to_call(language: Language, signature: str, reference: str) -> str:
    """Name of the reference function to call.

    Java and C take the canonical signature's name. A Python signature may
    leave out ``def``. Refute used to call ``f`` for every signature written
    with ``def``, so a problem whose solution binds ``f`` and not the
    signature's name still runs ``f``.
    """
    if language.key != DEFAULT_LANGUAGE:
        return default_function_name(language, signature, reference) or "f"
    match = _SIGNATURE_NAME_RE.match(signature)
    name = match.group(1) if match else "f"
    defined = _defined_names(reference)
    return "f" if name not in defined and "f" in defined else name


def _parse_args(raw_input: str) -> Any:
    """Decode a submitted counterexample.

    Raises:
        ValueError: Not JSON. NaN and Infinity are not, although Python's
            parser takes them; ``/test-counterexample/`` refuses them too.
    """

    def refuse(constant: str) -> None:
        raise ValueError(f"{constant} is not a JSON value")

    return json.loads(raw_input.strip(), parse_constant=refuse)


def _safe_execute(
    code: str,
    function_name: str,
    args: dict[str, Any],
    *,
    demo: bool = False,
    language: str = DEFAULT_LANGUAGE,
    signature: str | None = None,
) -> dict[str, Any]:
    """
    Execute function code safely with provided arguments.

    Runs isolated and resource-limited (see OracleService) so a slow or
    memory-hungry function cannot stall the web worker.

    Args:
        code: The function code to execute
        function_name: Name of the function to call
        args: Arguments to pass to the function
        demo: An anonymous demo visitor's run: it uses the oracle's separate
            demo pool, never the slots students use.
        language: The problem's programming language key.
        signature: The problem's canonical signature; a compiled language
            needs it.

    Returns:
        Dict with 'success', 'result', 'error' keys.
    """
    # Imported here: the services package imports the handler registry.
    from purplex.problems_app.services.oracle_service import OracleService

    outcome = OracleService.call(
        code,
        function_name,
        args,
        language=language,
        signature=signature,
        demo=demo,
    )
    if outcome["ok"]:
        return {"success": True, "result": outcome["result"], "error": None}

    error_type = outcome.get("error_type")
    if error_type == "FunctionNotFound":
        error = f"Function '{function_name}' not defined in code"
    elif error_type == "Timeout":
        error = "The function took too long on these inputs. Try smaller values."
    elif error_type == "MemoryError":
        error = "The function ran out of memory on these inputs. Try smaller values."
    elif error_type == "InputTooLarge":
        error = "These inputs are too large."
    elif error_type == "Busy":
        error = "The checker is busy right now. Try again in a moment."
    elif error_type == "SandboxError":
        error = "The checker is temporarily unavailable. Try again in a moment."
    elif error_type == "CompileError":
        # Never the compiler's text: a fixed message, as for probes.
        error = (
            "The function for this problem is not working. Please tell your instructor."
        )
    else:
        error = outcome.get("error", "")
    return {
        "success": False,
        "result": None,
        "error": error,
        "error_type": error_type,
    }


# "list[int]" also contains "int": placeholders test for these first.
_ARRAY_TYPES = frozenset(
    {
        ValueType.LIST_OF_INT,
        ValueType.LIST_OF_FLOAT,
        ValueType.LIST_OF_BOOL,
        ValueType.LIST_OF_STR,
    }
)

# Restricted builtins a claim predicate may use.
PREDICATE_BUILTINS: dict[str, Any] = {
    "abs": abs,
    "all": all,
    "any": any,
    "bool": bool,
    "len": len,
    "max": max,
    "min": min,
    "sorted": sorted,
    "sum": sum,
    "isinstance": isinstance,
    "int": int,
    "float": float,
    "str": str,
    "list": list,
    "dict": dict,
    "set": set,
    "tuple": tuple,
    "True": True,
    "False": False,
    "None": None,
}

# Attributes a claim predicate may read: the public methods of the values it is
# about. Anything else leads out of the restricted builtins: dunders do, and so
# do a generator's gi_frame and the format methods, whose fields read attributes.
PREDICATE_ATTRIBUTES: frozenset[str] = frozenset(
    name
    for value_class in (bool, int, float, str, list, dict, set, tuple)
    for name in dir(value_class)
    if not name.startswith("_")
) - {"format", "format_map"}


def received_args(
    language: Language, signature: str, args: dict[str, Any]
) -> dict[str, Any]:
    """The arguments as the function received them, to check a claim over.

    A Java or C function gets its arguments converted to their declared
    types: the JSON integer 1152921504606847000 is the double 2**60 to the
    function, and Python would find the two unequal.
    """
    if language.key == DEFAULT_LANGUAGE:
        return args
    return {
        param["name"]: check_value(value_type(param["type"]), args[param["name"]])
        for param in parse_function_signature(signature)
    }


def claim_holds(predicate: str, args: dict[str, Any], result: Any) -> bool:
    """Whether a claim predicate is true for one call of the function.

    Args:
        predicate: Python expression that is true when the claim holds.
        args: The call's arguments by parameter name (see ``received_args``).
        result: What the function returned.

    Raises:
        Exception: Whatever evaluating the predicate raises.
    """
    # "result" is set last so it always means the function's return value:
    # student-supplied keys can never override it (issue #213). If the
    # function has a real parameter named "result", the predicate still sees
    # the return value under that name, not the argument. All names are
    # globals: a generator or comprehension in the predicate cannot see
    # eval's locals.
    context = {
        **args,
        "result": result,
        "__builtins__": dict(PREDICATE_BUILTINS),
    }
    # nosec B307: eval used with restricted builtins (no file/network access)
    return bool(eval(predicate, context))  # nosec B307


def json_result(result: Any) -> Any:
    """A returned value as JSON can carry it: tuples as lists, sets as text."""
    if result is None or isinstance(result, (bool, int, float, str)):
        return result
    if isinstance(result, (list, tuple)):
        return [json_result(item) for item in result]
    if isinstance(result, dict):
        return {str(k): json_result(v) for k, v in result.items()}
    return str(result)


# Outcomes that say nothing about the counterexample: the checker failed, the
# problem's own function does not compile, or the inputs never reached it.
UNGRADED_ERROR_TYPES = frozenset(
    {"SandboxError", "Busy", "CompileError", "InvalidInput"}
)


@register_handler("refute")
class RefuteHandler(ActivityHandler):
    """Handler for Refute (Counterexample) problems."""

    SUPPORTED_LANGUAGES = ("python", "java", "c")

    AUTHORING = Authoring(
        pane=function_pane(
            width=520,
            foot="claim_check",
            signature_fields=("function_signature",),
        ),
        tabs=(
            BASICS,
            Tab(
                "claim",
                needs=("signature", "reference"),
                fields=("claim_text", "claim_predicate", "expected_counterexample"),
                required=("claim_text", "claim_predicate"),
            ),
        ),
        checks=("claim_can_fail",),
        not_authored={
            **SYSTEM_FIELDS,
            **COMPLETION_FIELDS,
            "question_text": "filled in from the claim by the server",
            "grading_mode": "nothing reads it; the claim check grades",
        },
    )

    @property
    def type_name(self) -> str:
        return "refute"

    # --- Input Validation ---

    def validate_input(
        self, raw_input: str, problem: "RefuteProblem"
    ) -> ValidationResult:
        """
        Validate student's counterexample input.

        Input should be valid JSON representing function arguments.
        Example: {"x": -5} or {"x": 0, "y": "test"}
        """
        refute = _ensure_refute_problem(problem)
        text = raw_input.strip()

        if not text:
            return ValidationResult(
                is_valid=False, error="Please provide input values for the function"
            )

        # Parse as JSON
        try:
            args = _parse_args(text)
        except ValueError as e:
            return ValidationResult(is_valid=False, error=f"Invalid JSON format: {e}")

        if not isinstance(args, dict):
            return ValidationResult(
                is_valid=False, error='Input must be a JSON object (e.g., {"x": -5})'
            )

        # Get expected parameter names
        params = parse_function_signature(refute.function_signature)
        expected_names = {p["name"] for p in params}

        # Check if all required parameters are provided
        provided_names = set(args.keys())
        missing = expected_names - provided_names
        if missing:
            return ValidationResult(
                is_valid=False,
                error=f"Missing parameter(s): {', '.join(sorted(missing))}",
            )

        # Reject names that are not parameters of the function. An extra key
        # would otherwise reach the claim predicate's namespace, where it could
        # shadow a name the predicate relies on (issue #213).
        unknown = provided_names - expected_names
        if unknown:
            return ValidationResult(
                is_valid=False,
                error=f"Unknown parameter(s): {', '.join(sorted(unknown))}",
            )

        # The same value check as POST .../test-counterexample/, so an input
        # is graded only if it can also be tested (issue #163). Imported here:
        # the services package imports the handler registry.
        from purplex.problems_app.services.probe_service import validate_probe_input

        is_valid, error = validate_probe_input(
            refute.function_signature, args, language=language_for(refute).key
        )
        return ValidationResult(is_valid=is_valid, error=error)

    # --- Submission Processing ---

    @staticmethod
    def _run_reference(
        refute: "RefuteProblem", args: dict[str, Any], *, demo: bool = False
    ) -> dict[str, Any]:
        """Call the problem's function with the student's arguments."""
        return _safe_execute(
            refute.reference_solution,
            reference_function_name(refute),
            args,
            demo=demo,
            language=language_for(refute).key,
            signature=refute.function_signature,
        )

    def process_submission(
        self, submission: "Submission", raw_input: str, problem: "RefuteProblem"
    ) -> ProcessingResult:
        """
        Process refute submission.

        Execute the reference code with student's input and check if claim fails.
        """
        refute = _ensure_refute_problem(problem)

        # Parse input
        args = _parse_args(raw_input)

        exec_result = self._run_reference(refute, args)

        # Check if execution failed
        if not exec_result["success"]:
            return ProcessingResult(
                success=True,  # Submission processed, but execution failed
                processed_code=raw_input,
                type_specific_data={
                    "input_args": args,
                    "execution_success": False,
                    "execution_error": exec_result["error"],
                    "claim_disproven": False,
                    "result_value": None,
                },
            )

        result_value = exec_result["result"]

        # Determine if the claim is disproven using predicate or legacy pattern matching
        claim_disproven = self._claim_disproven(refute, args, result_value)

        return ProcessingResult(
            success=True,
            processed_code=raw_input,
            type_specific_data={
                "input_args": args,
                "execution_success": True,
                "execution_error": None,
                "claim_disproven": claim_disproven,
                "result_value": json_result(result_value),
            },
        )

    def _claim_disproven(
        self, refute: "RefuteProblem", args: dict[str, Any], result: Any
    ) -> bool:
        """Whether calling the function with ``args`` disproves the claim."""
        args = received_args(language_for(refute), refute.function_signature, args)
        return self._evaluate_claim(
            claim_predicate=getattr(refute, "claim_predicate", ""),
            claim_text=refute.claim_text,
            result=result,
            input_args=args,
        )

    def _evaluate_claim(
        self, claim_predicate: str, claim_text: str, result: Any, input_args: dict
    ) -> bool:
        """
        Evaluate if the result disproves the claim using the predicate.

        Args:
            claim_predicate: Python expression that's True when claim holds (e.g., 'result > 0')
            claim_text: Human-readable claim text (fallback for legacy pattern matching)
            result: The actual result from executing the function
            input_args: The input arguments provided by the student

        Returns:
            True if the claim is disproven (student found a valid counterexample)
        """
        # If a predicate is provided, use it
        if claim_predicate and claim_predicate.strip():
            try:
                return not claim_holds(claim_predicate, input_args, result)
            except Exception:
                logger.exception(
                    "Predicate evaluation failed for '%s'. "
                    "Falling back to legacy pattern matching.",
                    claim_predicate,
                )
                return self._legacy_evaluate_claim(claim_text, result)

        # No predicate set — fall back to legacy pattern matching
        logger.info(
            "No claim_predicate set for claim '%s'; using legacy pattern matching. "
            "Set claim_predicate on the RefuteProblem for reliable evaluation.",
            claim_text,
        )
        return self._legacy_evaluate_claim(claim_text, result)

    def _legacy_evaluate_claim(self, claim_text: str, result: Any) -> bool:
        """
        Legacy evaluation using pattern matching on claim text.

        This is a simplified implementation that checks for common claim patterns.
        Deprecated: Use claim_predicate field instead.
        """
        claim_lower = claim_text.lower()

        # Check for "always returns positive" claims
        if "positive" in claim_lower and "always" in claim_lower:
            if isinstance(result, (int, float)):
                return result <= 0  # Disproven if non-positive
            logger.warning(
                "Claim '%s' matched 'always positive' but result is %s, not numeric. "
                "Cannot evaluate; returning False.",
                claim_text,
                type(result).__name__,
            )
            return False

        # Check for "always returns negative" claims
        if "negative" in claim_lower and "always" in claim_lower:
            if isinstance(result, (int, float)):
                return result >= 0  # Disproven if non-negative
            logger.warning(
                "Claim '%s' matched 'always negative' but result is %s, not numeric. "
                "Cannot evaluate; returning False.",
                claim_text,
                type(result).__name__,
            )
            return False

        # Check for "always returns True" claims
        if "true" in claim_lower and "always" in claim_lower:
            return result is not True

        # Check for "always returns False" claims
        if "false" in claim_lower and "always" in claim_lower:
            return result is not False

        # Check for "never returns None" claims
        if "never" in claim_lower and "none" in claim_lower:
            return result is None

        # Check for "always greater than" claims
        gt_match = re.search(
            r"always\s+(?:returns?\s+)?(?:a\s+value\s+)?greater\s+than\s+(-?\d+)",
            claim_lower,
        )
        if gt_match:
            threshold = int(gt_match.group(1))
            if isinstance(result, (int, float)):
                return result <= threshold
            logger.warning(
                "Claim '%s' matched 'always greater than %s' but result is %s, not numeric. "
                "Cannot evaluate; returning False.",
                claim_text,
                threshold,
                type(result).__name__,
            )
            return False

        # Check for "always less than" claims
        lt_match = re.search(
            r"always\s+(?:returns?\s+)?(?:a\s+value\s+)?less\s+than\s+(-?\d+)",
            claim_lower,
        )
        if lt_match:
            threshold = int(lt_match.group(1))
            if isinstance(result, (int, float)):
                return result >= threshold
            logger.warning(
                "Claim '%s' matched 'always less than %s' but result is %s, not numeric. "
                "Cannot evaluate; returning False.",
                claim_text,
                threshold,
                type(result).__name__,
            )
            return False

        # Default: can't determine, mark as not disproven
        logger.warning(
            "Unrecognized claim pattern: '%s'. Result was: %r. "
            "Add a claim_predicate to this RefuteProblem for reliable evaluation.",
            claim_text,
            result,
        )
        return False

    # --- Grading ---

    def calculate_grade(self, submission: "Submission") -> str:
        """
        Calculate grade for refute submission.

        Binary grading: complete if counterexample found, incomplete otherwise.
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    def is_correct(self, submission: "Submission") -> bool:
        """Check if refute submission found a valid counterexample."""
        return submission.passed_all_tests

    # --- Completion Evaluation ---

    def evaluate_completion(
        self, submission: "Submission", problem: "RefuteProblem"
    ) -> str:
        """
        Evaluate completion status for progress tracking.

        For Refute: Just check if counterexample was found.
        """
        if submission.passed_all_tests:
            return "complete"
        return "incomplete"

    # --- Data Extraction ---

    def extract_variations(self, submission: "Submission") -> list[str]:
        """Extract variations from refute submission (returns single input)."""
        return [submission.raw_input] if submission.raw_input else []

    def extract_test_results(
        self,
        submission: "Submission",
        problem: "RefuteProblem",
        *,
        show_hidden: bool = False,
    ) -> list[dict[str, Any]]:
        """Extract test results for refute (single result)."""
        # Parse type-specific data if available
        try:
            if (
                hasattr(submission, "type_specific_data")
                and submission.type_specific_data
            ):
                data = submission.type_specific_data
            else:
                data = {}
        except (json.JSONDecodeError, AttributeError):
            data = {}

        return [
            {
                "isSuccessful": submission.passed_all_tests,
                "input_args": data.get("input_args", {}),
                "result_value": data.get("result_value"),
                "claim_disproven": data.get("claim_disproven", False),
                "execution_error": data.get("execution_error"),
            }
        ]

    def count_variations(self, submission: "Submission") -> int:
        """Refute has exactly 1 variation (the input provided)."""
        return 1

    def count_passing_variations(self, submission: "Submission") -> int:
        """Refute has 1 passing if counterexample found, 0 otherwise."""
        return 1 if submission.passed_all_tests else 0

    # --- API Configuration ---

    def get_problem_config(self, problem: "RefuteProblem") -> dict[str, Any]:
        """Return configuration for frontend rendering of Refute problems."""
        refute = _ensure_refute_problem(problem)

        # Parse parameters from signature
        params = parse_function_signature(refute.function_signature)

        return {
            "display": {
                "show_reference_code": True,
                "code_read_only": True,
                "show_function_signature": True,
                "show_claim": True,
                "section_label": "Find a counterexample",
                # Include claim and function info for frontend rendering
                "claim_text": refute.claim_text,
                "function_signature": refute.function_signature,
                "function_name": reference_function_name(refute),
            },
            "input": {
                "type": "json",
                "label": "Enter function arguments as JSON",
                "placeholder": self._generate_placeholder(params),
                "parameters": params,
            },
            # A known counterexample is a note for the author, not a hint
            "hints": {"available": [], "enabled": False},
            "feedback": {
                "show_variations": False,
                "show_segmentation": False,
                "show_test_results": True,
                "show_execution_result": True,
            },
        }

    def _generate_placeholder(self, params: list[dict[str, str]]) -> str:
        """Generate a placeholder example for the input field."""
        if not params:
            return "{}"

        examples = []
        for param in params:
            name = param["name"]
            type_hint = param["type"].lower()

            if value_type(param["type"]) in _ARRAY_TYPES:
                examples.append(f'"{name}": []')
            elif "int" in type_hint:
                examples.append(f'"{name}": 0')
            elif "float" in type_hint:
                examples.append(f'"{name}": 0.0')
            elif "str" in type_hint:
                examples.append(f'"{name}": ""')
            elif "bool" in type_hint:
                examples.append(f'"{name}": true')
            elif "list" in type_hint:
                examples.append(f'"{name}": []')
            elif "dict" in type_hint:
                examples.append(f'"{name}": {{}}')
            else:
                examples.append(f'"{name}": null')

        return "{" + ", ".join(examples) + "}"

    def serialize_result(
        self, submission: "Submission", *, show_hidden: bool = False
    ) -> dict[str, Any]:
        """Serialize refute submission result for API response."""
        refute = _ensure_refute_problem(submission.problem)

        # Parse type-specific data
        try:
            if (
                hasattr(submission, "type_specific_data")
                and submission.type_specific_data
            ):
                data = submission.type_specific_data
            else:
                data = {}
        except (json.JSONDecodeError, AttributeError):
            data = {}

        return {
            "input_args": data.get("input_args", {}),
            "result_value": data.get("result_value"),
            "claim_disproven": data.get("claim_disproven", False),
            "execution_success": data.get("execution_success", False),
            "execution_error": data.get("execution_error"),
            "claim_text": refute.claim_text,
            "function_signature": refute.function_signature,
        }

    def _outcome_fields(
        self,
        refute: "RefuteProblem",
        args: dict[str, Any],
        exec_result: dict[str, Any],
        claim_disproven: bool,
    ) -> dict[str, Any]:
        """What the student is told about one counterexample they submitted."""
        ran = exec_result["success"]
        failure = {}
        if not ran:
            fields = oracle_error_fields(
                FUNCTION, exec_result.get("error_type"), exec_result["error"]
            )
            failure = {
                "execution_error_code": fields["code"],
                "execution_error_params": fields["error_params"],
            }
        return {
            "input_args": args,
            "result_value": (json_result(exec_result["result"]) if ran else None),
            "claim_disproven": claim_disproven,
            "execution_success": ran,
            "execution_error": None if ran else exec_result["error"],
            **failure,
            "claim_text": refute.claim_text,
            "function_signature": refute.function_signature,
        }

    def rebuild_result_fields(
        self, submission: "Submission", *, may_run: bool = True
    ) -> dict[str, Any] | None:
        """What ``submit`` told the student, kept in a cache since then.

        When it is no longer there, the submitted input is run again (unless
        ``may_run`` is false) to get the returned value, which is not stored.
        None when there is nothing consistent to show: the run failed, or it
        disagrees with the verdict the submission was graded with (the problem
        was edited since). That is remembered for a few minutes, so reloading
        does not run it each time, unless the sandbox was at fault.
        """
        cached = outcome_cache.load(submission.submission_id)
        if cached is not None:
            return cached or None
        if not may_run:
            return None
        refute = _ensure_refute_problem(submission.problem)
        try:
            args = _parse_args(submission.raw_input)
        except ValueError:
            return None
        exec_result = self._run_reference(refute, args)
        if not exec_result["success"]:
            if exec_result.get("error_type") not in ("Busy", "SandboxError"):
                outcome_cache.store_no_outcome(submission.submission_id)
            return None
        disproven = self._claim_disproven(refute, args, exec_result["result"])
        if disproven != submission.is_correct:
            outcome_cache.store_no_outcome(submission.submission_id)
            return None
        fields = self._outcome_fields(refute, args, exec_result, disproven)
        outcome_cache.store(submission.submission_id, fields)
        return fields

    def test_counterexample(
        self,
        problem: "RefuteProblem",
        input_args: dict[str, Any],
        *,
        demo: bool = False,
    ) -> dict[str, Any]:
        """
        Test if input values disprove the claim (for interactive frontend).

        This is a lightweight probe-like operation for the student UI.
        Unlike full submission, this doesn't create a Submission record.

        Args:
            problem: The RefuteProblem instance
            input_args: Dictionary of input parameter values
            demo: An anonymous demo visitor's test: runs in the demo pool.

        Returns:
            Dict with result, claim_disproven, and error fields
        """
        refute = _ensure_refute_problem(problem)

        exec_result = self._run_reference(refute, input_args, demo=demo)

        if not exec_result["success"]:
            return {
                "success": False,
                "result": None,
                "claim_disproven": False,
                "error": exec_result["error"],
                **oracle_error_fields(
                    FUNCTION, exec_result.get("error_type"), exec_result["error"]
                ),
            }

        result_value = exec_result["result"]

        # Evaluate if claim is disproven
        claim_disproven = self._claim_disproven(refute, input_args, result_value)

        return {
            "success": True,
            "result": json_result(result_value),
            "claim_disproven": claim_disproven,
            "error": None,
        }

    def get_admin_config(self) -> dict[str, Any]:
        """Return admin UI configuration for Refute problems."""
        return {
            "hidden_sections": ["mcq_options", "segmentation"],
            "required_fields": [
                "title",
                "question_text",
                "claim_text",
                "claim_predicate",
                "reference_solution",
                "function_signature",
            ],
            "optional_fields": ["tags", "categories", "expected_counterexample"],
            "type_specific_section": "refute_config",
            "supports": {
                "hints": True,
                "segmentation": False,
                "test_cases": False,
            },
        }

    # --- Submission Execution ---

    def submit(
        self,
        submission: "Submission",
        raw_input: str,
        problem: "RefuteProblem",
        context: dict[str, Any],
    ) -> SubmissionOutcome:
        """
        Execute refute submission synchronously.

        No Celery needed - the function runs once, in the oracle's sandbox.
        An embed visitor's submission (``context["demo"]``) runs in the
        oracle's demo pool, never in the slots students use.
        """
        refute = _ensure_refute_problem(problem)

        # Parse input
        try:
            args = _parse_args(raw_input)
        except ValueError as e:
            return SubmissionOutcome(
                complete=True, submission=submission, error=f"Invalid JSON input: {e}"
            )

        exec_result = self._run_reference(refute, args, demo=bool(context.get("demo")))

        # Nothing was learned about the counterexample, so do not grade or
        # persist the attempt.
        if exec_result.get("error_type") in UNGRADED_ERROR_TYPES:
            return SubmissionOutcome(
                complete=True, submission=submission, error=exec_result["error"]
            )

        # Determine if claim is disproven using predicate or legacy pattern matching
        if exec_result["success"]:
            claim_disproven = self._claim_disproven(refute, args, exec_result["result"])
        else:
            claim_disproven = False

        is_correct = claim_disproven
        score = 100 if is_correct else 0

        # Update submission
        submission.processed_code = raw_input
        submission.score = score
        submission.passed_all_tests = is_correct
        submission.is_correct = is_correct
        submission.completion_status = "complete" if is_correct else "incomplete"
        submission.execution_status = "completed"
        submission.save()

        # Update progress
        from purplex.problems_app.services.progress_service import ProgressService

        ProgressService.process_submission(submission)

        logger.info(
            f"Refute submission {submission.submission_id}: "
            f"args={args}, result={exec_result.get('result')}, disproven={claim_disproven}, score={score}"
        )

        outcome_fields = self._outcome_fields(
            refute, args, exec_result, claim_disproven
        )
        outcome_cache.store(submission.submission_id, outcome_fields)

        # Build result data
        result_data = {
            "submission_id": str(submission.submission_id),
            "problem_type": "refute",
            "score": score,
            "is_correct": is_correct,
            "completion_status": submission.completion_status,
            "problem_slug": problem.slug,
            "user_input": raw_input,
            **outcome_fields,
            "result": self.serialize_result(submission),
        }

        return SubmissionOutcome(
            complete=True, submission=submission, result_data=result_data
        )
