"""Tests for the build_sandbox_image management command (Docker client mocked)."""

from io import StringIO
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from django.conf import settings
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import override_settings
from docker.errors import DockerException, ImageNotFound

from purplex.problems_app.management.commands import build_sandbox_image

pytestmark = pytest.mark.unit

CONTEXT = Path(settings.BASE_DIR) / "docker" / "sandbox"


def _client(chunks):
    client = MagicMock()
    client.api.build.return_value = iter(chunks)
    client.images.get.return_value = MagicMock(short_id="sha256:abc123")
    return client


def _run(client):
    out = StringIO()
    with patch.object(
        build_sandbox_image.docker, "from_env", return_value=client
    ) as from_env:
        call_command("build_sandbox_image", stdout=out)
    return out.getvalue(), from_env


def test_builds_configured_tag_from_sandbox_context():
    client = _client(
        [{"stream": "Step 1/2 : FROM x\n"}, {"stream": "Successfully built 1\n"}]
    )

    output, from_env = _run(client)

    tag = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    from_env.assert_called_once_with(timeout=build_sandbox_image.DOCKER_CLIENT_TIMEOUT)
    client.api.build.assert_called_once_with(
        path=str(CONTEXT), tag=tag, rm=True, forcerm=True, decode=True
    )
    client.images.get.assert_called_once_with(tag)
    client.close.assert_called_once()
    assert "Step 1/2 : FROM x" in output
    assert f"Built {tag}" in output


def test_default_tag_is_versioned_not_latest():
    """A reused tag is never rebuilt by production's docker-in-docker daemon."""
    tag = settings.CODE_EXECUTION["DOCKER_IMAGE"]
    name, _, version = tag.rpartition(":")
    assert name and version and version != "latest"
    assert (CONTEXT / "Dockerfile").is_file()


@override_settings(CODE_EXECUTION={"DOCKER_IMAGE": "example/sandbox:99"})
def test_uses_tag_from_settings():
    client = _client([])

    _run(client)

    assert client.api.build.call_args.kwargs["tag"] == "example/sandbox:99"
    client.images.get.assert_called_once_with("example/sandbox:99")


def test_error_in_build_stream_fails():
    client = _client(
        [
            {"stream": "Step 4/12 : RUN apt-get install ...\n"},
            {"errorDetail": {"code": 100}, "error": "returned a non-zero code: 100"},
        ]
    )

    with pytest.raises(CommandError, match="non-zero code: 100"):
        _run(client)
    client.images.get.assert_not_called()
    client.close.assert_called_once()


def test_unreachable_daemon_fails():
    with (
        patch.object(
            build_sandbox_image.docker,
            "from_env",
            side_effect=DockerException("connection refused"),
        ),
        pytest.raises(CommandError, match="connection refused"),
    ):
        call_command("build_sandbox_image", stdout=StringIO())


def test_missing_image_after_build_fails():
    client = _client([{"stream": "done\n"}])
    client.images.get.side_effect = ImageNotFound("no such image")

    with pytest.raises(CommandError, match="no such image"):
        _run(client)
    client.close.assert_called_once()


def test_failure_exits_non_zero_from_the_command_line():
    """manage.py turns the CommandError into a non-zero exit, which fails CD."""
    client = _client([{"error": "boom"}])
    command = build_sandbox_image.Command(stdout=StringIO(), stderr=StringIO())

    with (
        patch.object(build_sandbox_image.docker, "from_env", return_value=client),
        pytest.raises(SystemExit) as exc,
    ):
        command.run_from_argv(["manage.py", "build_sandbox_image"])

    assert exc.value.code != 0


def test_missing_dockerfile_fails(tmp_path):
    with (
        override_settings(BASE_DIR=tmp_path),
        patch.object(build_sandbox_image.docker, "from_env") as from_env,
        pytest.raises(CommandError, match="No Dockerfile"),
    ):
        call_command("build_sandbox_image", stdout=StringIO())
    from_env.assert_not_called()
