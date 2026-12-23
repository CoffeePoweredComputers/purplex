"""One way to run an oracle, and one way to run code in Docker.

- Only services/oracle_service.py starts an oracle; everything else calls
  OracleService.call, so the limits and the two slot pools always apply.
- Only services/docker_execution_service.py runs anything in a container.

Static AST checks over purplex/, run with ``pytest -m architecture``.
"""

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.architecture]

PURPLEX = Path(__file__).resolve().parents[2] / "purplex"
SERVICES = "problems_app/services"

# Names whose use starts an oracle, or a program in a container.
ORACLE_RUNNERS = {
    "run_oracle_sandboxed",
    "run_oracle_in_container",
    "run_python_oracle",
    "run_python_child",
    "run_call",
}
CONTAINER_CALLS = {"exec_run", "exec_create", "exec_start"}
CONTAINERS_METHODS = {"run", "create"}

ORACLE_ALLOWED = {
    f"{SERVICES}/oracle_service.py",
    # Defines run_oracle_sandboxed / run_call and run_python_child.
    f"{SERVICES}/oracle_sandbox.py",
    f"{SERVICES}/docker_execution_service.py",
    # Compares the two transports; deleted with the process transport.
    "problems_app/management/commands/oracle_parity_check.py",
}

# Callers that still start the oracle themselves. Issue #278 moves them to
# OracleService.call; test_pending_callers_are_not_stale then fails until the
# entry is removed here. Never add one.
PENDING_ORACLE_CALLERS = {
    f"{SERVICES}/probe_service.py",
    "problems_app/handlers/refute/handler.py",
}


def oracle_uses(tree: ast.AST) -> set[str]:
    """Runner names a module imports, reads or calls."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, ast.Name):
            names.add(node.id)
    return names & ORACLE_RUNNERS


def container_uses(tree: ast.AST) -> set[str]:
    """Calls that run something in a container."""
    found = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Attribute):
            continue
        if node.attr in CONTAINER_CALLS:
            found.add(node.attr)
        elif (
            node.attr in CONTAINERS_METHODS
            and isinstance(node.value, ast.Attribute)
            and node.value.attr == "containers"
        ):
            found.add(f"containers.{node.attr}")
    return found


def modules_with(uses) -> set[str]:
    return {
        path.relative_to(PURPLEX).as_posix()
        for path in PURPLEX.rglob("*.py")
        if "node_modules" not in path.parts
        and uses(ast.parse(path.read_text(encoding="utf-8")))
    }


def test_only_the_oracle_service_starts_oracles():
    offenders = modules_with(oracle_uses) - ORACLE_ALLOWED - PENDING_ORACLE_CALLERS
    assert not offenders, f"Use OracleService.call instead: {sorted(offenders)}"


def test_pending_callers_are_not_stale():
    stale = PENDING_ORACLE_CALLERS - modules_with(oracle_uses)
    assert not stale, f"Remove from PENDING_ORACLE_CALLERS: {sorted(stale)}"


def test_only_the_docker_service_runs_containers():
    assert modules_with(container_uses) == {f"{SERVICES}/docker_execution_service.py"}


@pytest.mark.parametrize(
    ("source", "check"),
    [
        ("from x.oracle_sandbox import run_oracle_sandboxed", oracle_uses),
        ("import x\nx.oracle_sandbox.run_oracle_sandboxed()", oracle_uses),
        ("service.run_call(job, '')", oracle_uses),
        ("container.exec_run(['sh'])", container_uses),
        ("client.containers.run('image')", container_uses),
    ],
)
def test_the_checks_detect_a_violation(source, check):
    assert check(ast.parse(source))
