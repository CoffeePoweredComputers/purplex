"""Language type, registry and lookup helpers.

Pure module (no Django models, no ORM). Each supported programming language is
a frozen ``Language`` entry, defined in its own module (``python.py``, ...) and added
with ``register_language``. Problems store the registry key in
``Problem.programming_language``.
"""

import enum
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Any

DEFAULT_LANGUAGE = "python"

# An oracle result over the size limit, in the words of the Python oracle
# (services/oracle_sandbox.py).
ORACLE_RESULT_TOO_LARGE = "Result is too large."


class ValueType(enum.Enum):
    """Language-neutral parameter and return types.

    The first eight members are the types every language supports: ``int``,
    ``float``, ``bool``, ``str`` and one-dimensional lists of those. The rest
    are Python-only shapes the signature parser already understands (bare or
    non-primitive lists, tuples, sets and dicts).
    """

    INT = "int"
    FLOAT = "float"
    BOOL = "bool"
    STR = "str"
    LIST_OF_INT = "list[int]"
    LIST_OF_FLOAT = "list[float]"
    LIST_OF_BOOL = "list[bool]"
    LIST_OF_STR = "list[str]"
    # Python-only
    LIST = "list"
    TUPLE = "tuple"
    SET = "set"
    DICT = "dict"


# Types every language supports: scalars and one-dimensional lists of them.
PORTABLE_VALUE_TYPES: tuple[ValueType, ...] = (
    ValueType.INT,
    ValueType.FLOAT,
    ValueType.BOOL,
    ValueType.STR,
    ValueType.LIST_OF_INT,
    ValueType.LIST_OF_FLOAT,
    ValueType.LIST_OF_BOOL,
    ValueType.LIST_OF_STR,
)


class RunMode(enum.Enum):
    """How the sandbox driver runs a compiled program.

    ``SINGLE``: one process runs every test and prints the framed result line
    itself (Java). ``PER_TEST``: one process per test, started with the test
    index as its last argument, writes that test's record to file descriptor
    3, so a crash costs only that test (C). ``CALL``: one process makes one
    ungraded call; it reads the arguments from standard input (see
    ``oracle_wire``) and writes its record to file descriptor 3 (the oracle
    harnesses of Java and C).
    """

    SINGLE = "single"
    PER_TEST = "per_test"
    CALL = "call"


@dataclass(frozen=True)
class SandboxJob:
    """What a compiled language's runner hands the sandbox for one run.

    Built from the submitted code and the test INPUTS only: expected outputs
    never reach a runner, so they cannot end up in the container. A job for
    ``RunMode.CALL`` holds no inputs either. Commands run
    inside the sandbox working directory, where the driver first writes
    ``student_source`` to ``student_file`` and ``harness_source`` to
    ``harness_file``. Timeouts are not part of the job; the service sets them.

    Attributes:
        student_file: File name (no directory) for the submitted code.
        student_source: The submitted code, possibly wrapped by the runner.
        harness_file: File name (no directory) for the generated harness.
        harness_source: Generated code that calls the function per test.
        compile_argv: Compile command, or None when nothing is compiled.
        run_argv: Command that runs the tests.
        mode: How ``run_argv`` is run (see ``RunMode``).
        address_space_limit: Address-space limit in bytes (RLIMIT_AS) for
            each process that runs ``run_argv``, or None for no limit.
    """

    student_file: str
    student_source: str
    harness_file: str
    harness_source: str
    compile_argv: tuple[str, ...] | None
    run_argv: tuple[str, ...]
    mode: RunMode
    address_space_limit: int | None = None


@dataclass(frozen=True)
class SignatureForm:
    """How a language writes a signature, as data the authoring form can use.

    Each language builds it from the tables and functions its
    ``render_signature`` uses. A template is plain text: a client replaces the
    named tokens in braces; any other brace is part of the code.

    Attributes:
        header: Template of a signature: ``{returns}``, ``{name}``, ``{params}``.
        params: Template of one parameter (``{name}``) by type; the rendered
            parameters are joined with ``", "``.
        returns: Return type by type. A type missing here cannot be returned.
        type_labels: Short name of each type, for a type picker.
        stub: Template of a starter function: ``{signature}``, ``{comment}``.
        reserved_words: Words that cannot name a function or parameter.
        no_params: What replaces ``{params}`` when there are none.
        returned_list_param: Parameter added last when a list is returned, or
            None.
    """

    header: str
    params: Mapping[ValueType, str]
    returns: Mapping[ValueType, str]
    type_labels: Mapping[ValueType, str]
    stub: str
    reserved_words: frozenset[str]
    no_params: str = ""
    returned_list_param: str | None = None


@dataclass(frozen=True)
class Language:
    """A programming language problems can be authored in.

    Attributes:
        key: Registry key stored on ``Problem.programming_language``.
        label: Human-readable name.
        fence: Markdown code-fence name used in LLM prompts.
        comment_prefix: Line-comment prefix.
        ace_mode: Ace editor mode name.
        runner_key: Key of the sandbox runner that executes this language.
        is_identifier: Whether ``name`` is a valid identifier in the language.
        render_signature: Render the canonical (Python ``def``) signature in
            this language.
        defines_function: Whether ``code`` defines a function called ``name``.
        extract_function_name: Name of the function that ``code`` starts by
            defining, or ``None`` when it does not start with a definition.
        function_stub: ``(name, comment)`` to a function header followed by an
            indented comment line, as shown to the LLM in prompts.
        split_functions: Fallback splitter that cuts unfenced LLM output into
            one string per function definition.
        syntax_precheck: Cheap host-side syntax check; returns an error message,
            or ``None`` when the code passes.
        format_value: One test value (an argument, or an expected or actual
            output, as decoded JSON) written the way this language writes it,
            for the ``name(arg, ...)`` call text shown with test results.
        value_types: Parameter and return types signatures may use.
        supports_suggested_trace: Whether the Suggested Trace hint applies.
        signature_stub: ``(signature, comment)`` to a function with the
            rendered signature as its header and ``comment`` as its body, as
            shown to the LLM in prompts. ``None`` (Python) keeps the original
            prompt, which shows ``function_stub`` and no signature.
        prompt_rules: Extra guidelines for LLM prompts that generate code in
            this language: the code shape its sandbox runner accepts.
        build_sandbox_job: Sandbox runner for a compiled language:
            ``(code, function_name, signature, all_inputs)`` to a
            ``SandboxJob``, where ``signature`` is the canonical ``def``
            string and ``all_inputs`` holds one argument list per test.
            ``None`` for Python, which the service runs itself, and for a
            language whose runner does not exist yet. Raises ``ValueError``
            when a test input does not fit the signature.
        explain_compile_error: Host-side rewrite of the compiler message
            shown to the student: ``(message, signature)`` to the message.
            ``None`` shows the compiler message unchanged.
        check_problem: Authoring-time check of a problem in this language:
            ``(signature, function_name, reference_solution, test_cases)``
            to a list of ``(field, message)`` errors, empty when the problem
            can run. ``test_cases`` are dicts with ``inputs`` and
            ``expected_output``. Applies the same rules the sandbox runner
            applies at run time. ``None`` adds no checks (Python).
        build_oracle_job: Call-mode runner for an oracle (the instructor's
            reference solution called with student-chosen arguments):
            ``(code, function_name, signature)`` to a ``RunMode.CALL``
            ``SandboxJob``. The job depends on nothing else, so its compiled
            program can be cached and reused for any arguments. Raises
            ``ValueError`` when the signature is unusable. ``None`` for
            Python, whose oracle is ``services/oracle_sandbox.py``.
        encode_oracle_args: The arguments of one such call as the text its
            harness reads: ``(signature, args)``, ``args`` by parameter name.
            Raises ``LiteralError`` with a message a student may see when
            they do not fit the signature. ``None`` exactly when
            ``build_oracle_job`` is.
        signature_form: ``render_signature`` and the starter function as data,
            for the authoring form. Every registered language sets it.
    """

    key: str
    label: str
    fence: str
    comment_prefix: str
    ace_mode: str
    runner_key: str
    is_identifier: Callable[[str], bool] = field(repr=False, compare=False)
    render_signature: Callable[[str], str] = field(repr=False, compare=False)
    defines_function: Callable[[str, str], bool] = field(repr=False, compare=False)
    extract_function_name: Callable[[str], str | None] = field(
        repr=False, compare=False
    )
    function_stub: Callable[[str, str], str] = field(repr=False, compare=False)
    split_functions: Callable[[str], list[str]] = field(repr=False, compare=False)
    syntax_precheck: Callable[[str], str | None] = field(repr=False, compare=False)
    format_value: Callable[[Any], str] = field(repr=False, compare=False)
    value_types: tuple[ValueType, ...] = PORTABLE_VALUE_TYPES
    supports_suggested_trace: bool = False
    signature_stub: Callable[[str, str], str] | None = field(
        default=None, repr=False, compare=False
    )
    prompt_rules: tuple[str, ...] = ()
    build_sandbox_job: Callable[[str, str, str, list[list]], SandboxJob] | None = field(
        default=None, repr=False, compare=False
    )
    explain_compile_error: Callable[..., str] | None = field(
        default=None, repr=False, compare=False
    )
    check_problem: (
        Callable[[str, str, str, list[dict]], list[tuple[str, str]]] | None
    ) = field(default=None, repr=False, compare=False)
    build_oracle_job: Callable[[str, str, str], SandboxJob] | None = field(
        default=None, repr=False, compare=False
    )
    encode_oracle_args: Callable[[str, dict[str, Any]], str] | None = field(
        default=None, repr=False, compare=False
    )
    signature_form: SignatureForm | None = field(
        default=None, repr=False, compare=False
    )


_REGISTRY: dict[str, Language] = {}

# Read-only view of the registry, keyed by ``Language.key``.
LANGUAGES: Mapping[str, Language] = MappingProxyType(_REGISTRY)

# Django field choices; filled by ``register_language`` in registration order.
LANGUAGE_CHOICES: list[tuple[str, str]] = []


def language_choices() -> list[tuple[str, str]]:
    """Choices for ``Problem.programming_language``, read when used.

    The model field takes this callable rather than the list, so migrations
    record a reference to it and registering a language needs no migration.
    """
    return list(LANGUAGE_CHOICES)


def register_language(language: Language) -> Language:
    """Add a language to the registry.

    Called once per language module at import time; the package
    ``__init__`` imports every language module.

    Args:
        language: The entry to register.

    Returns:
        The same ``language``, so modules can write ``X = register_language(...)``.

    Raises:
        ValueError: If a language with the same key is already registered.
    """
    if language.key in _REGISTRY:
        raise ValueError(f"Programming language {language.key!r} already registered")
    _REGISTRY[language.key] = language
    LANGUAGE_CHOICES.append((language.key, language.label))
    return language


def get_language(key: str) -> Language:
    """Return the registered language for ``key``.

    Args:
        key: Registry key, e.g. ``"python"``.

    Returns:
        The matching ``Language``.

    Raises:
        ValueError: If ``key`` is not a registered language.
    """
    try:
        return LANGUAGES[key]
    except (KeyError, TypeError):
        raise ValueError(
            f"Unknown programming language: {key!r}. "
            f"Registered languages: {list(LANGUAGES)}"
        ) from None


def language_for(problem: object) -> Language:
    """Return the language of a problem, or the default when none is in scope.

    Args:
        problem: A ``Problem`` (or ``None``). Objects without a string
            ``programming_language`` attribute get the default language.

    Returns:
        The problem's ``Language``.

    Raises:
        ValueError: If the problem names an unregistered language.
    """
    key = getattr(problem, "programming_language", None)
    return get_language(key if isinstance(key, str) else DEFAULT_LANGUAGE)


# Name of a canonical ``def`` signature.
_SIGNATURE_NAME_RE = re.compile(r"\s*def\s+([A-Za-z_]\w*)\s*\(")


def default_function_name(
    language: Language, signature: str | None, reference_solution: str | None
) -> str | None:
    """The function name to store for a problem whose author gave none.

    Python takes the name of the function the reference solution starts
    with, as it always has. Other languages take the signature's name: it is
    the name their checks validate and their harnesses call, while the
    reference solution may define helpers before (Java) or after (C) it.

    Args:
        language: The problem's language.
        signature: Canonical ``def`` signature, possibly empty.
        reference_solution: Reference solution source, possibly empty.

    Returns:
        The name, or ``None`` when none can be found.
    """
    if language.key != DEFAULT_LANGUAGE:
        match = _SIGNATURE_NAME_RE.match(signature or "")
        return match.group(1) if match else None
    if not reference_solution:
        return None
    return language.extract_function_name(reference_solution)
