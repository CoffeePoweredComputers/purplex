"""Python, Java and C fit inside the celery-demo worker's sandbox limits.

The demo worker (config/docker/production.yml, service ``celery-demo``) runs
with less memory, CPU and time than the main worker. A JVM or a C compile
that does not fit would fail every demo submission in that language, so each
language's harness runs here under exactly the limits the compose file sets,
with the demo pool size. Marked ``docker_sandbox`` like the rest of this
directory: run with ``pytest -m docker_sandbox``.
"""

from unittest.mock import patch

import pytest
from django.conf import settings

from purplex.problems_app.services.docker_execution_service import (
    DockerExecutionService,
)
from tests.sandbox import test_c_sandbox, test_java_sandbox
from tests.unit.test_demo_queue import PRODUCTION_COMPOSE, _compose_services

pytestmark = pytest.mark.docker_sandbox


def demo_limits() -> dict:
    env = _compose_services(PRODUCTION_COMPOSE)["celery-demo"]["env"]
    return {
        "MAX_EXECUTION_TIME": int(env["CODE_EXEC_MAX_TIME"]),
        "COMPILE_TIMEOUT": int(env["CODE_EXEC_COMPILE_TIMEOUT"]),
        "MAX_MEMORY": env["CODE_EXEC_MAX_MEMORY"],
        "MAX_CPU_PERCENT": int(env["CODE_EXEC_MAX_CPU"]),
        "POOL_ENABLED": True,
        "POOL_SIZE": int(env["DOCKER_POOL_SIZE"]),
        "POOL_HEALTH_CHECK_INTERVAL": 3600,
        "LOG_EXECUTIONS": False,
    }


@pytest.fixture(scope="module")
def service():
    try:
        import docker

        client = docker.from_env()
        client.ping()
    except Exception as error:  # noqa: BLE001 - any failure means no Docker
        pytest.skip(f"Docker is not available: {error}")
    image = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        pytest.skip(f"Sandbox image {image} is missing (build_sandbox_image)")
    finally:
        client.close()

    with patch.dict(settings.CODE_EXECUTION, demo_limits()):
        svc = DockerExecutionService()
    yield svc
    svc.close()


def _all_pass(result):
    assert result["success"] is True, result
    assert [row["isSuccessful"] for row in result["results"]] == [True, True]


def test_limits_are_the_demo_ones():
    limits = demo_limits()
    assert limits["MAX_MEMORY"] == "128m"
    assert limits["POOL_SIZE"] == 2


@pytest.mark.parametrize("_round", [1, 2])
def test_python(service, _round):
    _all_pass(
        service.test_solution(
            test_java_sandbox.PYTHON_CORRECT,
            "mystery",
            test_java_sandbox.TEST_CASES,
            enforce_rate_limit=False,
        )
    )


@pytest.mark.parametrize("_round", [1, 2])
def test_java_compiles_and_runs(service, _round):
    _all_pass(
        service.test_solution(
            test_java_sandbox.CORRECT,
            "mystery",
            test_java_sandbox.TEST_CASES,
            enforce_rate_limit=False,
            language="java",
            signature=test_java_sandbox.SIGNATURE,
        )
    )


@pytest.mark.parametrize("_round", [1, 2])
def test_c_compiles_and_runs(service, _round):
    _all_pass(
        service.test_solution(
            test_c_sandbox.CORRECT,
            "mystery",
            test_c_sandbox.TEST_CASES,
            enforce_rate_limit=False,
            language="c",
            signature=test_c_sandbox.SIGNATURE,
        )
    )
