"""Python: the original (and default) problem language.

Each function wraps behavior that used to be inlined at its call site, kept
byte-for-byte so Python problems behave exactly as before the registry.
"""

import json
import keyword
import re
from typing import Any

from .base import Language, SignatureForm, ValueType, register_language

_COMMENT_PREFIX = "#"

# Formerly inlined in SpecProblem.save(), ProblemValidationService and
# AdminProblemSerializer.create/update.
_FUNCTION_NAME_RE = re.compile(r"def\s+(\w+)\s*\(")


def _is_identifier(name: str) -> bool:
    return name.isidentifier()


def _render_signature(canonical_sig: str) -> str:
    return canonical_sig


def _defines_function(code: str, name: str) -> bool:
    return f"def {name}" in code


def _extract_function_name(code: str) -> str | None:
    match = _FUNCTION_NAME_RE.match(code)
    return match.group(1) if match else None


def _function_stub(name: str, comment: str) -> str:
    return f"def {name}(...):\n    {_COMMENT_PREFIX} {comment}"


def _split_functions(text: str) -> list[str]:
    # Split by "def " and reconstruct, skipping the text before the first one.
    return ["def " + part.strip() for part in text.split("def ")[1:]]


def _format_value(value: Any) -> str:
    # Formerly inlined in test_grading.format_function_call and
    # ActivityHandler._format_function_call: JSON for str, repr otherwise.
    return json.dumps(value) if isinstance(value, str) else repr(value)


def _syntax_precheck(code: str) -> str | None:
    try:
        compile(code, "<string>", "exec")
    except SyntaxError as e:
        return f"Syntax error: {e.msg} (line {e.lineno})"
    return None


# Python problems store the signature as written, so this is the canonical form.
_SIGNATURE_FORM = SignatureForm(
    header="def {name}({params}) -> {returns}:",
    params={kind: f"{{name}}: {kind.value}" for kind in ValueType},
    returns={kind: kind.value for kind in ValueType},
    type_labels={kind: kind.value for kind in ValueType},
    stub=f"{{signature}}\n    {_COMMENT_PREFIX} {{comment}}\n    pass",
    reserved_words=frozenset(keyword.kwlist),
)


PYTHON = register_language(
    Language(
        key="python",
        label="Python",
        fence="python",
        comment_prefix=_COMMENT_PREFIX,
        ace_mode="python",
        runner_key="python",
        is_identifier=_is_identifier,
        render_signature=_render_signature,
        defines_function=_defines_function,
        extract_function_name=_extract_function_name,
        function_stub=_function_stub,
        split_functions=_split_functions,
        syntax_precheck=_syntax_precheck,
        format_value=_format_value,
        value_types=tuple(ValueType),
        supports_suggested_trace=True,
        signature_form=_SIGNATURE_FORM,
    )
)
