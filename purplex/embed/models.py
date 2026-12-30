"""An embed: one problem that outside sites may frame at /embed/<public_id>/."""

import hashlib
import re
import secrets
from urllib.parse import urlsplit

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models


class EmbedMode(models.TextChoices):
    """Who the visitors are and who may frame the page.

    DEMO and SPLICE have anonymous visitors (see ANONYMOUS_MODES). PL
    visitors are identified PrairieLearn students (signed launch, see
    ``purplex/embed/pl_protocol.py``). LTI visitors are identified users of an
    LTI 1.3 platform such as Canvas (``purplex/embed/services/lti_oidc.py``).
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
RECORDED_MODES = ANONYMOUS_MODES | {EmbedMode.PL, EmbedMode.LTI}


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
    # problem_set_id is NOT NULL), so every embed names the set its visitors'
    # submissions are recorded under (``clean``). Visitors never choose it, and
    # see no other problem of it.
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
    # The LTI platform whose launches may open this embed, and whose pages may
    # frame it (LTI mode only).
    lti_registration = models.ForeignKey(
        "embed.LtiRegistration",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="embeds",
        verbose_name="LTI registration",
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
        """Every embed needs a problem set that contains its problem. A
        PrairieLearn embed also needs an integration and an LTI embed a
        registration, and no other embed may have one."""
        super().clean()
        if self.mode == EmbedMode.PL and self.pl_integration_id is None:
            raise ValidationError(
                {"pl_integration": "A PrairieLearn embed needs an integration."}
            )
        if self.mode != EmbedMode.PL and self.pl_integration_id is not None:
            raise ValidationError(
                {"pl_integration": "Only a PrairieLearn embed has an integration."}
            )
        if self.mode == EmbedMode.LTI and self.lti_registration_id is None:
            raise ValidationError(
                {"lti_registration": "An LTI embed needs a registration."}
            )
        if self.mode != EmbedMode.LTI and self.lti_registration_id is not None:
            raise ValidationError(
                {"lti_registration": "Only an LTI embed has a registration."}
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


# ─── LTI 1.3 ───────────────────────────────────────────────────────────────

# What a platform lets the tool do with a gradebook column (Assignment and
# Grade Services): Purplex only ever posts scores.
SCORE_SCOPE = "https://purl.imsglobal.org/spec/lti-ags/scope/score"


def origin_of(url: str) -> str:
    """``scheme://host[:port]`` of an absolute URL."""
    parts = urlsplit(url)
    return f"{parts.scheme}://{parts.netloc}".lower()


def validate_platform_url(url: str) -> None:
    """``https://`` only, unless LTI_ALLOW_HTTP_PLATFORMS (development)."""
    scheme = urlsplit(url).scheme
    if scheme == "https" or (scheme == "http" and settings.LTI_ALLOW_HTTP_PLATFORMS):
        return
    raise ValidationError(f"{url!r}: use https.")


class LtiRegistration(models.Model):
    """One LTI 1.3 platform (say a university's Canvas) Purplex is a tool of.

    The platform's administrator registers Purplex and hands back the values
    here. Its origins are the only pages that may frame its embeds, and with
    the origins of its three addresses the only places Purplex sends requests
    to (``services/lti_http.py``). Deactivating it refuses every new launch
    and every token of its visitors.
    """

    name = models.CharField(max_length=200)
    issuer = models.CharField(
        max_length=255,
        help_text="The platform's issuer (iss), exactly as it sends it. Every "
        "Canvas hosted by Instructure has https://canvas.instructure.com",
    )
    client_id = models.CharField(
        max_length=255,
        help_text="The client ID the platform gave Purplex (in Canvas: the "
        "number of the developer key)",
    )
    auth_login_url = models.URLField(
        max_length=500,
        validators=[validate_platform_url],
        verbose_name="authorization URL",
        help_text="Where a launch is authorised (OIDC authorization endpoint), "
        "e.g. https://sso.canvaslms.com/api/lti/authorize_redirect",
    )
    auth_token_url = models.URLField(
        max_length=500,
        validators=[validate_platform_url],
        verbose_name="token URL",
        help_text="Where Purplex gets access tokens, e.g. "
        "https://sso.canvaslms.com/login/oauth2/token",
    )
    key_set_url = models.URLField(
        max_length=500,
        validators=[validate_platform_url],
        verbose_name="key set URL",
        help_text="The platform's public keys (JWKS), e.g. "
        "https://sso.canvaslms.com/api/lti/security/jwks",
    )
    allowed_origins = models.TextField(
        validators=[validate_origins],
        help_text="Origins of the course pages that frame the embeds, one per "
        "line, e.g. https://canvas.example.edu (list every address students "
        "use, custom domains included)",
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
        verbose_name = "LTI registration"
        constraints = [
            models.UniqueConstraint(
                fields=["issuer", "client_id"], name="embed_lti_registration_unique"
            )
        ]

    @property
    def origins(self) -> list[str]:
        return parse_origins(self.allowed_origins)

    @property
    def platform_origin(self) -> str:
        """The origin that keeps launch state (LTI Platform Storage): the one
        of the authorization URL, as that specification says."""
        return origin_of(self.auth_login_url)

    @property
    def service_origins(self) -> set[str]:
        """The origins Purplex may send requests to for this platform. A line
        item is on the course pages' origin, the rest may be elsewhere."""
        own = (self.auth_login_url, self.auth_token_url, self.key_set_url)
        return {origin_of(url) for url in own} | {o.lower() for o in self.origins}

    def __str__(self) -> str:
        return self.name


class LtiDeployment(models.Model):
    """One installation of the tool in a platform (an account or a course).

    A launch names its deployment; one that is not listed here, or inactive,
    is refused.
    """

    registration = models.ForeignKey(
        LtiRegistration, on_delete=models.CASCADE, related_name="deployments"
    )
    deployment_id = models.CharField(
        max_length=255, help_text="The deployment ID the platform shows"
    )
    label = models.CharField(max_length=200, blank=True)
    active = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "LTI deployment"
        constraints = [
            models.UniqueConstraint(
                fields=["registration", "deployment_id"],
                name="embed_lti_deployment_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.label or self.deployment_id} ({self.registration})"


class LtiAccount(models.Model):
    """The Purplex user of one person of one LTI platform.

    Created on the person's first verified launch (``account_kind="lti"``, no
    password, no Firebase account) and never merged with any other account,
    whatever name or email the platform sends. Those two are kept here, not on
    the user, and only when the platform sends them.
    """

    registration = models.ForeignKey(
        LtiRegistration, on_delete=models.PROTECT, related_name="accounts"
    )
    sub = models.CharField(
        max_length=255, help_text="The platform's opaque id of this person"
    )
    name = models.CharField(max_length=255, blank=True)
    email = models.CharField(max_length=254, blank=True)
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="lti_account",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "LTI account"
        constraints = [
            models.UniqueConstraint(
                fields=["registration", "sub"], name="embed_lti_account_unique_sub"
            )
        ]

    def __str__(self) -> str:
        return f"{self.name or self.sub} ({self.registration})"


class LtiResourceLink(models.Model):
    """One place in a platform that opens an embed (in Canvas: an assignment).

    The platform's own notion: installing the tool anew gives the same
    assignment a new deployment, and so a second row here. Work is therefore
    looked up by ``resource_link_id``, and a gradebook column is known by its
    address (``LtiLaunch.lineitem_url``), never by this row. Submissions
    PROTECT their problem, so the CASCADE from the embed never takes graded
    work with it.
    """

    deployment = models.ForeignKey(
        LtiDeployment, on_delete=models.PROTECT, related_name="resource_links"
    )
    resource_link_id = models.CharField(max_length=255)
    embed = models.ForeignKey(Embed, on_delete=models.CASCADE, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "LTI resource link"
        constraints = [
            models.UniqueConstraint(
                fields=["deployment", "resource_link_id"],
                name="embed_lti_resource_link_unique",
            )
        ]

    def __str__(self) -> str:
        return f"{self.resource_link_id} ({self.deployment})"


# Roles of the course (LIS context roles) that make a visitor a learner, in
# the full form, with a sub-role, and the short form of LTI 1.1 platforms.
_LEARNER_ROLE_RE = re.compile(
    r"^(http://purl\.imsglobal\.org/vocab/lis/v2/membership"
    r"(#Learner|/Learner#\w+)|Learner)$"
)


class LtiLaunch(models.Model):
    """One verified launch: who, from which link, in which role, when.

    The unique nonce makes every id_token usable once. The embed page trades
    the launch's one-time code (stored hashed) for a visitor token, which
    names the launch.
    """

    account = models.ForeignKey(
        LtiAccount, on_delete=models.CASCADE, related_name="launches"
    )
    resource_link = models.ForeignKey(
        LtiResourceLink, on_delete=models.CASCADE, related_name="launches"
    )
    # The link's embed at the time: an instructor may point the link elsewhere.
    embed = models.ForeignKey(Embed, on_delete=models.CASCADE, related_name="+")
    nonce = models.CharField(max_length=64, unique=True)
    roles = models.JSONField(default=list, blank=True)
    # The gradebook column this launch names and what Purplex may do with it
    # (Assignment and Grade Services); empty when it names none.
    lineitem_url = models.CharField(max_length=2000, blank=True)
    scopes = models.JSONField(default=list, blank=True)
    # The platform's product ("canvas", "moodle"), "" when it does not say.
    platform_family = models.CharField(max_length=64, blank=True)
    code_hash = models.CharField(max_length=64, unique=True)
    code_used_at = models.DateTimeField(null=True, blank=True)
    # SHA-256 of the login state: whoever redeems the code must show that this
    # login was started in their browser.
    state_hash = models.CharField(max_length=64)
    issued_at = models.DateTimeField()
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ["-created_at"]
        verbose_name = "LTI launch"
        verbose_name_plural = "LTI launches"

    @property
    def is_learner(self) -> bool:
        """Whether the visitor takes the course: only then is work credited.

        An instructor of the institution who takes this course is a learner:
        only roles in the course count.
        """
        return any(_LEARNER_ROLE_RE.match(role) for role in self.roles)

    @property
    def accepts_scores(self) -> bool:
        """Whether the launch names a gradebook column and lets Purplex post
        scores to it."""
        return bool(self.lineitem_url) and SCORE_SCOPE in self.scopes

    @property
    def is_graded(self) -> bool:
        """Whether work done in this launch counts for a grade."""
        return self.is_learner and self.accepts_scores

    def __str__(self) -> str:
        return f"{self.account} {self.created_at:%Y-%m-%d %H:%M}"


class LtiSubmission(models.Model):
    """The launch an LTI visitor's submission was made in.

    Recorded by the submit view when the submission is created: it says which
    link (which gradebook column) the work belongs to.
    """

    launch = models.ForeignKey(
        LtiLaunch, on_delete=models.CASCADE, related_name="submissions"
    )
    submission = models.OneToOneField(
        "submissions.Submission", on_delete=models.CASCADE, related_name="+"
    )

    class Meta:
        verbose_name = "LTI submission"

    def __str__(self) -> str:
        return f"{self.submission_id} in launch {self.launch_id}"


class LtiGradeStatus(models.TextChoices):
    PENDING = "pending", "To be sent"
    SENT = "sent", "Sent"
    RETRY = "retry", "Refused for now, will be tried again"
    FAILED = "failed", "Not sent"


_SCHEME_AND_HOST_RE = re.compile(r"^[a-z][a-z0-9+.-]*://[^/?#]*", re.IGNORECASE)


def lineitem_digest(lineitem_url: str) -> str:
    """What a gradebook column of a registration is known by: SHA-256 of its
    address without the host and without a slash at the end of the path.

    A school that gives its Canvas another domain keeps its columns, and a
    grade that started over there could go down.
    """
    path, mark, query = _SCHEME_AND_HOST_RE.sub("", lineitem_url).partition("?")
    return hashlib.sha256(f"{path.rstrip('/')}{mark}{query}".encode()).hexdigest()


class LtiGrade(models.Model):
    """One person's grade in one gradebook column of a platform, and how far
    sending it has got (``services/lti_grade_service.py``).

    The column is known by its address (``lineitem_digest``), not by an
    ``LtiResourceLink``: a tool that is installed anew gets another resource
    link for the same column, and a grade that started over there could go
    down. The score itself is not kept here until the platform has it: it is
    worked out from the submissions every time.
    """

    account = models.ForeignKey(
        LtiAccount, on_delete=models.CASCADE, related_name="grades"
    )
    # Where the column is now: as the newest graded launch gave it.
    lineitem_url = models.CharField(max_length=2000, verbose_name="gradebook column")
    lineitem_hash = models.CharField(max_length=64, editable=False)
    status = models.CharField(
        max_length=16, choices=LtiGradeStatus.choices, default=LtiGradeStatus.PENDING
    )
    # The highest score (0-100) the platform confirmed. Never goes down.
    posted_score = models.PositiveSmallIntegerField(null=True, blank=True)
    # When it did. Empty: it never did, or the score is to be sent once more.
    posted_at = models.DateTimeField(null=True, blank=True)
    # Of the last score sent: a platform refuses one that is not later.
    score_timestamp = models.DateTimeField(null=True, blank=True)
    # Tries since the grade was marked or got through, counted when they start,
    # and what the platform said to the last.
    attempts = models.PositiveSmallIntegerField(default=0)
    last_error = models.CharField(max_length=300, blank=True)
    # When to send it; empty when there is nothing to send.
    next_attempt_at = models.DateTimeField(null=True, blank=True, db_index=True)
    # Somebody is sending it, until then at the latest.
    claimed_until = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at"]
        verbose_name = "LTI grade"
        constraints = [
            models.UniqueConstraint(
                fields=["account", "lineitem_hash"], name="embed_lti_grade_unique"
            )
        ]

    def __str__(self) -> str:
        return f"{self.account}: {self.posted_score} ({self.status})"
