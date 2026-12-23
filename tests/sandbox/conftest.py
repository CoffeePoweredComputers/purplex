"""Fixtures of the oracle suites (test_oracle_*.py)."""

from unittest.mock import patch

import pytest
from django.conf import settings

from purplex.problems_app.services.docker_service_factory import (
    cleanup_shared_service,
    get_shared_docker_service,
)
from tests.sandbox.test_java_sandbox import PRODUCTION_LIMITS


@pytest.fixture(scope="module")
def docker_oracle():
    """The worker's shared service, on real containers with production limits."""
    try:
        import docker

        client = docker.from_env()
        client.ping()
    except Exception as error:  # any failure means no Docker
        pytest.skip(f"Docker is not available: {error}")
    image = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    try:
        client.images.get(image)
    except docker.errors.ImageNotFound:
        pytest.skip(f"Sandbox image {image} is missing (build_sandbox_image)")
    finally:
        client.close()

    cleanup_shared_service()
    with patch.dict(settings.CODE_EXECUTION, PRODUCTION_LIMITS):
        service = get_shared_docker_service()
    yield service
    cleanup_shared_service()
