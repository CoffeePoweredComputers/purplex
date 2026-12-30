"""Check that Purplex and an LTI platform can talk to each other."""

from collections.abc import Callable

from django.conf import settings
from django.core.exceptions import ImproperlyConfigured
from django.core.management.base import BaseCommand, CommandError

from purplex.embed.models import SCORE_SCOPE, LtiRegistration
from purplex.embed.repositories import LtiRepository
from purplex.embed.services import lti_ags, lti_http, lti_keys, lti_oidc, lti_service


class CheckFailed(Exception):
    pass


def _check_settings(registration: LtiRegistration) -> str:
    for name in ("DEMO_EMBED_ENABLED", "LTI_EMBED_ENABLED"):
        if not getattr(settings, name):
            raise CheckFailed(f"{name} is off")
    return f"on, at {lti_service.tool_url()}"


def _check_registration(registration: LtiRegistration) -> str:
    if not registration.active:
        raise CheckFailed("not active")
    deployments = registration.deployments.filter(active=True).count()
    if not deployments:
        raise CheckFailed("no active deployment: every launch is refused")
    return f"active, {deployments} active deployment(s)"


def _check_tool_key(registration: LtiRegistration) -> str:
    key = lti_keys.tool_key()
    if key is None:
        raise CheckFailed("LTI_TOOL_PRIVATE_KEY is not set: no grade can be sent")
    return f"key ID {key.kid}"


def _check_key_set(registration: LtiRegistration) -> str:
    return f"{len(lti_oidc.fetch_platform_keys(registration))} usable key(s)"


def _check_token(registration: LtiRegistration) -> str:
    token = lti_ags.request_access_token(registration)
    if token.scopes and SCORE_SCOPE not in token.scopes:
        raise CheckFailed("granted, but not for posting scores")
    return f"granted for posting scores, valid for {token.expires_in} s"


CHECKS: tuple[tuple[str, Callable[[LtiRegistration], str]], ...] = (
    ("LTI embeds", _check_settings),
    ("Registration", _check_registration),
    ("Purplex's key", _check_tool_key),
    ("Platform's key set", _check_key_set),
    ("Access token", _check_token),
)


class Command(BaseCommand):
    help = (
        "Check an LTI registration: the settings, the platform's key set and "
        "an access token for posting scores. Sends no grade and changes "
        "nothing. Run it after registering a platform and after a new key."
    )

    def add_arguments(self, parser):
        parser.add_argument("registration", help="Client ID, or the registration's ID")

    def handle(self, *args, registration, **options):
        found = LtiRepository.get_registration(registration)
        if found is None:
            raise CommandError(f"No LTI registration {registration!r}")
        self.stdout.write(f"{found} ({found.issuer})")
        failed = 0
        for name, check in CHECKS:
            try:
                self.stdout.write(f"  ok      {name}: {check(found)}")
            except (
                CheckFailed,
                ImproperlyConfigured,
                lti_ags.PlatformRefused,
                lti_http.PlatformAddressRefused,
                lti_http.PlatformUnavailable,
            ) as error:
                failed += 1
                self.stdout.write(f"  FAILED  {name}: {error}")
        if failed:
            raise CommandError(f"{failed} of {len(CHECKS)} checks failed")
