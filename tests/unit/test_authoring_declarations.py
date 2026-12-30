"""Contract between each type's AUTHORING declaration and its admin serializer.

Adding a writable field to an admin serializer fails here until the type's
handler gives it to a tab or lists it as not authored, with a reason. See
docs/development/AUTHORING_DECLARATIONS.md.
"""

import dataclasses

import pytest
from rest_framework import serializers

from purplex.problems_app.handlers import (
    get_handler,
    get_registered_types,
    register_handler,
)
from purplex.problems_app.handlers.authoring import (
    BASICS,
    CHECKS,
    PANE_FEET,
    PANE_SLOTS,
    SECTIONS,
    TESTS,
    Authoring,
    Pane,
    PanePart,
    Tab,
    function_pane,
)
from purplex.problems_app.languages import LANGUAGES
from purplex.problems_app.services.language_service import LanguageService
from purplex.problems_app.views.instructor_content_views import (
    get_serializer_for_problem_type,
)

pytestmark = [pytest.mark.unit]

TYPES = sorted(get_registered_types())


def write_fields(problem_type: str) -> dict[str, serializers.Field]:
    """The fields the API accepts when a problem of this type is saved."""
    serializer = get_serializer_for_problem_type(problem_type, for_write=True)()
    return {
        name: field for name, field in serializer.fields.items() if not field.read_only
    }


def coverage_errors(
    problem_type: str, authoring: Authoring, fields: dict[str, serializers.Field]
) -> list[str]:
    """What the declaration and the serializer's writable fields disagree on."""
    authored = authoring.authored_fields()
    declared = {**authored, **authoring.not_authored}
    required = {
        name
        for step in (*authoring.pane.parts, *authoring.tabs)
        for name in step.required
    }
    errors = [
        f"{problem_type}: serializer field '{name}' is not declared. Add it to a "
        f"tab's fields, or to not_authored with a reason, in the handler's AUTHORING"
        for name in fields
        if name not in declared
    ]
    errors += [
        f"{problem_type}: AUTHORING declares '{name}', which the admin serializer "
        f"does not accept"
        for name in declared
        if name not in fields
    ]
    errors += [
        f"{problem_type}: the serializer requires '{name}', AUTHORING does not"
        for name, field in fields.items()
        if field.required and name not in required
    ]
    return errors


class TestDeclarationsMatchSerializers:
    @pytest.mark.parametrize("problem_type", TYPES)
    def test_every_writable_field_is_declared_once(self, problem_type):
        """Fields held twice are refused when the handler is imported."""
        errors = coverage_errors(
            problem_type,
            get_handler(problem_type).AUTHORING,
            write_fields(problem_type),
        )

        assert not errors, "\n".join(errors)

    def test_an_undeclared_field_is_reported_by_type_and_name(self):
        fields = {**write_fields("refute"), "new_field": serializers.CharField()}

        errors = coverage_errors("refute", get_handler("refute").AUTHORING, fields)

        assert errors[0].startswith(
            "refute: serializer field 'new_field' is not declared."
        )
        assert errors[1] == (
            "refute: the serializer requires 'new_field', AUTHORING does not"
        )

    def test_a_field_gone_from_the_serializer_is_reported(self):
        fields = write_fields("refute")
        del fields["claim_text"]

        assert coverage_errors("refute", get_handler("refute").AUTHORING, fields) == [
            "refute: AUTHORING declares 'claim_text', which the admin serializer "
            "does not accept"
        ]


class TestDeclarationsMatchLanguages:
    def test_served_languages_are_the_supported_ones(self, settings):
        settings.ENABLED_PROGRAMMING_LANGUAGES = list(LANGUAGES)
        served = LanguageService.get_language_metadata()["problem_types"]

        assert served == {
            problem_type: list(get_handler(problem_type).SUPPORTED_LANGUAGES)
            for problem_type in get_registered_types()
        }

    @pytest.mark.parametrize("problem_type", TYPES)
    def test_types_with_code_and_only_those_choose_a_language(self, problem_type):
        handler = get_handler(problem_type)
        has_code = handler.AUTHORING.pane.slot == "function"

        chooses = "programming_language" in handler.AUTHORING.authored_fields()
        assert chooses is has_code
        if len(handler.SUPPORTED_LANGUAGES) > 1:
            assert has_code


class TestHiddenPane:
    def test_only_prompt_starts_with_its_pane_hidden(self):
        """A Prompt problem's stimulus does not refer to the function."""
        hidden = {
            name
            for name in TYPES
            if get_handler(name).AUTHORING.as_dict()["pane"]["hidden"]
        }

        assert hidden == {"prompt"}


class TestVocabulary:
    """The vocabulary is what the frontend implements: nothing unused in it."""

    def test_every_name_is_used_by_a_type(self):
        declared = [get_handler(name).AUTHORING for name in TYPES]

        assert {tab.section for a in declared for tab in a.tabs} == set(SECTIONS)
        assert {a.pane.slot for a in declared} == set(PANE_SLOTS)
        assert {a.pane.foot for a in declared} - {None} == set(PANE_FEET)
        assert {check for a in declared for check in a.checks} == set(CHECKS)

    def test_no_name_is_both_a_pane_part_and_a_section(self):
        parts = {part for parts in PANE_SLOTS.values() for part in parts}

        assert not parts & set(SECTIONS)


class TestMistakesAreRefused:
    """A wrong declaration fails when its handler is imported."""

    @pytest.mark.parametrize(
        ("build", "message"),
        [
            (lambda: Tab("quiz"), "Unknown section 'quiz'"),
            (lambda: Pane("video", width=400), "Unknown pane slot 'video'"),
            (lambda: function_pane(400, foot="clock"), "Unknown pane foot 'clock'"),
            (lambda: Pane("function", width=400), "has the parts"),
            (
                lambda: Authoring(function_pane(400), (BASICS,), checks=("spelling",)),
                "Unknown check 'spelling'",
            ),
            (
                lambda: Tab("bug", fields=("bug_hints",), required=("buggy_code",)),
                "Tab 'bug': required but not in fields: buggy_code",
            ),
            (
                lambda: PanePart("reference", required=("reference_solution",)),
                "required but not in fields: reference_solution",
            ),
            (
                lambda: Authoring(function_pane(400), (Tab("bug", needs=("tests",)),)),
                "'bug' needs 'tests', which is not declared before it",
            ),
            (
                lambda: Authoring(
                    function_pane(400),
                    (Tab("bug", needs=("hints",)), Tab("hints", needs=("bug",))),
                ),
                "'bug' needs 'hints', which is not declared before it",
            ),
            (
                lambda: Authoring(function_pane(400), (TESTS, TESTS)),
                "'tests' is declared twice",
            ),
            (
                lambda: Authoring(
                    function_pane(400), (TESTS, Tab("bug", fields=("test_cases",)))
                ),
                "Field 'test_cases' is in both 'tests' and 'bug'",
            ),
            (
                lambda: Authoring(
                    function_pane(400), (TESTS,), not_authored={"test_cases": "why"}
                ),
                "Field 'test_cases' is in both 'not_authored' and 'tests'",
            ),
            (
                lambda: Authoring(function_pane(400), (), not_authored={"slug": " "}),
                "'slug' needs a reason",
            ),
        ],
    )
    def test_refused_with_a_message(self, build, message):
        with pytest.raises(ValueError) as error:
            build()

        assert message in str(error.value)

    def test_a_handler_without_a_declaration_is_not_registered(self):
        with pytest.raises(ValueError, match="quiz declares no AUTHORING"):
            register_handler("quiz")(type("QuizHandler", (), {}))

        assert "quiz" not in get_registered_types()

    def test_declarations_cannot_be_changed(self):
        authoring = get_handler("eipl").AUTHORING

        with pytest.raises(dataclasses.FrozenInstanceError):
            authoring.tabs = ()
        with pytest.raises(TypeError):
            authoring.not_authored["title"] = "changed"
