"""Language type, registry and lookup helpers.

Pure module (no Django models, no ORM). Each supported programming language is
a frozen ``Language`` entry, defined in its own module (``python.py``) and added
with ``register_language``. Problems store the registry key in
``Problem.programming_language``.
"""

import enum
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from types import MappingProxyType

DEFAULT_LANGUAGE = "python"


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
        value_types: Parameter and return types signatures may use.
        supports_suggested_trace: Whether the Suggested Trace hint applies.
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
    value_types: tuple[ValueType, ...] = PORTABLE_VALUE_TYPES
    supports_suggested_trace: bool = False


_REGISTRY: dict[str, Language] = {}

# Read-only view of the registry, keyed by ``Language.key``.
LANGUAGES: Mapping[str, Language] = MappingProxyType(_REGISTRY)

# Django field choices; filled by ``register_language`` in registration order.
LANGUAGE_CHOICES: list[tuple[str, str]] = []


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
