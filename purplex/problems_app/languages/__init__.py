"""Programming language registry.

``base`` holds the ``Language`` type, the registry and the neutral
``ValueType`` enum; ``signature`` parses the canonical (Python ``def``)
signature string; each language has its own module that registers it.
Importing this package registers every language.
"""

from .base import (
    DEFAULT_LANGUAGE,
    LANGUAGE_CHOICES,
    LANGUAGES,
    PORTABLE_VALUE_TYPES,
    Language,
    RunMode,
    SandboxJob,
    ValueType,
    get_language,
    language_for,
    register_language,
)
from .python import PYTHON

__all__ = [
    "DEFAULT_LANGUAGE",
    "LANGUAGE_CHOICES",
    "LANGUAGES",
    "PORTABLE_VALUE_TYPES",
    "PYTHON",
    "Language",
    "RunMode",
    "SandboxJob",
    "ValueType",
    "get_language",
    "language_for",
    "register_language",
]
