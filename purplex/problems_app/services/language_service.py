"""Programming language metadata for the frontend.

Serves the language registry and each problem type's supported languages, so
the client reads them from the API instead of keeping its own table. Only the
languages enabled by ``settings.ENABLED_PROGRAMMING_LANGUAGES`` are served.
"""

from typing import Any

from django.conf import settings

from ..handlers import get_handler, get_registered_types
from ..languages import DEFAULT_LANGUAGE, LANGUAGES, Language


class LanguageService:
    """Read-only access to programming language metadata."""

    @staticmethod
    def enabled_language_keys() -> list[str]:
        """Registered languages that instructors may choose, in registry order.

        Reads ``settings.ENABLED_PROGRAMMING_LANGUAGES``. The default language
        is always enabled; keys that are not registered are ignored.

        Returns:
            Language keys, the default language first.
        """
        configured = set(getattr(settings, "ENABLED_PROGRAMMING_LANGUAGES", ()))
        configured.add(DEFAULT_LANGUAGE)
        return [key for key in LANGUAGES if key in configured]

    @classmethod
    def is_enabled(cls, key: str) -> bool:
        """Whether instructors may choose the language ``key``."""
        return key in cls.enabled_language_keys()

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
        """Return the enabled languages and each problem type's support.

        Returns:
            Dict with ``languages`` (one entry per enabled language, in
            registration order), ``problem_types`` (problem type to the list of
            enabled language keys its handler supports) and ``default`` (the
            default language key).
        """
        enabled = cls.enabled_language_keys()
        return {
            "languages": [cls._serialize_language(LANGUAGES[key]) for key in enabled],
            "problem_types": {
                problem_type: [
                    key
                    for key in get_handler(problem_type).SUPPORTED_LANGUAGES
                    if key in enabled
                ]
                for problem_type in get_registered_types()
            },
            "default": DEFAULT_LANGUAGE,
        }
