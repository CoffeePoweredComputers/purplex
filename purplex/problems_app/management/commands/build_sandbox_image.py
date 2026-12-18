"""Build the code-execution sandbox image through the configured Docker daemon.

Usage:
    python manage.py build_sandbox_image

The image is built from ``docker/sandbox`` and tagged with
``CODE_EXECUTION["DOCKER_IMAGE"]``. The Docker daemon comes from the
environment (``DOCKER_HOST``), the same one ``DockerExecutionService`` uses;
in production that is the docker-in-docker service, so CD runs this command
inside the app container on every deploy.

The tag is versioned on purpose: a daemon that already holds an image under
a tag keeps using it, so a changed Dockerfile ships with a new tag.
"""

from pathlib import Path

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError
from docker.errors import DockerException

import docker

# Seconds the Docker client waits for the daemon. A build streams its log, but
# a single step (apt-get install, the javac CDS training run) can be silent for
# a long time on a slow host.
DOCKER_CLIENT_TIMEOUT = 900


class Command(BaseCommand):
    help = (
        "Build the sandbox image (CODE_EXECUTION['DOCKER_IMAGE']) from docker/sandbox"
    )

    def handle(self, *args, **options):
        tag = settings.CODE_EXECUTION["DOCKER_IMAGE"]
        context = Path(settings.BASE_DIR) / "docker" / "sandbox"
        if not (context / "Dockerfile").is_file():
            raise CommandError(f"No Dockerfile in {context}")

        self.stdout.write(f"Building {tag} from {context}")
        client = None
        try:
            client = docker.from_env(timeout=DOCKER_CLIENT_TIMEOUT)
            for chunk in client.api.build(
                path=str(context), tag=tag, rm=True, forcerm=True, decode=True
            ):
                if "error" in chunk:
                    raise CommandError(
                        f"Building {tag} failed: {chunk['error'].strip()}"
                    )
                if "stream" in chunk:
                    self.stdout.write(chunk["stream"], ending="")
            # A build that ends without an error line still has to leave the tag.
            image = client.images.get(tag)
        except DockerException as e:
            raise CommandError(f"Building {tag} failed: {e}") from e
        finally:
            if client is not None:
                client.close()

        self.stdout.write(self.style.SUCCESS(f"Built {tag} ({image.short_id})"))
