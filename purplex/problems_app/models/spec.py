"""
Spec problem types - problems where student writes NL, LLM generates code, code is tested.

Hierarchy:
- SpecProblem (abstract) - shared fields and methods
  - EiplProblem - student explains code
  - PromptProblem - student explains image
"""

from django.core.exceptions import ValidationError
from django.db import models

from ..languages import LANGUAGES, default_function_name, language_for
from ..probe_modes import (
    EXPLORE,
    PROBE_MODE_CHOICES,
    REFILL_SECONDS_DEFAULT,
    REFILL_SECONDS_MAX,
    REFILL_SECONDS_MIN,
    probe_settings_errors,
)
from .base import Problem


class SpecProblem(Problem):
    """
    Abstract base for spec-based problems.

    Flow: Student writes natural language -> LLM generates code -> Code is tested.
    Supports optional segmentation analysis for comprehension depth.
    """

    class Meta:
        abstract = True

    # Subclasses override this to control segmentation_enabled default
    SEGMENTATION_DEFAULT_ENABLED = True

    # Code execution context
    reference_solution = models.TextField(
        help_text="Reference implementation for test validation"
    )
    function_signature = models.TextField(
        help_text="Function signature with type hints for test case parsing"
    )
    function_name = models.CharField(
        max_length=50,
        blank=True,
        help_text="Auto-extracted from reference_solution if not provided",
    )
    memory_limit = models.PositiveIntegerField(
        default=128, help_text="Memory limit in MB for code execution"
    )

    # LLM configuration
    llm_config = models.JSONField(
        default=dict,
        blank=True,
        help_text="LLM settings: {model, temperature, max_tokens}",
    )

    # Segmentation configuration
    segmentation_config = models.JSONField(
        default=dict,
        blank=True,
        help_text="Segmentation settings: {enabled, min_segments, examples}",
    )
    segmentation_threshold = models.PositiveIntegerField(
        default=2,
        help_text="Max segments for high-level comprehension (fewer = better)",
    )
    requires_highlevel_comprehension = models.BooleanField(
        default=True, help_text="Require high-level comprehension for full credit"
    )

    @property
    def segmentation_enabled(self) -> bool:
        """Check if segmentation is enabled for this problem."""
        return self.requires_highlevel_comprehension and self.segmentation_config.get(
            "enabled", self.SEGMENTATION_DEFAULT_ENABLED
        )

    @property
    def get_segmentation_threshold(self):
        """Return segmentation threshold from DB field only.

        Single source of truth: uses segmentation_threshold DB field.
        Falls back to default (2) if field is 0 or unset.
        """
        return self.segmentation_threshold if self.segmentation_threshold > 0 else 2

    @property
    def test_cases_count(self):
        return self.test_cases.count()

    @property
    def visible_test_cases_count(self):
        return self.test_cases.filter(is_hidden=False).count()

    def clean(self):
        """Validate required fields for spec problems."""
        super().clean()
        if not self.reference_solution:
            raise ValidationError(
                {"reference_solution": "Required for this problem type"}
            )
        if not self.function_signature:
            raise ValidationError(
                {"function_signature": "Required for this problem type"}
            )
        language = LANGUAGES.get(self.programming_language)
        if language is None:
            return  # an unknown language is the field's own validation error
        if self.function_name and not language.is_identifier(self.function_name):
            raise ValidationError(
                {"function_name": f"Must be a valid {language.label} identifier"}
            )

    def save(self, *args, **kwargs):
        """Fill in function_name when none was given (default_function_name)."""
        if not self.function_name and self.reference_solution:
            name = default_function_name(
                language_for(self), self.function_signature, self.reference_solution
            )
            if name is not None:
                self.function_name = name
        super().save(*args, **kwargs)


class EiplProblem(SpecProblem):
    """
    Explain in Plain Language.

    Student explains what code does in natural language.
    LLM generates code variations from the explanation.
    Variations are tested against test cases.
    """

    SEGMENTATION_DEFAULT_ENABLED = True

    class Meta:
        app_label = "problems_app"
        verbose_name = "Explain in Plain Language"
        verbose_name_plural = "Explain in Plain Language Problems"

    @property
    def polymorphic_type(self) -> str:
        return "eipl"

    def __str__(self):
        return f"[EiPL] {self.title}"


class PromptProblem(SpecProblem):
    """
    Stimulus-based EiPL variant.

    Student sees a stimulus (image, terminal interaction, or function call table)
    instead of code, and writes a natural language explanation.
    Same pipeline as EiPL otherwise.
    """

    SEGMENTATION_DEFAULT_ENABLED = False

    DISPLAY_MODE_CHOICES = [
        ("image", "Image"),
        ("terminal", "Terminal Interaction"),
        ("function_table", "Function Call Table"),
    ]

    # Display mode configuration
    display_mode = models.CharField(
        max_length=20,
        choices=DISPLAY_MODE_CHOICES,
        default="image",
        help_text="How the problem stimulus is presented to students",
    )
    display_data = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Mode-specific display data. "
            "terminal: {schema_version, runs: [{label?, interactions: [{type: input|output, text}]}]}. "
            "function_table: {schema_version, calls: [{args: [], return_value: any}]}"
        ),
    )

    # Image display (used when display_mode='image')
    image_url = models.URLField(
        blank=True,
        default="",
        help_text="URL of the problem image (required when display_mode='image')",
    )
    image_alt_text = models.TextField(
        blank=True, help_text="Alt text for accessibility (up to 1500 characters)"
    )

    class Meta:
        app_label = "problems_app"
        verbose_name = "Prompt Problem"
        verbose_name_plural = "Prompt Problems"

    @property
    def polymorphic_type(self) -> str:
        return "prompt"

    def clean(self):
        """Validate Prompt-specific fields based on display_mode."""
        super().clean()
        mode = self.display_mode or "image"

        if mode == "image":
            if not self.image_url:
                raise ValidationError(
                    {"image_url": "Required when display_mode is 'image'"}
                )
        elif mode == "terminal":
            if not isinstance(self.display_data, dict) or not self.display_data.get(
                "runs"
            ):
                raise ValidationError(
                    {"display_data": "Terminal mode requires at least one run"}
                )
        elif mode == "function_table":
            if not isinstance(self.display_data, dict) or not self.display_data.get(
                "calls"
            ):
                raise ValidationError(
                    {"display_data": "Function table mode requires at least one call"}
                )

    def __str__(self):
        return f"[Prompt] {self.title}"


class DebugFixProblem(SpecProblem):
    """
    Debug Fix problem type.

    Student receives buggy code and must fix it to pass all test cases.
    No LLM involved - student directly edits code.
    """

    SEGMENTATION_DEFAULT_ENABLED = False

    # Debug fix specific fields
    buggy_code = models.TextField(
        help_text="Code with intentional bug(s) for student to fix"
    )
    bug_hints = models.JSONField(
        default=list,
        blank=True,
        help_text="Progressive hints: [{level: 1, text: 'Check line 5'}, ...]",
    )

    class Meta:
        app_label = "problems_app"
        verbose_name = "Debug and Fix Code"
        verbose_name_plural = "Debug and Fix Code Problems"

    @property
    def polymorphic_type(self) -> str:
        return "debug_fix"

    def clean(self):
        """Validate Debug Fix specific fields."""
        super().clean()
        if not self.buggy_code:
            raise ValidationError({"buggy_code": "Required for debug fix problems"})

    def __str__(self):
        return f"[DebugFix] {self.title}"


class ProbeSettings(models.Model):
    """
    How many questions (probes) a student may ask, shared by both probeable types.

    Probe modes (rules in ``problems_app/probe_modes.py``):
    - explore: unlimited
    - timed: up to max_probes; one comes back every refill_seconds
    - cooldown: up to max_probes; every cooldown_attempts submissions give
      cooldown_refill more

    A submission is never refused, whatever the mode.
    """

    # Retired and read by nothing: students always see the signature
    # (docs/architecture/PROBLEM_TYPES.md). The column stays to avoid a migration.
    show_function_signature = models.BooleanField(
        default=True, help_text="Show function parameters/types to student"
    )

    probe_mode = models.CharField(
        max_length=20,
        choices=PROBE_MODE_CHOICES,
        default=EXPLORE,
        help_text="How probe limits are enforced",
    )
    max_probes = models.PositiveIntegerField(
        default=10, help_text="Most probes available at once (ignored for 'explore')"
    )
    # db_default: workers of the previous release insert without these columns
    # during a deploy.
    refill_seconds = models.PositiveIntegerField(
        default=REFILL_SECONDS_DEFAULT,
        db_default=REFILL_SECONDS_DEFAULT,
        help_text=(
            "Seconds until one probe comes back, "
            f"{REFILL_SECONDS_MIN} to {REFILL_SECONDS_MAX} (timed mode only)"
        ),
    )
    cooldown_attempts = models.PositiveIntegerField(
        default=3,
        help_text="Submission attempts required before probe refill (cooldown mode only)",
    )
    cooldown_refill = models.PositiveIntegerField(
        default=5,
        help_text="Number of probes granted after cooldown (cooldown mode only)",
    )
    probe_first_reminder = models.BooleanField(
        default=False,
        db_default=False,
        help_text=(
            "Ask for one confirmation when a student submits without a new probe "
            "since their last submission. Never refuses the submission."
        ),
    )
    # Null, not {}: workers of the previous release insert without the column.
    default_probe = models.JSONField(
        null=True,
        blank=True,
        default=None,
        help_text=(
            "The question the student's box starts with: parameter name to "
            "value. Empty: the inputs of the first sample test case that is "
            "not hidden."
        ),
    )

    class Meta:
        abstract = True

    def clean(self):
        """Validate the settings the probe mode uses."""
        super().clean()
        errors = probe_settings_errors(lambda field: getattr(self, field))
        if errors:
            raise ValidationError(errors)


class ProbeableCodeProblem(ProbeSettings, SpecProblem):
    """
    Probeable Code problem type ("Ask the Client").

    The statement is deliberately incomplete. The student asks the client
    questions (each one runs reference_solution on inputs they choose), then
    writes the code the client wants.

    Flow:
    1. Student sees the statement and the function signature
    2. Student probes with inputs, gets outputs (sync API)
    3. Probe limit enforced based on probe_mode
    4. Student writes code that does what the client wants
    5. Submit code (async): Tests against hidden test cases
    """

    SEGMENTATION_DEFAULT_ENABLED = False

    class Meta:
        app_label = "problems_app"
        verbose_name = "Probeable Problem (Code)"
        verbose_name_plural = "Probeable Problems (Code)"

    @property
    def polymorphic_type(self) -> str:
        return "probeable_code"

    def __str__(self):
        return f"[ProbeableCode] {self.title}"


class ProbeableSpecProblem(ProbeSettings, SpecProblem):
    """
    Probeable Spec problem type ("Ask the Client").

    Like Probeable Code, but the student writes the specification in natural
    language and an LLM turns it into code.

    Flow:
    1. Student sees the statement and the function signature
    2. Student probes with inputs, gets outputs (sync API)
    3. Probe limit enforced based on probe_mode
    4. Student writes a specification of what the client wants
    5. LLM generates code from it (reuses EiPL pipeline)
    6. Code tested against test cases

    Grading: Test pass + comprehension level (reuses EiPL logic)
    """

    SEGMENTATION_DEFAULT_ENABLED = True  # Uses comprehension analysis

    class Meta:
        app_label = "problems_app"
        verbose_name = "Probeable Problem (Explanation)"
        verbose_name_plural = "Probeable Problems (Explanation)"

    @property
    def polymorphic_type(self) -> str:
        return "probeable_spec"

    def __str__(self):
        return f"[ProbeableSpec] {self.title}"
