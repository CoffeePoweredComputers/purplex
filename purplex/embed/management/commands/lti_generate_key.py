"""Make the RSA key Purplex signs with as an LTI tool."""

import os

from django.core.management.base import BaseCommand, CommandError

from purplex.embed.services import lti_keys


class Command(BaseCommand):
    help = (
        "Write a new LTI tool key to a new file (readable only by you) as one "
        "LTI_TOOL_PRIVATE_KEY=... line for the environment file. The key is "
        "never printed."
    )

    def add_arguments(self, parser):
        parser.add_argument("path", help="File to create; must not exist")

    def handle(self, *args, path, **options):
        try:
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except OSError as error:
            raise CommandError(f"Cannot create {path}: {error.strerror}") from error
        pem = lti_keys.generate_private_key()
        with os.fdopen(descriptor, "w") as file:
            one_line = pem.strip().replace("\n", "\\n")
            file.write(f"LTI_TOOL_PRIVATE_KEY='{one_line}'\n")
        self.stdout.write(f"Wrote {path} (key ID {lti_keys.key_id(pem)})")
