"""Seed the LTI embeds that the local Canvas opens (e2e/canvas/).

Runs AFTER seed_e2e_data, whose problems it embeds, and after
``e2e/canvas/canvas.sh provision``, whose ``provision.json`` says which client
ID and deployment Canvas gave Purplex. Creates the registration, its
deployment, the problem set ``e2e-canvas`` (linked to no course) and one embed
per assignment of that course (``canvas-...``). Idempotent.

Adds one problem of its own, ``e2e-canvas-eipl-1``: with the mock AI every
explanation has two segments, and this problem accepts one, so a right answer
is shown as half right (it explains line by line).
"""

import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError

from purplex.config.environment import config

# public_id -> problem slug. Keep in step with ASSIGNMENTS in
# e2e/canvas/provision.py.
CANVAS_EMBEDS = {
    "canvas-debugfix": "e2e-debugfix-1",
    "canvas-eipl": "e2e-canvas-eipl-1",
    "canvas-mcq": "e2e-mcq-1",
    "canvas-refute": "e2e-refute-1",
}
LOW_LEVEL_EIPL = "e2e-canvas-eipl-1"
CANVAS_PROBLEM_SET = "e2e-canvas"
REGISTRATION_NAME = "Local Canvas"


class Command(BaseCommand):
    help = "Seeds the registration and embeds for the local Canvas (e2e/canvas/)"

    def add_arguments(self, parser):
        parser.add_argument(
            "provision",
            type=Path,
            help="provision.json, as canvas.sh provision wrote it",
        )

    def handle(self, *args, provision: Path, **options):
        if not config.is_development:
            raise CommandError("E2E embeds can only be seeded in development.")

        from django.contrib.auth.models import User

        from purplex.embed.models import (
            Embed,
            EmbedMode,
            LtiDeployment,
            LtiRegistration,
        )
        from purplex.problems_app.models import (
            Problem,
            ProblemSet,
            ProblemSetMembership,
        )

        canvas = self._read(provision)
        try:
            admin = User.objects.get(username="admin")
        except User.DoesNotExist as error:
            raise CommandError("Run create_test_users first.") from error
        self._seed_low_level_eipl(admin)
        slugs = sorted(CANVAS_EMBEDS.values())
        problems = {p.slug: p for p in Problem.objects.filter(slug__in=slugs)}
        missing = [slug for slug in slugs if slug not in problems]
        if missing:
            raise CommandError(f"Run seed_e2e_data first (missing {missing}).")

        url = canvas["canvas_url"]
        registration, _ = LtiRegistration.objects.update_or_create(
            issuer=canvas["issuer"],
            client_id=canvas["client_id"],
            defaults={
                "name": REGISTRATION_NAME,
                "auth_login_url": f"{url}/api/lti/authorize_redirect",
                "auth_token_url": f"{url}/login/oauth2/token",
                "key_set_url": f"{url}/api/lti/security/jwks",
                "allowed_origins": url,
                "active": True,
                "created_by": admin,
            },
        )
        LtiDeployment.objects.update_or_create(
            registration=registration,
            deployment_id=canvas["deployment_id"],
            defaults={"label": "E2E course", "active": True},
        )
        self.stdout.write(f"  Registration {registration} ({registration.client_id})")

        problem_set, _ = ProblemSet.objects.get_or_create(
            slug=CANVAS_PROBLEM_SET,
            defaults={
                "title": "E2E Canvas",
                "description": "Problems the local Canvas opens",
                "is_public": False,
                "created_by": admin,
            },
        )
        for order, (public_id, slug) in enumerate(CANVAS_EMBEDS.items()):
            ProblemSetMembership.objects.get_or_create(
                problem_set=problem_set,
                problem=problems[slug],
                defaults={"order": order},
            )
            Embed.objects.update_or_create(
                public_id=public_id,
                defaults={
                    "mode": EmbedMode.LTI,
                    "problem": problems[slug],
                    "problem_set": problem_set,
                    "lti_registration": registration,
                    "active": True,
                    "label": "E2E Canvas",
                    "created_by": admin,
                },
            )
            self.stdout.write(f"  Embed {public_id} -> {slug}")

    @staticmethod
    def _read(path: Path) -> dict:
        try:
            canvas = json.loads(path.read_text())
        except (OSError, ValueError) as error:
            raise CommandError(
                f"{path} is not readable ({error}). Run e2e/canvas/canvas.sh "
                "provision first."
            ) from error
        needed = {"canvas_url", "issuer", "client_id", "deployment_id", "assignments"}
        missing = sorted(needed - canvas.keys())
        if missing:
            raise CommandError(f"{path} has no {', '.join(missing)}: provision again.")
        unknown = sorted(set(canvas["assignments"]) - CANVAS_EMBEDS.keys())
        if unknown:
            raise CommandError(f"No embed is known for the assignments {unknown}.")
        return canvas

    @staticmethod
    def _seed_low_level_eipl(admin) -> None:
        from purplex.problems_app.models import EiplProblem, TestCase

        problem, _ = EiplProblem.objects.get_or_create(
            slug=LOW_LEVEL_EIPL,
            defaults={
                "title": "E2E Canvas: Sum of List in One Thought",
                "description": "Explain what this function does in plain language.",
                "function_signature": "def sum_list(numbers: list[int]) -> int",
                "function_name": "sum_list",
                "reference_solution": (
                    "def sum_list(numbers):\n"
                    "    total = 0\n"
                    "    for n in numbers:\n"
                    "        total += n\n"
                    "    return total"
                ),
                "segmentation_config": {"enabled": True},
                "segmentation_threshold": 1,
                "requires_highlevel_comprehension": True,
                "difficulty": "beginner",
                "is_active": True,
                "created_by": admin,
            },
        )
        for order, (numbers, total) in enumerate([([1, 2, 3], 6), ([10, 20], 30)]):
            TestCase.objects.get_or_create(
                problem=problem,
                inputs=[numbers],
                expected_output=total,
                defaults={
                    "is_sample": True,
                    "is_hidden": False,
                    "order": order,
                    "description": f"sum_list({numbers}) = {total}",
                },
            )
