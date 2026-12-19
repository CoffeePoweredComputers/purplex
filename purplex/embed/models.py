"""An embed: one problem that outside sites may frame at /embed/<public_id>/."""

import secrets

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class EmbedMode(models.TextChoices):
    """Who the visitors are and who may frame the page.

    DEMO and SPLICE are implemented; both have anonymous visitors (see
    ANONYMOUS_MODES). PL and LTI are later phases.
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
        """A demo or SPLICE embed needs a problem set that contains its problem."""
        super().clean()
        if self.mode not in ANONYMOUS_MODES or self.problem_id is None:
            return
        if self.problem_set_id is None:
            raise ValidationError(
                {
                    "problem_set": "A demo or SPLICE embed needs a problem set "
                    "containing its problem (submissions are recorded under it)."
                }
            )
        if not self.problem_set.problems.filter(pk=self.problem_id).exists():
            raise ValidationError(
                {"problem_set": "The problem set does not contain this problem."}
            )

    def __str__(self) -> str:
        return f"{self.label or self.public_id} ({self.mode})"
