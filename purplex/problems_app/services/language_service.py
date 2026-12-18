"""Programming language metadata for the frontend.

Serves the language registry and each problem type's supported languages, so
the client reads them from the API instead of keeping its own table.
"""

from typing import Any

from ..handlers import get_handler, get_registered_types
from ..languages import DEFAULT_LANGUAGE, LANGUAGES, Language


class LanguageService:
    """Read-only access to programming language metadata."""

    @staticmethod
    def _serialize_language(language: Language) -> dict[str, Any]:
        return {
            "key": language.key,
            "label": language.label,
            "ace_mode": language.ace_mode,
            "comment_prefix": language.comment_prefix,
            "signature_types": [t.value for t in language.value_types],
            "features": {
                "suggested_trace": language.supports_suggested_trace,
            },
        }

    @classmethod
    def get_language_metadata(cls) -> dict[str, Any]:
        """Return every registered language and each problem type's support.

        Returns:
            Dict with ``languages`` (one entry per registered language, in
            registration order), ``problem_types`` (problem type to the list of
            language keys its handler supports) and ``default`` (the default
            language key).
        """
        return {
            "languages": [cls._serialize_language(lang) for lang in LANGUAGES.values()],
            "problem_types": {
                problem_type: list(get_handler(problem_type).SUPPORTED_LANGUAGES)
                for problem_type in get_registered_types()
            },
            "default": DEFAULT_LANGUAGE,
        }
