"""The embed visitor's language: the allowed list and its validation."""

import pytest

from purplex.embed.services.session_service import (
    EMBED_LANGUAGES,
    EmbedLanguageRejected,
    embed_language,
)
from purplex.users_app.models import LanguageChoice

pytestmark = [pytest.mark.unit]


def test_every_embed_language_is_a_profile_language():
    assert set(EMBED_LANGUAGES) <= set(LanguageChoice.values)
    assert "en" in EMBED_LANGUAGES


@pytest.mark.parametrize("value", EMBED_LANGUAGES)
def test_allowed_codes_are_kept(value):
    assert embed_language(value) == value


@pytest.mark.parametrize("value", [None, ""])
def test_absent_is_english(value):
    assert embed_language(value) == "en"


@pytest.mark.parametrize("value", ["fr", "EN", "es-MX", " es", 5, ["es"], {"x": 1}])
def test_anything_else_is_refused(value):
    with pytest.raises(EmbedLanguageRejected) as refusal:
        embed_language(value)
    assert refusal.value.status == 400
