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
    def _serialize_authoring(language: Language) -> dict[str, Any] | None:
        """What an authoring panel needs to write code in ``language``.

        Returns:
            Dict with ``signature`` and ``stub`` (see ``SignatureForm``; types
            by their canonical name) and ``literals`` (how a test value is
            spelled, read off ``format_value``), or None for a language
            without a signature form.
        """
        form = language.signature_form
        if form is None:
            return None
        empty_list = language.format_value([])
        return {
            "signature": {
                "header": form.header,
                "no_params": form.no_params,
                "params": {t.value: text for t, text in form.params.items()},
                "returns": {t.value: text for t, text in form.returns.items()},
                "returned_list_param": form.returned_list_param,
                "type_labels": {t.value: text for t, text in form.type_labels.items()},
                "reserved_words": sorted(form.reserved_words),
            },
            "literals": {
                "true": language.format_value(True),
                "false": language.format_value(False),
                "null": language.format_value(None),
                "list_open": empty_list[0],
                "list_close": empty_list[-1],
                "nan": language.format_value(float("nan")),
                "infinity": language.format_value(float("inf")),
                "negative_infinity": language.format_value(float("-inf")),
            },
            "stub": form.stub,
        }

    @classmethod
    def _serialize_language(cls, language: Language) -> dict[str, Any]:
        return {
            "key": language.key,
            "label": language.label,
            "ace_mode": language.ace_mode,
            "comment_prefix": language.comment_prefix,
            "signature_types": [t.value for t in language.value_types],
            "features": {
                "suggested_trace": language.supports_suggested_trace,
            },
            "authoring": cls._serialize_authoring(language),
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
