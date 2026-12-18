"""
Unit tests for ``Problem.programming_language``.

Covers the default, the per-handler SUPPORTED_LANGUAGES validation, the lock on
changing the language once a problem has submissions, and the field's presence
in serializers and student payloads.
"""

import pytest
from rest_framework import serializers

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.repositories.problem_set_membership_repository import (
    ProblemSetMembershipRepository,
)
from purplex.problems_app.serializers import (
    AdminDebugFixProblemSerializer,
    AdminMcqProblemSerializer,
    AdminProbeableSpecProblemSerializer,
    AdminProblemSerializer,
    AdminPromptProblemSerializer,
    McqProblemSerializer,
    ProbeableCodeProblemSerializer,
    ProblemPolymorphicListSerializer,
    RefuteProblemSerializer,
)
from purplex.problems_app.services.admin_service import AdminProblemService
from purplex.problems_app.services.student_service import StudentService
from purplex.problems_app.services.validation_service import (
    ProblemValidationService,
)
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemSetFactory,
    ProblemSetMembershipFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    SubmissionFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


@pytest.fixture
def java_supported(monkeypatch, settings):
    """Let EiPL support Java (it does not yet), with Java enabled."""
    monkeypatch.setattr(
        type(get_handler("eipl")), "SUPPORTED_LANGUAGES", ("python", "java")
    )
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java"]


class TestDefault:
    @pytest.mark.parametrize(
        "factory",
        [
            EiplProblemFactory,
            PromptProblemFactory,
            McqProblemFactory,
            DebugFixProblemFactory,
            ProbeableCodeProblemFactory,
            ProbeableSpecProblemFactory,
            RefuteProblemFactory,
        ],
    )
    def test_defaults_to_python(self, factory):
        problem = factory()
        problem.refresh_from_db()
        assert problem.programming_language == "python"


class TestSupportedLanguageValidation:
    @pytest.mark.parametrize(
        "problem_type",
        [
            "eipl",
            "prompt",
            "mcq",
            "debug_fix",
            "probeable_code",
            "probeable_spec",
            "refute",
        ],
    )
    def test_python_supported_by_every_type(self, problem_type):
        assert ProblemValidationService.validate_programming_language(
            problem_type, "python"
        ) == (True, None)

    def test_unknown_language_rejected(self):
        is_valid, error = ProblemValidationService.validate_programming_language(
            "eipl", "cobol"
        )
        assert is_valid is False
        assert "Unknown programming language" in error

    def test_registered_but_unsupported_rejected(self):
        is_valid, error = ProblemValidationService.validate_programming_language(
            "refute", "java"
        )
        assert is_valid is False
        assert error == "Java is not supported for 'refute' problems"

    @pytest.mark.parametrize(
        "problem_type", ["refute", "mcq", "probeable_code", "probeable_spec"]
    )
    def test_java_registered_but_not_selectable_yet(self, problem_type):
        assert ProblemValidationService.validate_programming_language(
            problem_type, "java"
        ) == (False, f"Java is not supported for '{problem_type}' problems")

    def test_serializer_rejects_java_for_now(self):
        serializer = AdminDebugFixProblemSerializer(
            data={"title": "Lang", "programming_language": "java"}
        )
        assert not serializer.is_valid()
        assert "programming_language" in serializer.errors

    def test_serializer_rejects_unknown_language(self):
        serializer = AdminDebugFixProblemSerializer(
            data={"title": "Lang", "programming_language": "cobol"}
        )
        assert not serializer.is_valid()
        assert "programming_language" in serializer.errors


class TestLockAfterSubmission:
    def test_same_language_allowed_with_submissions(self):
        problem = EiplProblemFactory()
        SubmissionFactory(problem=problem)
        assert (
            AdminProblemService.validate_programming_language("eipl", "python", problem)
            is None
        )

    def test_change_allowed_without_submissions(self, java_supported):
        problem = EiplProblemFactory()
        assert (
            AdminProblemService.validate_programming_language("eipl", "java", problem)
            is None
        )

    def test_change_rejected_with_submissions(self, java_supported):
        problem = EiplProblemFactory()
        SubmissionFactory(problem=problem)
        error = AdminProblemService.validate_programming_language(
            "eipl", "java", problem
        )
        assert error is not None
        assert "cannot be changed" in error
        assert "1 student submission" in error

    def test_create_ignores_lock(self, java_supported):
        assert AdminProblemService.validate_programming_language("eipl", "java") is None

    def test_serializer_rejects_change_with_submissions(self, java_supported):
        problem = EiplProblemFactory()
        SubmissionFactory(problem=problem)
        serializer = AdminProblemSerializer(problem, partial=True)
        with pytest.raises(serializers.ValidationError, match="cannot be changed"):
            serializer.validate_programming_language("java")

    def test_serializer_accepts_unchanged_language_with_submissions(self):
        problem = EiplProblemFactory()
        SubmissionFactory(problem=problem)
        serializer = AdminProblemSerializer(
            problem, data={"programming_language": "python"}, partial=True
        )
        assert serializer.is_valid(), serializer.errors

    def test_serializer_create_uses_model_type(self):
        serializer = AdminMcqProblemSerializer()
        assert serializer.validate_programming_language("python") == "python"


class TestSerializedField:
    @pytest.mark.parametrize(
        "serializer_class,factory",
        [
            (AdminProblemSerializer, EiplProblemFactory),
            (AdminPromptProblemSerializer, PromptProblemFactory),
            (AdminDebugFixProblemSerializer, DebugFixProblemFactory),
            (AdminProbeableSpecProblemSerializer, ProbeableSpecProblemFactory),
            (ProbeableCodeProblemSerializer, ProbeableCodeProblemFactory),
            (McqProblemSerializer, McqProblemFactory),
            (RefuteProblemSerializer, RefuteProblemFactory),
        ],
    )
    def test_detail_serializers(self, serializer_class, factory):
        data = serializer_class(factory()).data
        assert data["programming_language"] == "python"

    @pytest.mark.parametrize(
        "factory",
        [
            EiplProblemFactory,
            PromptProblemFactory,
            McqProblemFactory,
            DebugFixProblemFactory,
            ProbeableCodeProblemFactory,
            ProbeableSpecProblemFactory,
            RefuteProblemFactory,
        ],
    )
    def test_list_serializers(self, factory):
        data = ProblemPolymorphicListSerializer(factory()).data
        assert data["programming_language"] == "python"


class TestStudentPayload:
    def test_repository_payload(self):
        membership = ProblemSetMembershipFactory(problem=DebugFixProblemFactory())
        rows = (
            ProblemSetMembershipRepository.get_problem_set_memberships_with_categories(
                membership.problem_set
            )
        )
        assert rows[0]["problem"]["programming_language"] == "python"

    def test_student_service_payload(self):
        problem_set = ProblemSetFactory()
        ProblemSetMembershipFactory(
            problem_set=problem_set, problem=EiplProblemFactory()
        )
        ProblemSetMembershipFactory(
            problem_set=problem_set, problem=DebugFixProblemFactory()
        )
        problems = StudentService.get_problem_set_problems(problem_set)
        assert len(problems) == 2
        for problem in problems:
            assert problem["programming_language"] == "python"
        debug_fix = next(p for p in problems if p["problem_type"] == "debug_fix")
        assert debug_fix["input_config"]["language"] == "python"
