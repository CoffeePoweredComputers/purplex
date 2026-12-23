"""An embed: one problem that outside sites may frame at /embed/<public_id>/."""

import re
import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class EmbedMode(models.TextChoices):
    """Who the visitors are and who may frame the page.

    DEMO and SPLICE have anonymous visitors (see ANONYMOUS_MODES). PL
    visitors are identified PrairieLearn students (signed launch, see
    ``purplex/embed/pl_protocol.py``). LTI is a later phase.
    """

    DEMO = "demo", "Anonymous demo"
    SPLICE = "splice", "SPLICE"
    PL = "pl", "PrairieLearn"
    LTI = "lti", "LTI 1.3"


# Modes whose visitors are anonymous: each gets a throwaway account with
# ``account_kind="demo"`` (excluded from research export and analytics,
# purged after DEMO_RETENTION_DAYS) and every demo cap, queue and limit
# applies. A SPLICE host gives no signed identity or score, so a SPLICE
# visitor is exactly a demo visitor; the modes differ only in who may frame
# the page (``purplex.embed.views.embed_frame_ancestors``).
ANONYMOUS_MODES = frozenset({EmbedMode.DEMO, EmbedMode.SPLICE})

# Modes whose visitors may submit: every one of them records submissions
# under the embed's problem set.
RECORDED_MODES = ANONYMOUS_MODES | {EmbedMode.PL}


def generate_public_id() -> str:
    """A random, URL-safe id (128 bits): unguessable, so embeds are opt-in."""
    return secrets.token_urlsafe(16)


class Embed(models.Model):
    """Opt-in, revocable permission to embed one problem.

    The owner creates and deactivates embeds in the Django admin. A visitor
    token names the embed by ``public_id``; deactivating the embed revokes
    every token issued for it.
    """

    public_id = models.CharField(
        max_length=32, unique=True, default=generate_public_id, editable=False
    )
    mode = models.CharField(
        max_length=16, choices=EmbedMode.choices, default=EmbedMode.DEMO
    )
    problem = models.ForeignKey(
        "problems_app.Problem", on_delete=models.CASCADE, related_name="embeds"
    )
    # Every Submission row needs a problem set (submissions_submission.
    # problem_set_id is NOT NULL), so a demo or SPLICE embed names the set its
    # visitors' submissions are recorded under. Visitors never choose it, and see no
    # other problem of it. Nullable for the later modes.
    problem_set = models.ForeignKey(
        "problems_app.ProblemSet",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="embeds",
    )
    # The PrairieLearn integration whose keys sign this embed's launches
    # (PL mode only).
    pl_integration = models.ForeignKey(
        "embed.PrairieLearnIntegration",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="embeds",
        verbose_name="PrairieLearn integration",
    )
    active = models.BooleanField(default=True)
    label = models.CharField(
        max_length=200, blank=True, help_text="Where this embed is used (notes)"
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-created_at"]

    def clean(self) -> None:
        """A demo, SPLICE or PrairieLearn embed needs a problem set that
        contains its problem; a PrairieLearn embed also needs an integration,
        and only a PrairieLearn embed may have one."""
        super().clean()
        if self.mode == EmbedMode.PL and self.pl_integration_id is None:
            raise ValidationError(
                {"pl_integration": "A PrairieLearn embed needs an integration."}
            )
        if self.mode != EmbedMode.PL and self.pl_integration_id is not None:
            raise ValidationError(
                {"pl_integration": "Only a PrairieLearn embed has an integration."}
            )
        if self.mode not in RECORDED_MODES or self.problem_id is None:
            return
        if self.problem_set_id is None:
            raise ValidationError(
                {
                    "problem_set": "This embed needs a problem set containing "
                    "its problem (submissions are recorded under it)."
                }
            )
        if not self.problem_set.problems.filter(pk=self.problem_id).exists():
            raise ValidationError(
                {"problem_set": "The problem set does not contain this problem."}
            )

    def __str__(self) -> str:
        return f"{self.label or self.public_id} ({self.mode})"


# ─── PrairieLearn ──────────────────────────────────────────────────────────

_ORIGIN_RE = re.compile(r"^(https|http)://[A-Za-z0-9.-]+(:\d{1,5})?$")
# Plain http is accepted only for these hosts (local PrairieLearn).
_LOCAL_HOSTS = ("localhost", "127.0.0.1")


def parse_origins(text: str) -> list[str]:
    """The origins of an integration, one per line, blank lines ignored."""
    return [line.strip().rstrip("/") for line in text.splitlines() if line.strip()]


def validate_origins(text: str) -> None:
    """Each line is ``https://host[:port]`` (``http://`` only for localhost)."""
    origins = parse_origins(text)
    if not origins:
        raise ValidationError("Give at least one origin.")
    for origin in origins:
        match = _ORIGIN_RE.match(origin)
        if not match:
            raise ValidationError(f"{origin!r} is not an origin (https://host[:port]).")
        host = origin.split("://", 1)[1].split(":", 1)[0]
        if match.group(1) == "http" and host not in _LOCAL_HOSTS:
            raise ValidationError(f"{origin!r}: use https (http only for localhost).")


def generate_key_id() -> str:
    """A short public key id (``kid``), named in every signed token."""
    return secrets.token_urlsafe(9)


def generate_key_secret() -> str:
    """A shared secret (256 bits), shown once in the admin."""
    return secrets.token_urlsafe(32)


class PrairieLearnIntegration(models.Model):
    """One PrairieLearn course (or server) that may frame PL embeds.

    Its keys sign the launches (PrairieLearn to Purplex) and the score tokens
    (Purplex to PrairieLearn); its origins are the only pages that may frame
    its embeds. Deactivating it refuses every new launch and every token of
    its visitors.
    """

    name = models.CharField(max_length=200)
    allowed_origins = models.TextField(
        validators=[validate_origins],
        help_text="Origins of the PrairieLearn pages that frame the embeds, "
        "one per line, e.g. https://us.prairielearn.com",
    )
    active = models.BooleanField(default=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="+",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "PrairieLearn integration"

    @property
    def origins(self) -> list[str]:
        return parse_origins(self.allowed_origins)

    def __str__(self) -> str:
        return self.name


class PrairieLearnKey(models.Model):
    """A shared secret of an integration, named by ``key_id`` in tokens.

    Rotation: add a key, give it to the PrairieLearn course, then deactivate
    the old one. The secret is generated here, shown once when the key is
    created, and never sent to a browser.
    """

    integration = models.ForeignKey(
        PrairieLearnIntegration, on_delete=models.CASCADE, related_name="keys"
    )
    key_id = models.CharField(
        max_length=32, unique=True, default=generate_key_id, editable=False
    )
    secret = models.CharField(max_length=128, default=generate_key_secret)
    label = models.CharField(max_length=200, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "PrairieLearn key"

    def __str__(self) -> str:
        return f"{self.key_id} ({self.integration})"


class PrairieLearnAccount(models.Model):
    """The Purplex user of one PrairieLearn student in one integration.

    Created on the student's first verified launch (``account_kind="pl"``,
    no email, no password, no Firebase account) and never merged with any
    other account.
    """

    integration = models.ForeignKey(
        PrairieLearnIntegration, on_delete=models.PROTECT, related_name="accounts"
    )
    uid = models.CharField(max_length=255, help_text="PrairieLearn uid")
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="prairielearn_account",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "PrairieLearn account"
        constraints = [
            models.UniqueConstraint(
                fields=["integration", "uid"], name="embed_pl_account_unique_uid"
            )
        ]

    def __str__(self) -> str:
        return f"{self.uid} ({self.integration})"


class PrairieLearnLaunch(models.Model):
    """One verified launch: who, which variant, which question, when.

    The unique nonce makes every launch token usable once. The visitor's
    embed token names the launch; score tokens repeat its fields.
    """

    account = models.ForeignKey(
        PrairieLearnAccount, on_delete=models.CASCADE, related_name="launches"
    )
    embed = models.ForeignKey(Embed, on_delete=models.CASCADE, related_name="+")
    key = models.ForeignKey(PrairieLearnKey, on_delete=models.PROTECT, related_name="+")
    nonce = models.CharField(max_length=64, unique=True)
    variant = models.CharField(max_length=255)
    question = models.CharField(max_length=255, blank=True)
    course_instance = models.CharField(max_length=255, blank=True)
    assessment = models.CharField(max_length=255, blank=True)
    issued_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "PrairieLearn launch"

    def __str__(self) -> str:
        return f"{self.account} {self.variant} ({self.created_at:%Y-%m-%d %H:%M})"

    def claims(self) -> dict:
        """The launch's fields as ``pl_protocol.sign_score`` takes them."""
        return {
            "kid": self.key.key_id,
            "embed": self.embed.public_id,
            "uid": self.account.uid,
            "variant": self.variant,
            "question": self.question,
            "course_instance": self.course_instance,
            "assessment": self.assessment,
            "nonce": self.nonce,
        }


class PrairieLearnSubmission(models.Model):
    """The launch a PrairieLearn student's submission was made in.

    Recorded by the submit view when the submission is created. A score
    token is issued only for a submission made in the token's own launch, so
    work done in one embed or variant never earns credit in another.
    """

    launch = models.ForeignKey(
        PrairieLearnLaunch, on_delete=models.CASCADE, related_name="submissions"
    )
    submission = models.OneToOneField(
        "submissions.Submission", on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        verbose_name = "PrairieLearn submission"

    def __str__(self) -> str:
        return f"{self.submission_id} in launch {self.launch_id}"
