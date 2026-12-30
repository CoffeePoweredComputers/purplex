"""Programming language registry.

``base`` holds the ``Language`` type, the registry and the neutral
``ValueType`` enum; ``signature`` parses the canonical (Python ``def``)
signature string; ``literals`` writes test inputs as typed source literals;
``oracle_wire`` writes one oracle call's arguments as run-time input;
each language has its own module that registers it. Importing this package
registers every language, in the order below.
"""

from .base import (
    DEFAULT_LANGUAGE,
    LANGUAGE_CHOICES,
    LANGUAGES,
    PORTABLE_VALUE_TYPES,
    Language,
    RunMode,
    SandboxJob,
    SignatureForm,
    ValueType,
    default_function_name,
    get_language,
    language_choices,
    language_for,
    register_language,
)

# Import order is registration order, which is the order languages are listed
# in; the default language comes first.
# isort: off
from .python import PYTHON
from .java import JAVA
from .c import C

# isort: on

__all__ = [
    "C",
    "DEFAULT_LANGUAGE",
    "JAVA",
    "LANGUAGE_CHOICES",
    "LANGUAGES",
    "PORTABLE_VALUE_TYPES",
    "PYTHON",
    "Language",
    "RunMode",
    "SandboxJob",
    "SignatureForm",
    "ValueType",
    "default_function_name",
    "get_language",
    "language_choices",
    "language_for",
    "register_language",
]
