"""
Factory Boy factories for test data creation.

These factories provide consistent, reusable test data across the test suite.
Use these instead of manual Model.objects.create() calls.

Usage:
    from tests.factories import UserFactory, EiplProblemFactory

    user = UserFactory()  # Creates user with auto-generated data
    problem = EiplProblemFactory(title='Custom Title')  # Override specific fields
"""

import factory
from django.contrib.auth import get_user_model
from django.utils import timezone
from factory.django import DjangoModelFactory

from purplex.embed.models import (
    Embed,
    EmbedMode,
    LtiAccount,
    LtiDeployment,
    LtiGrade,
    LtiLaunch,
    LtiRegistration,
    LtiResourceLink,
    LtiSubmission,
    PrairieLearnAccount,
    PrairieLearnIntegration,
    PrairieLearnKey,
    PrairieLearnSubmission,
    lineitem_digest,
)
from purplex.problems_app.models import (
    Course,
    CourseEnrollment,
    CourseInstructor,
    CourseProblemSet,
    DebugFixProblem,
    EiplProblem,
    McqProblem,
    ProbeableCodeProblem,
    ProbeableSpecProblem,
    ProblemCategory,
    ProblemHint,
    ProblemSet,
    ProblemSetMembership,
    ProgressSnapshot,
    PromptProblem,
    RefuteProblem,
    TestCase,
    UserProblemSetProgress,
    UserProgress,
)
from purplex.submissions.models import (
    ActivityEvent,
    CodeVariation,
    HintActivation,
    SegmentationAnalysis,
    Submission,
    TestExecution,
)
from purplex.users_app.models import (
    AccountKind,
    AgeVerification,
    ConsentMethod,
    ConsentType,
    DataAccessAuditLog,
    DataPrincipalNominee,
    UserConsent,
    UserProfile,
    VerificationMethod,
)
from purplex.utils.anonymization import AnonymizationService

User = get_user_model()


# =============================================================================
# User Factories
# =============================================================================


class UserFactory(DjangoModelFactory):
    """Factory for Django User model."""

    class Meta:
        model = User

    username = factory.Sequence(lambda n: f"user_{n}")
    email = factory.LazyAttribute(lambda o: f"{o.username}@example.com")
    password = factory.PostGenerationMethodCall("set_password", "testpass123")

    class Params:
        # The user has granted RESEARCH_USE consent (one grant record), so
        # their data appears in research exports.
        research_consent = factory.Trait(
            research_consent_record=factory.RelatedFactory(
                "tests.factories.UserConsentFactory",
                factory_related_name="user",
                consent_type=ConsentType.RESEARCH_USE,
                granted=True,
            )
        )


class UserProfileFactory(DjangoModelFactory):
    """Factory for UserProfile model."""

    class Meta:
        model = UserProfile

    user = factory.SubFactory(UserFactory)
    firebase_uid = factory.Sequence(lambda n: f"firebase-uid-{n}")
    role = "user"  # Default role; can be overridden with "admin" or "instructor"

    class Params:
        # A throwaway anonymous demo-embed visitor (no Firebase account).
        demo = factory.Trait(
            account_kind=AccountKind.DEMO,
            firebase_uid=factory.Sequence(lambda n: f"demo:{n}"),
        )
        # An identified PrairieLearn student's account (no Firebase account).
        pl = factory.Trait(
            account_kind=AccountKind.PL,
            firebase_uid=factory.Sequence(lambda n: f"pl:{n}"),
        )
        # An identified user of an LTI platform (no Firebase account).
        lti = factory.Trait(
            account_kind=AccountKind.LTI,
            firebase_uid=factory.Sequence(lambda n: f"lti:{n}"),
        )


# =============================================================================
# Privacy & Consent Factories
# =============================================================================


class UserConsentFactory(DjangoModelFactory):
    """Factory for UserConsent model (append-only audit trail)."""

    class Meta:
        model = UserConsent

    user = factory.SubFactory(UserFactory)
    consent_type = ConsentType.PRIVACY_POLICY
    granted = True
    ip_address = "127.0.0.1"
    policy_version = "1.0"
    consent_method = ConsentMethod.REGISTRATION


class AgeVerificationFactory(DjangoModelFactory):
    """Factory for AgeVerification model (COPPA/DPDPA compliance)."""

    class Meta:
        model = AgeVerification

    user = factory.SubFactory(UserFactory)
    is_minor = False
    is_child = False
    verification_method = VerificationMethod.SELF_DECLARED
    parental_consent_given = False


class DataAccessAuditLogFactory(DjangoModelFactory):
    """Factory for DataAccessAuditLog model (FERPA/GDPR audit trail)."""

    class Meta:
        model = DataAccessAuditLog

    accessor = factory.SubFactory(UserFactory)
    action = "view_user_list"
    ip_address = "127.0.0.1"


class DataPrincipalNomineeFactory(DjangoModelFactory):
    """Factory for DataPrincipalNominee model (DPDPA Sec. 8(7))."""

    class Meta:
        model = DataPrincipalNominee

    user = factory.SubFactory(UserFactory)
    nominee_name = factory.Sequence(lambda n: f"Nominee {n}")
    nominee_email = factory.LazyAttribute(
        lambda o: f"{o.nominee_name.lower().replace(' ', '.')}@example.com"
    )
    nominee_relationship = "parent"


# =============================================================================
# Problem Factories
# =============================================================================


class EiplProblemFactory(DjangoModelFactory):
    """Factory for EiPL (Explain in Plain Language) problems."""

    class Meta:
        model = EiplProblem

    title = factory.Sequence(lambda n: f"EiPL Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    reference_solution = "def test_func(x):\n    return x * 2"
    function_signature = "def test_func(x: int) -> int"
    function_name = "test_func"
    difficulty = "beginner"
    segmentation_threshold = 2

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=(
                "public static int test_func(int x) {\n    return x * 2;\n}\n"
            ),
        )
        # The same problem in C.
        c = factory.Trait(
            programming_language="c",
            reference_solution="int test_func(int x) {\n    return x * 2;\n}\n",
        )


class McqProblemFactory(DjangoModelFactory):
    """Factory for Multiple Choice Question problems."""

    class Meta:
        model = McqProblem

    title = factory.Sequence(lambda n: f"MCQ Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    question_text = "What is the correct answer?"
    options = factory.LazyFunction(
        lambda: [
            {"id": "a", "text": "Option A", "is_correct": False},
            {"id": "b", "text": "Option B", "is_correct": True},
            {"id": "c", "text": "Option C", "is_correct": False},
        ]
    )
    allow_multiple = False


class PromptProblemFactory(DjangoModelFactory):
    """Factory for Prompt-based problems (image, terminal, or function table)."""

    class Meta:
        model = PromptProblem

    title = factory.Sequence(lambda n: f"Prompt Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    reference_solution = 'def analyze():\n    return "result"'
    function_signature = "def analyze() -> str"
    function_name = "analyze"
    display_mode = "image"
    display_data = factory.LazyFunction(dict)
    image_url = factory.Sequence(lambda n: f"https://example.com/img_{n}.png")
    image_alt_text = "A test image"

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=(
                'public static String analyze() {\n    return "result";\n}\n'
            ),
        )
        # The same problem in C (a returned string is malloc'd).
        c = factory.Trait(
            programming_language="c",
            reference_solution='char* analyze(void) {\n    return strdup("result");\n}\n',
        )
        terminal_mode = factory.Trait(
            display_mode="terminal",
            image_url="",
            display_data=factory.LazyFunction(
                lambda: {
                    "schema_version": 1,
                    "runs": [
                        {
                            "interactions": [
                                {"type": "output", "text": "Enter a number: "},
                                {"type": "input", "text": "5"},
                                {"type": "output", "text": "Result: 25"},
                            ]
                        }
                    ],
                }
            ),
        )
        function_table_mode = factory.Trait(
            display_mode="function_table",
            image_url="",
            display_data=factory.LazyFunction(
                lambda: {
                    "schema_version": 1,
                    "calls": [
                        {"args": [5], "return_value": 25},
                        {"args": [3, 4], "return_value": 12},
                    ],
                }
            ),
        )


class DebugFixProblemFactory(DjangoModelFactory):
    """Factory for Debug Fix problems."""

    class Meta:
        model = DebugFixProblem

    title = factory.Sequence(lambda n: f"Debug Fix Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    reference_solution = "def add(a, b):\n    return a + b"
    function_signature = "def add(a: int, b: int) -> int"
    function_name = "add"
    buggy_code = (
        "def add(a, b):\n    return a - b  # Bug: subtraction instead of addition"
    )
    bug_hints = factory.LazyFunction(
        lambda: [
            {"level": 1, "text": "Check the operator"},
            {"level": 2, "text": "The function should add, not subtract"},
        ]
    )

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=(
                "public static int add(int a, int b) {\n    return a + b;\n}\n"
            ),
            buggy_code=(
                "public static int add(int a, int b) {\n"
                "    return a - b; // Bug: subtraction instead of addition\n"
                "}\n"
            ),
        )
        # The same problem in C.
        c = factory.Trait(
            programming_language="c",
            reference_solution="int add(int a, int b) {\n    return a + b;\n}\n",
            buggy_code=(
                "int add(int a, int b) {\n"
                "    return a - b; // Bug: subtraction instead of addition\n"
                "}\n"
            ),
        )


class ProbeableCodeProblemFactory(DjangoModelFactory):
    """Factory for Probeable Code problems."""

    class Meta:
        model = ProbeableCodeProblem

    title = factory.Sequence(lambda n: f"Probeable Code Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    reference_solution = "def mystery(x):\n    return x * 2"
    function_signature = "def mystery(x: int) -> int"
    function_name = "mystery"
    probe_mode = "explore"
    max_probes = 10
    refill_seconds = 60
    cooldown_attempts = 3
    cooldown_refill = 5

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=(
                "public static int mystery(int x) {\n    return x * 2;\n}\n"
            ),
        )
        # The same problem in C.
        c = factory.Trait(
            programming_language="c",
            reference_solution="int mystery(int x) {\n    return x * 2;\n}\n",
        )


class ProbeableSpecProblemFactory(DjangoModelFactory):
    """Factory for Probeable Spec problems."""

    class Meta:
        model = ProbeableSpecProblem

    title = factory.Sequence(lambda n: f"Probeable Spec Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    reference_solution = "def discover(x):\n    return x ** 2"
    function_signature = "def discover(x: int) -> int"
    function_name = "discover"
    probe_mode = "cooldown"
    max_probes = 10
    refill_seconds = 60
    cooldown_attempts = 3
    cooldown_refill = 5

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=(
                "public static int discover(int x) {\n    return x * x;\n}\n"
            ),
        )
        # The same problem in C.
        c = factory.Trait(
            programming_language="c",
            reference_solution="int discover(int x) {\n    return x * x;\n}\n",
        )


class RefuteProblemFactory(DjangoModelFactory):
    """Factory for Refute (Counterexample) problems."""

    class Meta:
        model = RefuteProblem

    title = factory.Sequence(lambda n: f"Refute Problem {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))
    question_text = "Find a counterexample to the claim."
    grading_mode = "deterministic"
    claim_text = "The function always returns a positive number"
    claim_predicate = "result > 0"
    reference_solution = "def f(x):\n    return x * 2"
    function_signature = "def f(x: int) -> int"
    expected_counterexample = factory.LazyFunction(lambda: {"x": -5})

    class Params:
        # The same problem in Java (the signature stays the canonical def).
        java = factory.Trait(
            programming_language="java",
            reference_solution=("public static int f(int x) {\n    return x * 2;\n}\n"),
        )
        # The same problem in C.
        c = factory.Trait(
            programming_language="c",
            reference_solution="int f(int x) {\n    return x * 2;\n}\n",
        )


# =============================================================================
# Problem Set & Course Factories
# =============================================================================


class ProblemSetFactory(DjangoModelFactory):
    """Factory for ProblemSet model."""

    class Meta:
        model = ProblemSet

    title = factory.Sequence(lambda n: f"Problem Set {n}")
    slug = factory.LazyAttribute(lambda o: o.title.lower().replace(" ", "-"))


class ProblemSetMembershipFactory(DjangoModelFactory):
    """Factory for ProblemSetMembership (problem-to-set relationship)."""

    class Meta:
        model = ProblemSetMembership

    problem_set = factory.SubFactory(ProblemSetFactory)
    problem = factory.SubFactory(EiplProblemFactory)
    order = factory.Sequence(lambda n: n)


class CourseFactory(DjangoModelFactory):
    """Factory for Course model."""

    class Meta:
        model = Course

    course_id = factory.Sequence(lambda n: f"COURSE-{n}")
    name = factory.Sequence(lambda n: f"Test Course {n}")


class CourseInstructorFactory(DjangoModelFactory):
    """Factory for CourseInstructor through-table."""

    class Meta:
        model = CourseInstructor

    course = factory.SubFactory(CourseFactory)
    user = factory.SubFactory(UserFactory)
    role = "primary"
    added_by = None


class CourseEnrollmentFactory(DjangoModelFactory):
    """Factory for CourseEnrollment model."""

    class Meta:
        model = CourseEnrollment

    user = factory.SubFactory(UserFactory)
    course = factory.SubFactory(CourseFactory)


class CourseProblemSetFactory(DjangoModelFactory):
    """Factory for CourseProblemSet through model."""

    class Meta:
        model = CourseProblemSet

    course = factory.SubFactory(CourseFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    order = factory.Sequence(lambda n: n)
    is_required = True
    due_date = None
    deadline_type = "none"
    problem_set_version = 1


class TestCaseFactory(DjangoModelFactory):
    """Factory for TestCase model."""

    class Meta:
        model = TestCase

    problem = factory.SubFactory(EiplProblemFactory)
    inputs = factory.LazyFunction(lambda: [1, 2])
    expected_output = factory.LazyFunction(lambda: 2)
    description = factory.Sequence(lambda n: f"Test case {n}")
    is_hidden = False
    is_sample = False
    order = factory.Sequence(lambda n: n)


# =============================================================================
# Hint & Progress Factories
# =============================================================================


class ProblemCategoryFactory(DjangoModelFactory):
    """Factory for ProblemCategory model."""

    class Meta:
        model = ProblemCategory

    name = factory.Sequence(lambda n: f"Category {n}")
    description = factory.LazyAttribute(lambda o: f"Description for {o.name}")


class ProblemHintFactory(DjangoModelFactory):
    """Factory for ProblemHint model."""

    class Meta:
        model = ProblemHint

    problem = factory.SubFactory(EiplProblemFactory)
    hint_type = "variable_fade"
    is_enabled = True
    min_attempts = 2
    content = factory.LazyFunction(lambda: {"mappings": []})


class UserProgressFactory(DjangoModelFactory):
    """Factory for UserProgress model."""

    class Meta:
        model = UserProgress

    user = factory.SubFactory(UserFactory)
    problem = factory.SubFactory(EiplProblemFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    attempts = 0
    is_completed = False


class ProgressSnapshotFactory(DjangoModelFactory):
    """Factory for ProgressSnapshot model (daily progress history)."""

    class Meta:
        model = ProgressSnapshot

    user = factory.SubFactory(UserFactory)
    problem = factory.SubFactory(EiplProblemFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    completion_percentage = 50
    problems_completed = 1
    average_score = 50.0


# =============================================================================
# Submission Factories
# =============================================================================


class SubmissionFactory(DjangoModelFactory):
    """Factory for Submission model."""

    class Meta:
        model = Submission

    user = factory.SubFactory(UserFactory)
    problem = factory.SubFactory(EiplProblemFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    submission_type = "eipl"
    programming_language = factory.LazyAttribute(
        lambda o: o.problem.programming_language
    )
    raw_input = "The function doubles the input"


class HintActivationFactory(DjangoModelFactory):
    """Factory for HintActivation model."""

    class Meta:
        model = HintActivation

    submission = factory.SubFactory(SubmissionFactory)
    hint = factory.SubFactory(ProblemHintFactory)
    activation_order = factory.Sequence(lambda n: n)


class ActivityEventFactory(DjangoModelFactory):
    """Factory for ActivityEvent model."""

    class Meta:
        model = ActivityEvent

    user = factory.SubFactory(UserFactory)
    event_type = "probe.execute"
    schema_version = 1
    payload = factory.LazyFunction(
        lambda: {"input": "foo(1)", "output": "2", "probe_index": 0}
    )
    anonymous_user_id = factory.LazyAttribute(
        lambda o: AnonymizationService.anonymize_user_id(o.user) if o.user else ""
    )


class SegmentationAnalysisFactory(DjangoModelFactory):
    """Factory for SegmentationAnalysis model."""

    class Meta:
        model = SegmentationAnalysis

    submission = factory.SubFactory(SubmissionFactory)
    segment_count = 2
    comprehension_level = "relational"
    segments = factory.LazyFunction(lambda: [{"id": 1, "text": "doubles x"}])
    code_mappings = factory.LazyFunction(lambda: {"1": [1]})
    confidence_score = 0.9
    processing_time_ms = 120
    feedback_message = "Good high-level description."
    passed = True


class CodeVariationFactory(DjangoModelFactory):
    """Factory for CodeVariation model."""

    class Meta:
        model = CodeVariation

    submission = factory.SubFactory(SubmissionFactory)
    variation_index = factory.Sequence(lambda n: n)
    generated_code = "def f(x): return x * 2"


class TestExecutionFactory(DjangoModelFactory):
    """Factory for TestExecution model."""

    class Meta:
        model = TestExecution

    submission = factory.SubFactory(SubmissionFactory)
    test_case = factory.SubFactory(
        TestCaseFactory, problem=factory.SelfAttribute("..submission.problem")
    )
    code_variation = None
    execution_order = factory.Sequence(lambda n: n)
    passed = True
    input_values = factory.LazyFunction(lambda: [1])
    expected_output = 2
    actual_output = 2


# =============================================================================
# Problem Set Progress Factory
# =============================================================================


class UserProblemSetProgressFactory(DjangoModelFactory):
    """Factory for UserProblemSetProgress model."""

    class Meta:
        model = UserProblemSetProgress

    user = factory.SubFactory(UserFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    course = None
    total_problems = 5
    completed_problems = 0


# =============================================================================
# Embed Factories
# =============================================================================


class EmbedFactory(DjangoModelFactory):
    """An active demo embed of a (by default Debug-fix) problem.

    The problem is put in a problem set of its own, which a demo embed needs.
    """

    class Meta:
        model = Embed

    problem = factory.SubFactory(DebugFixProblemFactory)
    problem_set = factory.SubFactory(ProblemSetFactory)
    mode = EmbedMode.DEMO
    active = True
    label = factory.Sequence(lambda n: f"Embed {n}")

    @factory.post_generation
    def membership(obj, create, extracted, **kwargs):
        if create and obj.problem_set is not None:
            ProblemSetMembershipFactory(
                problem_set=obj.problem_set, problem=obj.problem
            )


# =============================================================================
# PrairieLearn Factories
# =============================================================================


class PrairieLearnIntegrationFactory(DjangoModelFactory):
    """An active integration framed from one HTTPS origin."""

    class Meta:
        model = PrairieLearnIntegration

    name = factory.Sequence(lambda n: f"PrairieLearn course {n}")
    allowed_origins = "https://pl.example.edu"
    active = True


class PrairieLearnKeyFactory(DjangoModelFactory):
    """An active key (generated id and secret) of an integration."""

    class Meta:
        model = PrairieLearnKey

    integration = factory.SubFactory(PrairieLearnIntegrationFactory)
    active = True


class PrairieLearnEmbedFactory(EmbedFactory):
    """A PrairieLearn-mode embed of an integration (with one key)."""

    mode = EmbedMode.PL
    pl_integration = factory.SubFactory(PrairieLearnIntegrationFactory)

    @factory.post_generation
    def key(obj, create, extracted, **kwargs):
        if create and extracted is not False:
            PrairieLearnKeyFactory(integration=obj.pl_integration)


class PrairieLearnAccountFactory(DjangoModelFactory):
    """A PrairieLearn student's account (``account_kind="pl"``)."""

    class Meta:
        model = PrairieLearnAccount

    integration = factory.SubFactory(PrairieLearnIntegrationFactory)
    uid = factory.Sequence(lambda n: f"student{n}@example.edu")
    user = factory.LazyFunction(lambda: UserProfileFactory(pl=True).user)


class PrairieLearnSubmissionFactory(DjangoModelFactory):
    """Records that a submission was made in a PrairieLearn launch.

    Pass ``launch`` (or ``launch_id``) and ``submission``.
    """

    class Meta:
        model = PrairieLearnSubmission


# =============================================================================
# LTI Factories
# =============================================================================


class LtiRegistrationFactory(DjangoModelFactory):
    """An active registration of a Canvas-like platform: sign-in and keys on
    one origin, course pages on another."""

    class Meta:
        model = LtiRegistration

    name = factory.Sequence(lambda n: f"Canvas {n}")
    issuer = "https://canvas.instructure.com"
    client_id = factory.Sequence(lambda n: f"1000000000{n:04d}")
    auth_login_url = "https://sso.example.edu/api/lti/authorize_redirect"
    auth_token_url = "https://sso.example.edu/login/oauth2/token"
    key_set_url = "https://sso.example.edu/api/lti/security/jwks"
    allowed_origins = "https://canvas.example.edu"
    active = True


class LtiDeploymentFactory(DjangoModelFactory):
    """An active installation of the tool in a platform."""

    class Meta:
        model = LtiDeployment

    registration = factory.SubFactory(LtiRegistrationFactory)
    deployment_id = factory.Sequence(lambda n: f"{n}:deployment")
    active = True


class LtiEmbedFactory(EmbedFactory):
    """An LTI-mode embed of a registration."""

    mode = EmbedMode.LTI
    lti_registration = factory.SubFactory(LtiRegistrationFactory)


class LtiAccountFactory(DjangoModelFactory):
    """The account of a platform's user (``account_kind="lti"``)."""

    class Meta:
        model = LtiAccount

    registration = factory.SubFactory(LtiRegistrationFactory)
    sub = factory.Sequence(lambda n: f"sub-{n}")
    user = factory.LazyFunction(lambda: UserProfileFactory(lti=True).user)


class LtiResourceLinkFactory(DjangoModelFactory):
    """An assignment that opens an embed, in a deployment of its platform."""

    class Meta:
        model = LtiResourceLink

    embed = factory.SubFactory(LtiEmbedFactory)
    deployment = factory.SubFactory(
        LtiDeploymentFactory,
        registration=factory.SelfAttribute("..embed.lti_registration"),
    )
    resource_link_id = factory.Sequence(lambda n: f"link-{n}")


class LtiLaunchFactory(DjangoModelFactory):
    """A verified learner launch of a resource link, its code already used."""

    class Meta:
        model = LtiLaunch

    resource_link = factory.SubFactory(LtiResourceLinkFactory)
    embed = factory.SelfAttribute("resource_link.embed")
    account = factory.SubFactory(
        LtiAccountFactory,
        registration=factory.SelfAttribute("..resource_link.deployment.registration"),
    )
    nonce = factory.Sequence(lambda n: f"nonce-{n}")
    roles = factory.LazyFunction(
        lambda: ["http://purl.imsglobal.org/vocab/lis/v2/membership#Learner"]
    )
    lineitem_url = factory.LazyAttribute(
        lambda o: (
            f"https://canvas.example.edu/line_items/{o.resource_link.resource_link_id}"
        )
    )
    scopes = factory.LazyFunction(
        lambda: ["https://purl.imsglobal.org/spec/lti-ags/scope/score"]
    )
    code_hash = factory.Sequence(lambda n: f"{n:064x}")
    code_used_at = factory.LazyFunction(timezone.now)
    state_hash = factory.Sequence(lambda n: f"{n:064x}")
    issued_at = factory.LazyFunction(timezone.now)


class LtiSubmissionFactory(DjangoModelFactory):
    """Records that a submission was made in an LTI launch.

    Pass ``launch`` and ``submission``.
    """

    class Meta:
        model = LtiSubmission


class LtiGradeFactory(DjangoModelFactory):
    """A grade that is to be sent now."""

    class Meta:
        model = LtiGrade

    account = factory.SubFactory(LtiAccountFactory)
    lineitem_url = factory.Sequence(
        lambda n: f"https://canvas.example.edu/line_items/{n}"
    )
    lineitem_hash = factory.LazyAttribute(lambda o: lineitem_digest(o.lineitem_url))
    next_attempt_at = factory.LazyFunction(timezone.now)
