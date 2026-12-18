"""Unit tests for authoring problems in a language other than Python.

Covers the ENABLED_PROGRAMMING_LANGUAGES release switch, the problem type the
serializers check the language against, the language-aware save-time checks
(signature types, method name, test case values, reference solution), the
Python-only checks that must leave a Java problem alone, the field's
migration-free choices and database default, and Debug-fix in Java.
"""

import pytest
from django.core.management import call_command
from django.db import connection
from django.db.migrations.loader import MigrationLoader

from purplex.problems_app.handlers import get_handler
from purplex.problems_app.languages import base
from purplex.problems_app.models import Problem
from purplex.problems_app.serializers import (
    AdminDebugFixProblemSerializer,
    AdminProblemSerializer,
)
from purplex.problems_app.services.admin_service import AdminProblemService
from purplex.problems_app.services.validation_service import (
    ProblemValidationService,
)
from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    SubmissionFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]

SIG = "def add(a: int, b: int) -> int"
REFERENCE = "public static int add(int a, int b) {\n    return a + b;\n}\n"
BUGGY = "public static int add(int a, int b) {\n    return a - b;\n}\n"


@pytest.fixture
def java_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java"]


def debug_fix_data(**overrides):
    data = {
        "title": "Add in Java",
        "programming_language": "java",
        "function_signature": SIG,
        "function_name": "add",
        "reference_solution": REFERENCE,
        "buggy_code": BUGGY,
        "test_cases": [
            {"inputs": [1, 2], "expected_output": 3},
            {"inputs": [-5, 5], "expected_output": 0, "is_hidden": True},
        ],
    }
    data.update(overrides)
    return data


class TestReleaseSwitch:
    def test_java_rejected_while_not_enabled(self):
        error = AdminProblemService.validate_programming_language("debug_fix", "java")
        assert error == "Java is not enabled on this server"

    def test_java_accepted_once_enabled(self, java_enabled):
        assert (
            AdminProblemService.validate_programming_language("debug_fix", "java")
            is None
        )

    def test_enabled_but_unsupported_type_still_rejected(self, java_enabled):
        error = AdminProblemService.validate_programming_language("refute", "java")
        assert error == "Java is not supported for 'refute' problems"

    def test_existing_problem_keeps_a_disabled_language(self):
        problem = DebugFixProblemFactory(java=True)
        assert (
            AdminProblemService.validate_programming_language(
                "debug_fix", "java", problem
            )
            is None
        )

    def test_serializer_rejects_disabled_language(self):
        serializer = AdminDebugFixProblemSerializer(data=debug_fix_data())
        assert not serializer.is_valid()
        assert serializer.errors["programming_language"] == [
            "Java is not enabled on this server"
        ]


class TestProblemTypeChecked:
    def test_create_uses_the_requested_problem_type(self, java_enabled, monkeypatch):
        # The EiPL serializer, asked to create a refute problem: Java must be
        # supported by both, and refute does not support it.
        monkeypatch.setattr(
            type(get_handler("eipl")), "SUPPORTED_LANGUAGES", ("python", "java")
        )
        serializer = AdminProblemSerializer(
            data={"problem_type": "refute", "programming_language": "java"}
        )
        with pytest.raises(Exception, match="not supported for 'refute'"):
            serializer.validate_programming_language("java")

    def test_create_uses_the_model_type(self, java_enabled):
        # AdminProblemSerializer creates EiPL problems, which support Java.
        serializer = AdminProblemSerializer(data={"programming_language": "java"})
        assert serializer.validate_programming_language("java") == "java"

    def test_update_uses_the_instance_type(self, java_enabled):
        problem = DebugFixProblemFactory()
        serializer = AdminProblemSerializer(problem, partial=True)
        assert serializer.validate_programming_language("java") == "java"


class TestJavaDefinitionChecks:
    def test_valid_java_debug_fix_problem(self, java_enabled):
        serializer = AdminDebugFixProblemSerializer(data=debug_fix_data())
        assert serializer.is_valid(), serializer.errors
        problem = serializer.save()
        assert problem.programming_language == "java"
        assert problem.function_name == "add"
        assert problem.test_cases.count() == 2

    def test_function_name_extracted_after_javadoc(self, java_enabled):
        serializer = AdminDebugFixProblemSerializer(
            data=debug_fix_data(
                function_name="", reference_solution="/** Adds. */\n" + REFERENCE
            )
        )
        assert serializer.is_valid(), serializer.errors
        assert serializer.save().function_name == "add"

    def test_omitted_function_name_is_the_signatures_not_a_helpers(self, java_enabled):
        # The checks validate the signature's name; storing the first method
        # of the reference (a helper) would make every run call the helper.
        with_helper = (
            "static int twice(int x) {\n    return 2 * x;\n}\n\n"
            "public static int add(int a, int b) {\n"
            "    return twice(a + b) / 2;\n}\n"
        )
        serializer = AdminDebugFixProblemSerializer(
            data=debug_fix_data(function_name="", reference_solution=with_helper)
        )
        assert serializer.is_valid(), serializer.errors
        assert serializer.save().function_name == "add"

    def test_omitted_function_name_on_eipl_create_and_update(self, java_enabled):
        with_helper = (
            "static boolean positive(int x) {\n    return x > 0;\n}\n\n"
            "public static int add(int a, int b) {\n    return a + b;\n}\n"
        )
        data = debug_fix_data(reference_solution=with_helper)
        del data["function_name"], data["buggy_code"]
        serializer = AdminProblemSerializer(data=data)
        assert serializer.is_valid(), serializer.errors
        problem = serializer.save()
        assert problem.function_name == "add"

        update = AdminProblemSerializer(problem, data=data)
        assert update.is_valid(), update.errors
        assert update.save().function_name == "add"

    def test_omitted_c_function_name_ignores_a_helper_defined_after(self, settings):
        settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "c"]
        reference = (
            "static int twice(int x);\n"
            "int add(int a, int b) {\n    return twice(a + b) / 2;\n}\n"
            "static int twice(int x) {\n    return 2 * x;\n}\n"
        )
        problem = DebugFixProblemFactory(
            c=True,
            function_name="",
            function_signature=SIG,
            reference_solution=reference,
        )
        assert problem.function_name == "add"

    def test_python_still_takes_the_reference_solutions_name(self):
        problem = EiplProblemFactory(
            function_name="",
            function_signature="def add(a: int, b: int) -> int:",
            reference_solution="def total(a, b):\n    return a + b\n",
        )
        assert problem.function_name == "total"

    @pytest.mark.parametrize(
        ("overrides", "field", "message"),
        [
            (
                {"function_signature": "def add(a: dict, b: int) -> int"},
                "function_signature",
                "Parameter a has type 'dict'",
            ),
            (
                {"function_signature": "def add(a: int, b: int)"},
                "function_signature",
                "need a return type",
            ),
            (
                {"function_signature": "def add(a: list[list[int]], b: int) -> int"},
                "function_signature",
                "which Java problems do not support",
            ),
            (
                {"function_signature": "def new(a: int, b: int) -> int"},
                "function_signature",
                "'new' cannot be used as a Java method name",
            ),
            (
                {"function_name": "class"},
                "function_name",
                "cannot be used as a Java method name",
            ),
            (
                {"function_name": "plus"},
                "function_name",
                "does not match the name in the signature",
            ),
            (
                {"reference_solution": "public int add(int a, int b) { return 0; }"},
                "reference_solution",
                "must define the method public static int add(int a, int b)",
            ),
            (
                {"test_cases": [{"inputs": [2**31, 1], "expected_output": 0}]},
                "test_cases",
                "Test 1, parameter a: 2147483648 does not fit in a 32-bit int",
            ),
            (
                {"test_cases": [{"inputs": [1], "expected_output": 1}]},
                "test_cases",
                "Test 1 has 1 input(s), but add takes 2",
            ),
            (
                {"test_cases": [{"inputs": ["1", 2], "expected_output": 3}]},
                "test_cases",
                "expected an int, got str '1'",
            ),
            (
                {"test_cases": [{"inputs": [1, 2], "expected_output": "3"}]},
                "test_cases",
                "Test 1, expected output: expected an int, got str '3'",
            ),
            (
                {"test_cases": [{"inputs": [1, 2], "expected_output": 2**40}]},
                "test_cases",
                "Test 1, expected output: 1099511627776 does not fit",
            ),
        ],
    )
    def test_rejected(self, java_enabled, overrides, field, message):
        serializer = AdminDebugFixProblemSerializer(data=debug_fix_data(**overrides))
        assert not serializer.is_valid()
        assert any(message in error for error in serializer.errors[field]), (
            serializer.errors
        )

    @pytest.mark.parametrize(
        "annotations",
        [
            "@Deprecated\n",
            "@Override\n",
            '@SuppressWarnings("unchecked")\n',
            '@SuppressWarnings({"a", "b"}) @Deprecated\n',
            '@java.lang.Deprecated(since = "9")\n  ',
        ],
    )
    def test_reference_solution_with_annotations_is_accepted(
        self, java_enabled, annotations
    ):
        data = debug_fix_data(reference_solution=annotations + REFERENCE)
        serializer = AdminDebugFixProblemSerializer(data=data)
        assert serializer.is_valid(), serializer.errors

    def test_class_file_limit_rejected_at_save_time(self, java_enabled):
        data = debug_fix_data(
            function_signature="def total(xs: list[int]) -> int",
            function_name="total",
            reference_solution=(
                "public static int total(int[] xs) {\n    return 0;\n}\n"
            ),
            test_cases=[{"inputs": [[1] * 7501], "expected_output": 0}],
        )
        serializer = AdminDebugFixProblemSerializer(data=data)
        assert not serializer.is_valid()
        assert "too many for Java" in serializer.errors["test_cases"][0]

    def test_partial_update_checks_stored_test_cases(self, java_enabled):
        problem = DebugFixProblemFactory(java=True)
        TestCaseFactory(problem=problem, inputs=[1, 2], expected_output=3)
        serializer = AdminDebugFixProblemSerializer(
            problem,
            data={"function_signature": "def add(a: str, b: str) -> str"},
            partial=True,
        )
        assert not serializer.is_valid()
        assert "expected a str, got int 1" in serializer.errors["test_cases"][0]

    def test_partial_update_checks_new_test_cases_against_stored_signature(
        self, java_enabled
    ):
        problem = DebugFixProblemFactory(java=True)
        serializer = AdminDebugFixProblemSerializer(
            problem,
            data={"test_cases": [{"inputs": [1.5, 2], "expected_output": 3}]},
            partial=True,
        )
        assert not serializer.is_valid()
        assert "expected an int, got float 1.5" in serializer.errors["test_cases"][0]

    def test_float_parameter_accepts_an_int_value(self, java_enabled):
        data = debug_fix_data(
            function_signature="def half(x: float) -> float",
            function_name="half",
            reference_solution=(
                "public static double half(double x) {\n    return x / 2;\n}\n"
            ),
            test_cases=[{"inputs": [3], "expected_output": 1.5}],
        )
        serializer = AdminDebugFixProblemSerializer(data=data)
        assert serializer.is_valid(), serializer.errors


class TestPythonUnchanged:
    def test_python_problem_gets_no_language_checks(self):
        # Mismatched types are not checked for Python, as before.
        serializer = AdminDebugFixProblemSerializer(
            data={
                "title": "Py",
                "function_signature": "def add(a: int, b: int) -> int",
                "function_name": "add",
                "reference_solution": "def add(a, b):\n    return a + b",
                "buggy_code": "def add(a, b):\n    return a - b",
                "test_cases": [{"inputs": ["x"], "expected_output": {"k": 1}}],
            }
        )
        assert serializer.is_valid(), serializer.errors

    def test_validate_language_definition_is_empty_for_python(self):
        assert (
            ProblemValidationService.validate_language_definition(
                "python", "def f(x)", "", "", [{"inputs": [], "expected_output": 1}]
            )
            == []
        )

    def test_python_reference_must_still_start_with_def(self):
        is_valid, error = ProblemValidationService.validate_problem_data(
            {
                "title": "Python problem",
                "function_signature": SIG,
                "reference_solution": "x = 1",
            }
        )
        assert (is_valid, error) == (
            False,
            "Reference solution must be a valid function definition",
        )

    def test_python_keyword_rule_unchanged(self):
        assert ProblemValidationService.validate_function_name("print") == (
            False,
            "'print' is a Python keyword and cannot be used as a function name",
        )


class TestPythonOnlyChecksSkipJava:
    def test_validate_problem_data_accepts_java_reference(self):
        is_valid, error = ProblemValidationService.validate_problem_data(
            {
                "title": "Java problem",
                "programming_language": "java",
                "function_signature": SIG,
                "reference_solution": "/** Adds. */\n" + REFERENCE,
            }
        )
        assert (is_valid, error) == (True, None)

    def test_validate_problem_data_rejects_java_without_a_static_method(self):
        is_valid, error = ProblemValidationService.validate_problem_data(
            {
                "title": "Java problem",
                "programming_language": "java",
                "function_signature": SIG,
                "reference_solution": "int add(int a, int b) { return a + b; }",
            }
        )
        assert is_valid is False
        assert "valid function definition with a function name" in error

    @pytest.mark.parametrize(
        ("name", "valid"),
        [("print", True), ("lambda", True), ("int", False), ("_", False)],
    )
    def test_function_name_uses_java_rules(self, name, valid):
        is_valid, _ = ProblemValidationService.validate_function_name(name, "java")
        assert is_valid is valid

    def test_eipl_defaults_only_for_python(self):
        java = AdminProblemService.set_eipl_defaults(
            {"problem_type": "eipl", "programming_language": "java"}
        )
        assert "function_signature" not in java
        python = AdminProblemService.set_eipl_defaults({"problem_type": "eipl"})
        assert python["function_signature"] == "def explain_code():"


class TestSingleTestCaseCheck:
    def test_java_problem(self):
        problem = DebugFixProblemFactory(java=True)
        assert (
            AdminProblemService.validate_test_case_for_language(
                problem, {"inputs": [1, 2], "expected_output": 3}
            )
            == []
        )
        errors = AdminProblemService.validate_test_case_for_language(
            problem, {"inputs": [1, True], "expected_output": 3}
        )
        assert errors == ["Test 1, parameter b: expected an int, got bool True"]

    def test_python_problem(self):
        problem = EiplProblemFactory()
        assert (
            AdminProblemService.validate_test_case_for_language(
                problem, {"inputs": ["anything"], "expected_output": None}
            )
            == []
        )


class TestLanguageField:
    def test_choices_follow_the_registry(self):
        field = Problem._meta.get_field("programming_language")
        assert [key for key, _ in field.choices] == list(base.LANGUAGES)

    def test_registering_a_language_needs_no_migration(self, monkeypatch, settings):
        settings.MIGRATION_MODULES = {}  # the real migrations, not --nomigrations
        # What register_language does, undone afterwards.
        monkeypatch.setitem(base._REGISTRY, "kotlin", base.LANGUAGES["java"])
        base.LANGUAGE_CHOICES.append(("kotlin", "Kotlin"))
        try:
            field = Problem._meta.get_field("programming_language")
            assert ("kotlin", "Kotlin") in field.choices
            # Exits with status 1 when a migration would be created.
            call_command(
                "makemigrations", "problems_app", check=True, dry_run=True, verbosity=0
            )
        finally:
            base.LANGUAGE_CHOICES.remove(("kotlin", "Kotlin"))

    def test_unknown_language_rejected_by_model_validation(self):
        problem = EiplProblemFactory.build(programming_language="cobol")
        with pytest.raises(Exception, match="programming_language"):
            problem.full_clean()

    def test_migration_sets_database_default(self, settings):
        settings.MIGRATION_MODULES = {}  # the real migrations, not --nomigrations
        loader = MigrationLoader(None, ignore_no_migrations=True)
        migration = loader.get_migration(
            "problems_app", "0036_problem_programming_language_registry"
        )
        (operation,) = migration.operations
        assert operation.name == "programming_language"
        assert operation.field.db_default == "python"
        assert operation.field.choices == base.LANGUAGE_CHOICES

    def test_column_has_database_default(self):
        with connection.cursor() as cursor:
            cursor.execute(
                "SELECT column_default FROM information_schema.columns "
                "WHERE table_name = %s AND column_name = %s",
                [Problem._meta.db_table, "programming_language"],
            )
            (default,) = cursor.fetchone()
        assert "python" in default


class TestDebugFixInJava:
    def test_handler_supports_java(self):
        assert get_handler("debug_fix").SUPPORTED_LANGUAGES == ("python", "java", "c")

    def test_java_code_skips_the_python_compile_check(self):
        problem = DebugFixProblemFactory(java=True)
        result = get_handler("debug_fix").validate_input(REFERENCE, problem)
        assert result.is_valid, result.error

    def test_python_code_still_compile_checked(self):
        problem = DebugFixProblemFactory()
        result = get_handler("debug_fix").validate_input(
            "def add(a, b) return a", problem
        )
        assert not result.is_valid
        assert result.error.startswith("Syntax error")

    def test_config_reports_java(self):
        problem = DebugFixProblemFactory(java=True)
        config = get_handler("debug_fix").get_problem_config(problem)
        assert config["input"]["language"] == "java"
        assert config["input"]["initial_code"] == problem.buggy_code

    def test_result_carries_the_language(self):
        problem = DebugFixProblemFactory(java=True)
        submission = SubmissionFactory(
            problem=problem, submission_type="debug_fix", processed_code=REFERENCE
        )
        result = get_handler("debug_fix").serialize_result(submission)
        assert result["programming_language"] == "java"
