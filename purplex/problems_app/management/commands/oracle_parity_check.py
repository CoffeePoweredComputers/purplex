"""
Compare the two transports of Python oracles on the stored problems.

Read-only. Calls the reference solution of every Python Probeable Code,
Probeable Spec and Refute problem with the problem's stored test inputs (for
Refute also its known counterexample), once as a child process of this command
(``process``) and once in a sandbox container (``docker``), and prints every
input on which the outcomes differ. Exits with an error if any do.

Temporary: it goes away together with the ``process`` transport (issue #278).

Usage:
    python manage.py oracle_parity_check
    python manage.py oracle_parity_check --slug some-problem
"""

import json
from collections.abc import Iterator
from typing import Any

from django.core.management.base import BaseCommand, CommandError

from purplex.problems_app.handlers.refute.handler import reference_function_name
from purplex.problems_app.languages import DEFAULT_LANGUAGE
from purplex.problems_app.languages.signature import parse_function_signature
from purplex.problems_app.models import (
    ProbeableCodeProblem,
    ProbeableSpecProblem,
    RefuteProblem,
)
from purplex.problems_app.services.oracle_service import (
    oracle_limits,
    run_python_oracle,
)


def canonical(value: Any) -> Any:
    """``value`` with every type spelled out, so ``==`` also compares types.

    Plain equality takes 1, 1.0 and True for the same, and 0.0 and -0.0.
    """
    kind = type(value).__name__
    if isinstance(value, (list, tuple)):
        return (kind, [canonical(item) for item in value])
    if isinstance(value, (set, frozenset)):
        return (kind, sorted(repr(canonical(item)) for item in value))
    if isinstance(value, dict):
        return (kind, [(canonical(k), canonical(v)) for k, v in value.items()])
    return (kind, repr(value))


def stored_calls(problem: Any) -> Iterator[dict[str, Any] | None]:
    """Arguments of each stored test, by name; None where they do not fit."""
    names = [p["name"] for p in parse_function_signature(problem.function_signature)]
    for test_case in problem.test_cases.all():
        inputs = test_case.inputs
        if not isinstance(inputs, list) or len(inputs) != len(names):
            yield None
        else:
            yield dict(zip(names, inputs, strict=True))
    counterexample = getattr(problem, "expected_counterexample", None)
    if isinstance(counterexample, dict) and counterexample:
        yield counterexample


class Command(BaseCommand):
    help = "Compare Python oracles between the process and docker transports"

    def add_arguments(self, parser):
        parser.add_argument("--slug", help="Check only this problem")

    def handle(self, *args, **options):
        limits = oracle_limits()
        problems = calls = differences = skipped = 0
        for model in (ProbeableCodeProblem, ProbeableSpecProblem, RefuteProblem):
            found = model.objects.filter(programming_language=DEFAULT_LANGUAGE)
            if options["slug"]:
                found = found.filter(slug=options["slug"])
            for problem in found.order_by("slug").prefetch_related("test_cases"):
                problems += 1
                for call in stored_calls(problem):
                    if call is None:
                        skipped += 1
                        self.stdout.write(
                            f"{problem.slug}: skipped a test whose inputs do not "
                            "match the signature"
                        )
                        continue
                    calls += 1
                    if not self._same(problem, call, limits):
                        differences += 1

        if options["slug"] and not problems:
            raise CommandError(f"No such Python oracle problem: {options['slug']}")
        summary = (
            f"{problems} problems, {calls} calls, {skipped} skipped, "
            f"{differences} differences"
        )
        if differences:
            raise CommandError(summary)
        self.stdout.write(self.style.SUCCESS(summary))

    def _same(self, problem: Any, call: dict[str, Any], limits: dict) -> bool:
        # The function students' probes and counterexamples call.
        name = (
            reference_function_name(problem)
            if isinstance(problem, RefuteProblem)
            else problem.function_name
        )
        outcomes = {
            transport: run_python_oracle(
                transport, problem.reference_solution, name, call, limits
            )
            for transport in ("process", "docker")
        }
        if canonical(outcomes["process"]) == canonical(outcomes["docker"]):
            return True
        self.stdout.write(
            self.style.ERROR(f"{problem.slug}: {name} called with {json.dumps(call)}")
        )
        for transport, outcome in outcomes.items():
            self.stdout.write(f"  {transport}: {outcome!r}")
        return False
