"""Saving a problem as it was loaded leaves it as it was (#322, #328).

These tests do over the API what the problem editor does: read the problem,
send its test cases back. That the editor's payload has every field is covered
by ``testCaseRoundTrip.test.ts``, and both together, in a browser, by
``e2e/instructor/test-case-round-trip.spec.ts``.
"""

import json

import pytest
from rest_framework.test import APIClient

from tests.factories import (
    DebugFixProblemFactory,
    EiplProblemFactory,
    McqProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    ProblemHintFactory,
    PromptProblemFactory,
    RefuteProblemFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.integration, pytest.mark.django_db]

# Per type: the factory, and the inputs and output of a test that fits its
# signature.
TYPES_WITH_TESTS = {
    "eipl": (EiplProblemFactory, [3], 6),
    "prompt": (PromptProblemFactory, [], "result"),
    "debug_fix": (DebugFixProblemFactory, [1, 2], 3),
    "probeable_code": (ProbeableCodeProblemFactory, [3], 6),
    "probeable_spec": (ProbeableSpecProblemFactory, [3], 9),
}
# What the editor sends back next to the type's own settings.
SENT_FIELDS = [
    "title",
    "problem_type",
    "programming_language",
    "function_name",
    "function_signature",
    "reference_solution",
    "test_cases",
]
# (description, is_hidden, is_sample)
TESTS = [
    ("plain", False, False),
    ("hidden", True, False),
    ("sample", False, True),
    ("", True, True),
]


@pytest.fixture(autouse=True)
def all_languages_enabled(settings):
    settings.ENABLED_PROGRAMMING_LANGUAGES = ["python", "java", "c"]


def language_traits(language: str) -> dict:
    return {} if language == "python" else {language: True}


def client_for(role: str, admin_user, instructor) -> APIClient:
    client = APIClient()
    client.force_authenticate(user=admin_user if role == "admin" else instructor)
    return client


def stored_tests(problem) -> list[dict]:
    """Every field of the stored tests, their ids included (#327)."""
    return list(problem.test_cases.order_by("order", "id").values())


@pytest.mark.parametrize("role", ["admin", "instructor"])
@pytest.mark.parametrize("language", ["python", "java", "c"])
@pytest.mark.parametrize("problem_type", TYPES_WITH_TESTS)
def test_test_cases_survive_an_unchanged_save(
    problem_type, language, role, admin_user, instructor
):
    factory, inputs, expected_output = TYPES_WITH_TESTS[problem_type]
    problem = factory(created_by=instructor, **language_traits(language))
    for order, (description, is_hidden, is_sample) in enumerate(TESTS):
        TestCaseFactory(
            problem=problem,
            inputs=inputs,
            expected_output=expected_output,
            description=description,
            is_hidden=is_hidden,
            is_sample=is_sample,
            order=order,
        )
    before = stored_tests(problem)
    assert len(before) == len(TESTS)

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {f: loaded[f] for f in SENT_FIELDS}, format="json")

    assert response.status_code == 200, response.data
    assert stored_tests(problem) == before


@pytest.mark.parametrize("role", ["admin", "instructor"])
@pytest.mark.parametrize("language", ["python", "java", "c"])
def test_refute_counterexample_survives_an_unchanged_save(
    language, role, admin_user, instructor
):
    problem = RefuteProblemFactory(created_by=instructor, **language_traits(language))
    fields = ["claim_text", "claim_predicate", "expected_counterexample"]
    before = {field: getattr(problem, field) for field in fields}

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {f: loaded[f] for f in fields}, format="json")

    assert response.status_code == 200, response.data
    problem.refresh_from_db()
    assert {field: getattr(problem, field) for field in fields} == before


@pytest.mark.parametrize("role", ["admin", "instructor"])
def test_mcq_options_survive_an_unchanged_save(role, admin_user, instructor):
    options = [
        {"id": "a", "text": "A", "is_correct": True, "explanation": "Yes"},
        {"id": "b", "text": "B", "is_correct": True, "explanation": ""},
        {"id": "c", "text": "C", "is_correct": False, "explanation": "No"},
    ]
    problem = McqProblemFactory(
        created_by=instructor, allow_multiple=True, options=options
    )

    client = client_for(role, admin_user, instructor)
    url = f"/api/{role}/problems/{problem.slug}/"
    loaded = client.get(url).data
    response = client.put(url, {"options": loaded["options"]}, format="json")

    assert response.status_code == 200, response.data
    problem.refresh_from_db()
    assert problem.options == options
    assert problem.allow_multiple is True


# What a browser cannot send back as it is: 2.0 becomes 2, and an integer above
# 2**53 is rounded.
BIG = 2**53 + 1


def as_a_browser_sends(value):
    """The value after JavaScript has read its JSON and written it again."""
    if isinstance(value, list):
        return [as_a_browser_sends(item) for item in value]
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, int) and not isinstance(value, bool):
        return int(float(value))
    return value


def unedited(test: dict) -> dict:
    """What the editor sends for a loaded test case the author did not edit."""
    return {
        **test,
        "inputs": as_a_browser_sends(test["inputs"]),
        "expected_output": as_a_browser_sends(test["expected_output"]),
        "kept_inputs": list(range(len(test["inputs"]))),
        "kept_expected_output": True,
    }


class TestValuesTheEditorCannotSend:
    """The stored value of a field stays until the author edits the field."""

    @pytest.fixture
    def problem(self, instructor):
        problem = DebugFixProblemFactory(
            created_by=instructor,
            function_signature="def f(x: float, s: str) -> float",
        )
        rows = [
            ([2.0, None], 4.0, " padded ", 1),
            ([BIG, 5], BIG, "", 5),
            ([[1.0, BIG], "a"], 0.5, "list", 5),
        ]
        for inputs, expected_output, description, order in rows:
            TestCaseFactory(
                problem=problem,
                inputs=inputs,
                expected_output=expected_output,
                description=description,
                order=order,
            )
        return problem

    @staticmethod
    def rows(problem) -> str:
        """The stored tests as JSON, which tells 2.0 from 2."""
        return json.dumps(
            [
                [tc.id, tc.inputs, tc.expected_output, tc.description, tc.order]
                for tc in problem.test_cases.order_by("order", "id")
            ]
        )

    @pytest.fixture
    def save(self, problem, admin_user, instructor):
        client = client_for("instructor", admin_user, instructor)
        url = f"/api/instructor/problems/{problem.slug}/"

        def save(change):
            tests = [unedited(tc) for tc in client.get(url).data["test_cases"]]
            response = client.put(url, {"test_cases": change(tests)}, format="json")
            assert response.status_code == 200, response.data
            return response.data["test_cases"]

        return save

    def test_unchanged_save(self, problem, save):
        before = self.rows(problem)
        saved = save(lambda tests: tests)
        assert self.rows(problem) == before
        assert not [key for tc in saved for key in tc if key.startswith("kept")]

    def test_a_value_changed_in_another_tab_is_not_kept(self, admin_user, instructor):
        """The last save wins as a whole: its solution with its own tests."""
        problem = DebugFixProblemFactory(
            function_name="f",
            function_signature="def f(a: int) -> int",
            reference_solution="def f(a):\n    return a * a\n",
        )
        test = TestCaseFactory(problem=problem, inputs=[2], expected_output=4)
        client = client_for("admin", admin_user, instructor)
        url = f"/api/admin/problems/{problem.slug}/"
        tab_a = client.get(url).data
        tab_b = {
            "reference_solution": "def f(a):\n    return a**3\n",
            "test_cases": [{"id": test.id, "inputs": [3], "expected_output": 27}],
        }
        assert client.put(url, tab_b, format="json").status_code == 200

        response = client.put(
            url,
            {
                "title": "A new title",
                "reference_solution": tab_a["reference_solution"],
                "test_cases": [unedited(tc) for tc in tab_a["test_cases"]],
            },
            format="json",
        )

        assert response.status_code == 200, response.data
        problem.refresh_from_db()
        test.refresh_from_db()
        assert problem.reference_solution == "def f(a):\n    return a * a\n"
        assert (test.inputs, test.expected_output) == ([2], 4)

    @pytest.mark.parametrize(
        "stored, sent, kept",
        [
            (2.0, 2, True),
            (BIG, 2**53, True),
            (10**400, None, True),
            ({"a": [1.0, None]}, {"a": [1, None]}, True),
            (None, None, True),
            (3, 2, False),
            (True, 1, False),
            (1, True, False),
            (None, "None", False),
            ("4", 4, False),
            (0, None, False),
            ([1, 2], [1], False),
            ({"a": 1}, {"b": 1}, False),
        ],
    )
    def test_kept_only_if_it_is_what_was_loaded(
        self, stored, sent, kept, admin_user, instructor
    ):
        problem = DebugFixProblemFactory()
        test = TestCaseFactory(problem=problem, inputs=[stored], expected_output=1)
        client = client_for("admin", admin_user, instructor)
        payload = {"id": test.id, "inputs": [sent], "expected_output": 1}
        response = client.put(
            f"/api/admin/problems/{problem.slug}/",
            {"test_cases": [{**payload, "kept_inputs": [0]}]},
            format="json",
        )
        assert response.status_code == 200, response.data
        test.refresh_from_db()
        assert json.dumps(test.inputs) == json.dumps([stored if kept else sent])

    @pytest.mark.parametrize("inputs", [5, {"a": 1}, "ab"])
    @pytest.mark.parametrize("is_new", [True, False])
    def test_inputs_must_be_a_list(self, inputs, is_new, admin_user, instructor):
        problem = DebugFixProblemFactory()
        test = TestCaseFactory(problem=problem, inputs=[1], expected_output=1)
        client = client_for("admin", admin_user, instructor)
        payload = {"inputs": inputs, "expected_output": 1}
        response = client.put(
            f"/api/admin/problems/{problem.slug}/",
            {"test_cases": [payload if is_new else {**payload, "id": test.id}]},
            format="json",
        )
        assert response.status_code == 400
        assert "inputs" in response.data["test_cases"][0]
        test.refresh_from_db()
        assert test.inputs == [1]

    def test_only_the_edited_value_changes(self, problem, save):
        before = json.loads(self.rows(problem))

        def edit(tests):
            tests[0] |= {"inputs": [2, "None"], "kept_inputs": [0]}
            tests[1] |= {"expected_output": 7, "kept_expected_output": False}
            return tests

        save(edit)

        before[0][1] = [2.0, "None"]
        before[1][2] = 7
        assert self.rows(problem) == json.dumps(before)

    def test_order_is_renumbered_when_the_sequence_changes(self, problem, save):
        ids = [tc.id for tc in problem.test_cases.order_by("order", "id")]
        save(lambda tests: tests[::-1])
        stored = problem.test_cases.order_by("order")
        assert [(tc.id, tc.order) for tc in stored] == [
            (ids[2], 0),
            (ids[1], 1),
            (ids[0], 2),
        ]

    def test_a_new_test_case_has_nothing_to_keep(self, problem, save):
        def replace(tests):
            new = dict(tests[0])
            del new["id"]
            return [new]

        save(replace)
        (stored,) = problem.test_cases.all()
        assert (stored.inputs, stored.expected_output) == ([2, None], 4)


CODE_FIELDS = {
    "eipl": ["reference_solution"],
    "prompt": ["reference_solution"],
    "debug_fix": ["reference_solution", "buggy_code"],
    "probeable_code": ["reference_solution"],
    "probeable_spec": ["reference_solution"],
    "refute": ["reference_solution"],
}


@pytest.mark.parametrize("problem_type", CODE_FIELDS)
def test_code_is_stored_as_sent(problem_type, admin_user, instructor):
    factory = {
        **{t: v[0] for t, v in TYPES_WITH_TESTS.items()},
        "refute": RefuteProblemFactory,
    }
    problem = factory[problem_type]()
    code = {f: f"{getattr(problem, f)}\n\n" for f in CODE_FIELDS[problem_type]}

    client = client_for("admin", admin_user, instructor)
    url = f"/api/admin/problems/{problem.slug}/"
    response = client.put(url, code, format="json")

    assert response.status_code == 200, response.data
    problem.refresh_from_db()
    assert {field: getattr(problem, field) for field in code} == code

    blank = client.put(url, dict.fromkeys(code, " \n"), format="json")
    assert blank.status_code == 400
    assert set(blank.data) == set(code)


class TestRefuteQuestionText:
    """The editor sends the claim, never the question."""

    @pytest.fixture
    def save_claim(self, admin_user, instructor):
        def save(problem, claim_text):
            client = client_for("admin", admin_user, instructor)
            response = client.put(
                f"/api/admin/problems/{problem.slug}/",
                {"claim_text": claim_text},
                format="json",
            )
            assert response.status_code == 200, response.data
            problem.refresh_from_db()
            return problem.question_text

        return save

    def test_unchanged_save_keeps_it(self, save_claim):
        problem = RefuteProblemFactory(question_text="Disprove the claim below.")
        assert save_claim(problem, problem.claim_text) == "Disprove the claim below."

    def test_a_blank_one_is_filled_from_the_claim(self, save_claim):
        problem = RefuteProblemFactory(claim_text="old", question_text="")
        assert save_claim(problem, "f is never 0") == "f is never 0"

    def test_the_authors_own_survives_a_new_claim(self, save_claim):
        problem = RefuteProblemFactory(question_text="Disprove the claim below.")
        assert save_claim(problem, "f is never 0") == "Disprove the claim below."

    def test_a_copy_of_the_claim_follows_it(self, save_claim):
        problem = RefuteProblemFactory(claim_text="old", question_text="old")
        assert save_claim(problem, "f is never 0") == "f is never 0"


class TestHints:
    """The editor sends all three hint types, whether the problem has them or not."""

    @staticmethod
    def rows(problem) -> list[dict]:
        return list(problem.hints.order_by("hint_type").values())

    @pytest.mark.parametrize("role", ["admin", "instructor"])
    def test_unchanged_save_creates_no_rows(self, role, admin_user, instructor):
        problem = EiplProblemFactory(created_by=instructor)
        client = client_for(role, admin_user, instructor)
        url = f"/api/{role}/problems/{problem.slug}/hints/"
        loaded = client.get(url).data["hints"]
        assert len(loaded) == 3

        response = client.put(url, {"hints": loaded}, format="json")

        assert response.status_code == 200, response.data
        assert self.rows(problem) == []
        assert client.get(url).data["hints"] == loaded

    def test_a_hint_that_is_off_but_filled_in_is_stored(self, admin_user, instructor):
        problem = EiplProblemFactory()
        client = client_for("admin", admin_user, instructor)
        content = {"mappings": [{"from": "x", "to": "count"}]}
        response = client.put(
            f"/api/admin/problems/{problem.slug}/hints/",
            {
                "hints": [
                    {"type": "variable_fade", "is_enabled": False, "content": content}
                ]
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        (row,) = self.rows(problem)
        assert (row["content"], row["is_enabled"]) == (content, False)

    def test_a_stored_hint_can_be_emptied(self, admin_user, instructor):
        problem = EiplProblemFactory()
        ProblemHintFactory(
            problem=problem,
            hint_type="variable_fade",
            is_enabled=True,
            content={"mappings": [{"from": "x", "to": "count"}]},
        )
        client = client_for("admin", admin_user, instructor)
        response = client.put(
            f"/api/admin/problems/{problem.slug}/hints/",
            {
                "hints": [
                    {
                        "type": "variable_fade",
                        "is_enabled": False,
                        "content": {"mappings": []},
                    }
                ]
            },
            format="json",
        )
        assert response.status_code == 200, response.data
        (row,) = self.rows(problem)
        assert (row["content"], row["is_enabled"]) == ({"mappings": []}, False)
