"""Only one module starts an oracle, and few talk to Docker.

Static checks: a second route to either would skip the limits, the demo pool
and the message rules that ``OracleService`` and ``DockerExecutionService``
apply.
"""

import ast
from pathlib import Path

import pytest

pytestmark = [pytest.mark.unit, pytest.mark.architecture]

ROOT = Path(__file__).resolve().parents[2] / "purplex"

# The process transport and its one caller.
ORACLE_RUNNERS = {
    "problems_app/services/oracle_sandbox.py",
    "problems_app/services/oracle_service.py",
}
# The execution service, and the operator tooling around its containers.
DOCKER_CLIENTS = {
    "problems_app/services/docker_execution_service.py",
    "problems_app/tasks/cleanup.py",
    "problems_app/management/commands/build_sandbox_image.py",
    "problems_app/management/commands/pool_status.py",
}


def modules():
    for path in sorted(ROOT.rglob("*.py")):
        if "node_modules" not in path.parts:
            yield (
                path.relative_to(ROOT).as_posix(),
                ast.parse(path.read_text(encoding="utf-8")),
            )


def imported(tree):
    """Dotted names a module imports: ``a.b`` and, for ``from a import b``, both."""
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                yield alias.name
        elif isinstance(node, ast.ImportFrom):
            yield node.module or ""
            for alias in node.names:
                yield f"{node.module or ''}.{alias.name}"


def test_only_the_oracle_service_starts_an_oracle():
    offenders = {
        name
        for name, tree in modules()
        if any("oracle_sandbox" in target.split(".") for target in imported(tree))
    }
    assert offenders <= ORACLE_RUNNERS


def test_docker_is_used_only_by_the_execution_service_and_its_tools():
    clients = {
        name
        for name, tree in modules()
        if any(target.split(".")[0] == "docker" for target in imported(tree))
    }
    assert clients == DOCKER_CLIENTS
