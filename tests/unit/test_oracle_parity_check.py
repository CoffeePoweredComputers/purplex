"""The oracle_parity_check command, with the docker transport replaced."""

import io
from unittest.mock import patch

import pytest
from django.core.management import CommandError, call_command

from purplex.problems_app.management.commands import oracle_parity_check
from purplex.problems_app.management.commands.oracle_parity_check import canonical
from purplex.problems_app.services.oracle_service import run_python_oracle
from tests.factories import (
    EiplProblemFactory,
    ProbeableCodeProblemFactory,
    ProbeableSpecProblemFactory,
    RefuteProblemFactory,
    TestCaseFactory,
)

pytestmark = [pytest.mark.unit, pytest.mark.django_db]


@pytest.mark.parametrize(
    ("a", "b"),
    [
        (1, True),
        (1, 1.0),
        (0.0, -0.0),
        ((1,), [1]),
        ({1}, frozenset({1})),
        ({1}, {1.0}),
        ({1: "a"}, {True: "a"}),
        ({"a": 1, "b": 2}, {"b": 2, "a": 1}),
        ([1, [2]], [1, (2,)]),
        ("1", 1),
        (None, False),
    ],
)
def test_canonical_tells_types_apart(a, b):
    assert canonical(a) != canonical(b)
    assert canonical(a) == canonical(a)


def test_canonical_ignores_set_order():
    assert canonical({"a", "b", (1, 2)}) == canonical({(1, 2), "b", "a"})


@pytest.fixture
def problems():
    code = ProbeableCodeProblemFactory()
    TestCaseFactory(problem=code, inputs=[3], expected_output=6)
    TestCaseFactory(problem=code, inputs=[4], expected_output=8)
    spec = ProbeableSpecProblemFactory()
    TestCaseFactory(problem=spec, inputs=[3], expected_output=9)
    refute = RefuteProblemFactory(function_signature="f(x: int) -> int")
    other = EiplProblemFactory()
    TestCaseFactory(problem=other, inputs=[1])
    return code, spec, refute


def run(docker=None, **options):
    """Run the command; ``docker`` turns the process outcome into docker's."""
    calls = []

    def oracle(transport, code, name, args, limits):
        calls.append((transport, name, args))
        outcome = {"ok": True, "result": args["x"]}
        return docker(outcome) if transport == "docker" and docker else outcome

    out = io.StringIO()
    with patch.object(oracle_parity_check, "run_python_oracle", side_effect=oracle):
        try:
            call_command("oracle_parity_check", stdout=out, **options)
            error = None
        except CommandError as e:
            error = str(e)
    return out.getvalue(), error, calls


def test_every_stored_input_goes_through_both_transports(problems):
    out, error, calls = run()
    assert error is None
    assert "3 problems, 4 calls, 0 skipped, 0 differences" in out
    assert sorted(calls, key=repr) == sorted(
        (
            (transport, name, {"x": x})
            for transport in ("process", "docker")
            for name, x in [("mystery", 3), ("mystery", 4), ("discover", 3), ("f", -5)]
        ),
        key=repr,
    )


@pytest.mark.parametrize(
    "docker",
    [
        lambda outcome: {"ok": True, "result": float(outcome["result"])},
        lambda outcome: {"ok": False, "error_type": "SandboxError", "error": "x"},
    ],
    ids=["type", "failure"],
)
def test_a_difference_is_printed_and_fails(problems, docker):
    out, error, _ = run(docker)
    assert error == "3 problems, 4 calls, 0 skipped, 4 differences"
    assert f"{problems[0].slug}: mystery called with" in out
    assert "process: {'ok': True, 'result': 3}" in out
    assert "docker: " in out


def test_one_problem(problems):
    _, error, calls = run(slug=problems[1].slug)
    assert error is None
    assert [name for _, name, _ in calls] == ["discover", "discover"]
    assert run(slug="nope")[1] == "No such Python oracle problem: nope"


def test_inputs_that_do_not_fit_are_reported(problems):
    TestCaseFactory(problem=problems[1], inputs=[1, 2])
    out, error, _ = run(slug=problems[1].slug)
    assert error is None
    assert "skipped a test" in out
    assert "1 skipped" in out


def test_other_languages_are_left_out(problems):
    problem = ProbeableCodeProblemFactory(programming_language="java")
    assert run(slug=problem.slug)[1] == f"No such Python oracle problem: {problem.slug}"


def test_nothing_is_written(problems):
    from django.db import connection
    from django.test.utils import CaptureQueriesContext

    with CaptureQueriesContext(connection) as queries:
        run()
    assert queries.captured_queries
    assert all(q["sql"].startswith("SELECT") for q in queries.captured_queries)


def refute_with(code, signature="def square(x: int) -> int"):
    return RefuteProblemFactory(function_signature=signature, reference_solution=code)


def run_code():
    """Run the command; both transports really call the solution."""
    calls = []

    def oracle(transport, code, name, args, limits):
        calls.append((transport, name))
        return run_python_oracle("process", code, name, args, limits)

    out = io.StringIO()
    with patch.object(oracle_parity_check, "run_python_oracle", side_effect=oracle):
        try:
            call_command("oracle_parity_check", stdout=out)
            error = None
        except CommandError as e:
            error = str(e)
    return out.getvalue(), error, calls


def test_a_refute_problem_that_now_calls_another_function():
    """Refute called f for every "def" signature before OracleService."""
    refute_with("def f(x):\n    return x\ndef square(x):\n    return x * x")
    out, error, calls = run_code()
    assert calls == [("process", "f"), ("docker", "square")]
    assert "1 differences" in error
    assert "f was called" in out


def test_a_refute_problem_that_only_works_now():
    refute_with("def square(x):\n    return x * x")
    out, error, calls = run_code()
    assert error is None
    assert calls == [("process", "f"), ("process", "square"), ("docker", "square")]


def test_an_undefined_function_is_listed():
    problem = refute_with("def cube(x):\n    return x ** 3")
    out, error, _ = run_code()
    assert error is None
    assert f"{problem.slug}: square is not defined" in out
