"""Seed the demo embeds the cross-site Playwright tests frame (e2e/embed/).

Runs AFTER seed_e2e_data, whose problems it embeds. Creates the problem set
``e2e-embed`` (linked to no course) holding those problems, and one embed per
problem with a fixed ``public_id`` the tests know (``e2e-eipl``, ...), plus an
inactive one, the SPLICE-mode embeds (``e2e-splice-...``), the PrairieLearn
ones (``e2e-pl-...`` for the pl-mock page, ``example-...`` for the example
course in the PrairieLearn container) and the LTI ones (``e2e-lti-...`` for
the mock platform). Idempotent.

Also deletes every demo counter (``demo:*`` in the rate-limit Redis, db 2),
so each E2E run starts with fresh caps: the per-visitor counters are keyed by
user id, and a re-created database hands out the same ids again.
"""

import redis
from django.core.management.base import BaseCommand, CommandError

from purplex.config.environment import config

# public_id -> (problem slug, active)
E2E_EMBEDS = {
    "e2e-eipl": ("e2e-eipl-1", True),
    "e2e-debugfix": ("e2e-debugfix-1", True),
    "e2e-c-debugfix": ("e2e-c-debugfix-1", True),
    # Used by the burst test (scripts/embed_burst.py), not by Playwright.
    "e2e-java-debugfix": ("e2e-java-debugfix-1", True),
    "e2e-probeable": ("e2e-probeable-code-1", True),
    "e2e-inactive": ("e2e-eipl-1", False),
    # One embed per remaining problem type and language, for the layout
    # tests and the by-hand look at every type in the embed.
    "e2e-mcq": ("e2e-mcq-1", True),
    "e2e-prompt-image": ("e2e-prompt-1", True),
    "e2e-prompt-terminal": ("e2e-prompt-terminal-1", True),
    "e2e-prompt-table": ("e2e-prompt-table-1", True),
    "e2e-probeable-spec": ("e2e-probeable-spec-1", True),
    "e2e-probeable-refill": ("e2e-probeable-refill", True),
    "e2e-probeable-reminder": ("e2e-probeable-reminder", True),
    "e2e-refute": ("e2e-refute-1", True),
    "e2e-java-eipl": ("e2e-java-eipl-1", True),
    "e2e-java-prompt": ("e2e-java-prompt-1", True),
    "e2e-c-eipl": ("e2e-c-eipl-1", True),
    "e2e-java-probeable": ("e2e-java-probeable-code-1", True),
    "e2e-c-probeable": ("e2e-c-probeable-code-1", True),
    "e2e-java-probeable-spec": ("e2e-java-probeable-spec-1", True),
    "e2e-c-probeable-spec": ("e2e-c-probeable-spec-1", True),
    "e2e-java-refute": ("e2e-java-refute-1", True),
    "e2e-c-refute": ("e2e-c-refute-1", True),
}

# SPLICE-mode embeds (e2e/embed/splice.spec.ts): public_id -> problem slug.
E2E_SPLICE_EMBEDS = {
    "e2e-splice-debugfix": "e2e-debugfix-1",
    "e2e-splice-mcq": "e2e-mcq-1",
}

# PrairieLearn-mode embeds (e2e/embed/prairielearn.spec.ts): public_id ->
# problem slug.
E2E_PL_EMBEDS = {
    "e2e-pl-debugfix": "e2e-debugfix-1",
    "e2e-pl-eipl": "e2e-eipl-1",
}
# The pl-mock host page (e2e/embed/host/pl-mock.html) is the only origin that
# may frame them. The key is for the local/CI test stack only: this command
# refuses to run outside development.
E2E_PL_ORIGIN = "http://127.0.0.1:9000"
E2E_PL_KEY_ID = "e2e-pl-key"
E2E_PL_SECRET = (
    "e2e-only-prairielearn-secret-not-for-production"  # pragma: allowlist secret
)

# The example PrairieLearn course (integrations/prairielearn/example-course)
# run in the PrairieLearn container (e2e/prairielearn/): its questions name
# these embeds, and PrairieLearn serves them from http://localhost:3000.
# A second integration, so the pl-mock origin above cannot frame them.
E2E_PL_DOCKER_EMBEDS = {
    "example-debug-fix": "e2e-debugfix-1",
    "example-eipl": "e2e-eipl-1",
}
E2E_PL_DOCKER_ORIGIN = "http://localhost:3000"
E2E_PL_DOCKER_KEY_ID = "e2e-pl-docker-key"
E2E_PL_DOCKER_SECRET = (
    "e2e-only-prairielearn-docker-secret-not-for-production"  # pragma: allowlist secret
)

# LTI-mode embeds (e2e/embed/lti.spec.ts): public_id -> problem slug. The mock
# platform (e2e/embed/ltiPlatform.ts) runs on plain http, so the stack needs
# LTI_ALLOW_HTTP_PLATFORMS.
E2E_LTI_EMBEDS = {
    "e2e-lti-debugfix": "e2e-debugfix-1",
    "e2e-lti-eipl": "e2e-eipl-1",
    "e2e-lti-mcq": "e2e-mcq-1",
}
E2E_LTI_ISSUER = "https://canvas.mock.example"
E2E_LTI_CLIENT_ID = "10000000000001"
E2E_LTI_DEPLOYMENT_ID = "1:mock"
E2E_LTI_COURSE_ORIGIN = "http://127.0.0.1:9002"
E2E_LTI_SSO_ORIGIN = "http://127.0.0.1:9003"

E2E_EMBED_PROBLEM_SET = "e2e-embed"


class Command(BaseCommand):
    help = "Seeds the demo embeds for the embed Playwright tests"

    def handle(self, *args, **options):
        if not config.is_development:
            raise CommandError("E2E embeds can only be seeded in development.")

        from django.contrib.auth.models import User

        from purplex.embed.models import (
            Embed,
            EmbedMode,
            LtiDeployment,
            LtiRegistration,
            PrairieLearnIntegration,
            PrairieLearnKey,
        )
        from purplex.problems_app.models import (
            Problem,
            ProblemSet,
            ProblemSetMembership,
        )

        try:
            admin = User.objects.get(username="admin")
        except User.DoesNotExist as error:
            raise CommandError("Run create_test_users first.") from error

        slugs = sorted(
            {slug for slug, _ in E2E_EMBEDS.values()}
            | set(E2E_SPLICE_EMBEDS.values())
            | set(E2E_PL_EMBEDS.values())
            | set(E2E_PL_DOCKER_EMBEDS.values())
            | set(E2E_LTI_EMBEDS.values())
        )
        problems = {p.slug: p for p in Problem.objects.filter(slug__in=slugs)}
        missing = [slug for slug in slugs if slug not in problems]
        if missing:
            raise CommandError(f"Run seed_e2e_data first (missing {missing}).")

        problem_set, _ = ProblemSet.objects.get_or_create(
            slug=E2E_EMBED_PROBLEM_SET,
            defaults={
                "title": "E2E Embeds",
                "description": "Problems the embed E2E tests frame",
                "is_public": False,
                "created_by": admin,
            },
        )
        for order, slug in enumerate(slugs):
            ProblemSetMembership.objects.get_or_create(
                problem_set=problem_set,
                problem=problems[slug],
                defaults={"order": order},
            )

        integrations = {}
        for name, origin, key_id, secret in (
            ("E2E PrairieLearn", E2E_PL_ORIGIN, E2E_PL_KEY_ID, E2E_PL_SECRET),
            (
                "E2E PrairieLearn container",
                E2E_PL_DOCKER_ORIGIN,
                E2E_PL_DOCKER_KEY_ID,
                E2E_PL_DOCKER_SECRET,
            ),
        ):
            integrations[name], _ = PrairieLearnIntegration.objects.update_or_create(
                name=name,
                defaults={
                    "allowed_origins": origin,
                    "active": True,
                    "created_by": admin,
                },
            )
            PrairieLearnKey.objects.update_or_create(
                key_id=key_id,
                defaults={
                    "integration": integrations[name],
                    "secret": secret,
                    "label": "E2E",
                    "active": True,
                },
            )

        lti_registration, _ = LtiRegistration.objects.update_or_create(
            issuer=E2E_LTI_ISSUER,
            client_id=E2E_LTI_CLIENT_ID,
            defaults={
                "name": "E2E mock Canvas",
                "auth_login_url": f"{E2E_LTI_SSO_ORIGIN}/authorize",
                "auth_token_url": f"{E2E_LTI_SSO_ORIGIN}/token",
                "key_set_url": f"{E2E_LTI_SSO_ORIGIN}/jwks",
                "allowed_origins": E2E_LTI_COURSE_ORIGIN,
                "active": True,
                "created_by": admin,
            },
        )
        LtiDeployment.objects.update_or_create(
            registration=lti_registration,
            deployment_id=E2E_LTI_DEPLOYMENT_ID,
            defaults={"label": "E2E", "active": True},
        )

        embeds = [
            (public_id, slug, active, EmbedMode.DEMO)
            for public_id, (slug, active) in E2E_EMBEDS.items()
        ] + [
            (public_id, slug, True, EmbedMode.SPLICE)
            for public_id, slug in E2E_SPLICE_EMBEDS.items()
        ]
        pl_embeds = [
            (public_id, slug, integrations["E2E PrairieLearn"])
            for public_id, slug in E2E_PL_EMBEDS.items()
        ] + [
            (public_id, slug, integrations["E2E PrairieLearn container"])
            for public_id, slug in E2E_PL_DOCKER_EMBEDS.items()
        ]
        embeds += [
            (public_id, slug, True, EmbedMode.PL) for public_id, slug, _ in pl_embeds
        ]
        embeds += [
            (public_id, slug, True, EmbedMode.LTI)
            for public_id, slug in E2E_LTI_EMBEDS.items()
        ]
        integration_of = {public_id: pl for public_id, _, pl in pl_embeds}
        for public_id, slug, active, mode in embeds:
            _, created = Embed.objects.update_or_create(
                public_id=public_id,
                defaults={
                    "mode": mode,
                    "problem": problems[slug],
                    "problem_set": problem_set,
                    "pl_integration": integration_of.get(public_id),
                    "lti_registration": (
                        lti_registration if mode == EmbedMode.LTI else None
                    ),
                    "active": active,
                    "label": "E2E",
                    "created_by": admin,
                },
            )
            state = "Created" if created else "Updated"
            self.stdout.write(
                f"  {state} Embed {public_id} -> {slug} ({mode}, active={active})"
            )

        self._reset_demo_counters()

    def _reset_demo_counters(self) -> None:
        from purplex.embed.services.demo_limits import KEY_PREFIX
        from purplex.utils.redis_client import get_rate_limit_client

        client = get_rate_limit_client()
        try:
            keys = list(client.scan_iter(match=f"{KEY_PREFIX}*", count=500))
            if keys:
                client.delete(*keys)
        except redis.RedisError as error:
            raise CommandError(f"Cannot reset the demo counters: {error}") from error
        self.stdout.write(f"  Deleted {len(keys)} demo counter(s)")
