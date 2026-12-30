"""Admin-specific service layer for problem management."""

import logging
from typing import TYPE_CHECKING, Any, Optional

from django.core.exceptions import ValidationError

from ..languages import (
    DEFAULT_LANGUAGE,
    LANGUAGES,
    default_function_name,
    get_language,
)
from ..probe_modes import probe_settings_errors
from ..repositories import (
    ProblemCategoryRepository,
    ProblemRepository,
    ProblemSetMembershipRepository,
    ProblemSetRepository,
    TestCaseRepository,
)

# Import models only for type hints
if TYPE_CHECKING:
    from ..models import (
        Course,
        CourseProblemSet,
        Problem,
        ProblemCategory,
        ProblemSet,
        TestCase,
    )

logger = logging.getLogger(__name__)


class AdminProblemService:
    """Handle all admin-specific problem management business logic."""

    @staticmethod
    def handle_category_transformation(data: dict) -> dict:
        """
        Transform category string to category_ids array, creating category if needed.

        Args:
            data: Request data dictionary

        Returns:
            Modified data dictionary with category_ids
        """
        if "category" in data and data["category"]:
            category_name = data.pop("category")
            # Use repository to find exact category match
            category = ProblemRepository.find_category_by_exact_name(category_name)

            if category:
                data["category_ids"] = [category.id]
            else:
                # Create a new category if it doesn't exist
                category = ProblemRepository.create_category(
                    name=category_name,
                    description=f"Category for {category_name} problems",
                )
                data["category_ids"] = [category.id]
        return data

    @staticmethod
    def set_eipl_defaults(data: dict) -> dict:
        """
        Set default values for EiPL problem type.

        Args:
            data: Request data dictionary

        Returns:
            Modified data dictionary with EiPL defaults
        """
        # The defaults are Python; a problem in another language must give
        # its own signature (validation reports it missing).
        language = data.get("programming_language") or DEFAULT_LANGUAGE
        if data.get("problem_type") == "eipl" and language == DEFAULT_LANGUAGE:
            # For EiPL, we need to provide default values for required function fields
            if not data.get("function_name"):
                data["function_name"] = "explain_code"
            if not data.get("function_signature"):
                data["function_signature"] = "def explain_code():"
        return data

    @staticmethod
    def create_problem_with_relations(
        problem: "Problem", problem_set_slugs: list[str]
    ) -> tuple[int, list[str]]:
        """
        Create problem set memberships for a problem.

        Args:
            problem: Problem instance
            problem_set_slugs: List of problem set slugs

        Returns:
            Tuple of (added_count, missing_slugs)
        """
        added_count = 0
        missing_slugs = []

        for slug in problem_set_slugs:
            problem_set = ProblemRepository.get_problem_set_by_slug(slug)
            if problem_set:
                # Get the count of problems in the set for ordering
                order = ProblemSetMembershipRepository.count_problem_set_memberships(
                    problem_set
                )
                ProblemSetMembershipRepository.create_membership(
                    problem_set=problem_set, problem=problem, order=order
                )
                added_count += 1
            else:
                logger.warning(
                    f"Problem set with slug '{slug}' not found during problem creation"
                )
                missing_slugs.append(slug)

        return added_count, missing_slugs

    @staticmethod
    def prepare_problem_data(request_data: dict) -> tuple[dict, list[str]]:
        """
        Prepare problem data for creation/update.

        Args:
            request_data: Raw request data

        Returns:
            Tuple of (processed_data, problem_set_slugs)
        """
        data = (
            request_data.copy() if hasattr(request_data, "copy") else dict(request_data)
        )

        # Handle category transformation
        data = AdminProblemService.handle_category_transformation(data)

        # Extract problem sets for later processing
        problem_set_slugs = data.pop("problem_sets", [])

        # Set EiPL defaults if needed
        data = AdminProblemService.set_eipl_defaults(data)

        return data, problem_set_slugs

    @staticmethod
    def get_all_problem_sets() -> list:
        """
        Get all problem sets for admin view.

        Returns:
            List of all problem sets with related data
        """
        return ProblemRepository.get_all_problem_sets()

    @staticmethod
    def get_all_categories() -> list[dict[str, Any]]:
        """
        Get all problem categories for admin view.

        Returns:
            List of category dictionaries
        """
        return ProblemRepository.get_all_categories()

    @staticmethod
    def get_problem_sets_by_slugs(slugs: list[str]) -> list:
        """
        Get problem sets by their slugs.

        Args:
            slugs: List of problem set slugs

        Returns:
            List of matching problem sets
        """
        if not slugs:
            return []

        # Get each problem set by slug
        problem_sets = []
        for slug in slugs:
            problem_set = ProblemRepository.get_problem_set_by_slug(slug)
            if problem_set:
                problem_sets.append(problem_set)

        return problem_sets

    @staticmethod
    def validate_problem_set_title(
        title: str, current_slug: str | None = None
    ) -> str | None:
        """
        Check if a problem set title would create a duplicate slug.

        Args:
            title: Problem set title
            current_slug: Current slug (for updates)

        Returns:
            Error message if duplicate, None otherwise
        """
        from django.utils.text import slugify

        potential_slug = slugify(title)

        # Check if another problem set already has this slug
        if current_slug and potential_slug != current_slug:
            if ProblemRepository.get_problem_set_by_slug(potential_slug) is not None:
                return f"A problem set with similar title already exists (slug: {potential_slug})"
        elif (
            not current_slug
            and ProblemRepository.get_problem_set_by_slug(potential_slug) is not None
        ):
            return f"A problem set with similar title already exists (slug: {potential_slug})"

        return None

    @staticmethod
    def create_problem_set_with_problems(
        problem_set: "ProblemSet", problem_slugs: list[str]
    ) -> dict[str, Any]:
        """
        Create problem set with problem memberships.

        Args:
            problem_set: ProblemSet instance
            problem_slugs: List of problem slugs to add

        Returns:
            Dictionary with results
        """
        import json

        # Parse JSON string if needed
        if isinstance(problem_slugs, str):
            try:
                problem_slugs = json.loads(problem_slugs)
            except json.JSONDecodeError:
                raise ValidationError(
                    "Invalid problem_slugs format - must be a JSON array"
                ) from None

        # Validate that problem_slugs is a list
        if not isinstance(problem_slugs, list):
            raise ValidationError("problem_slugs must be an array")

        # Collect results
        missing_problems = []
        added_problems = []

        for order, slug in enumerate(problem_slugs):
            problem = ProblemRepository.get_problem_by_slug(slug)
            if problem:
                ProblemSetMembershipRepository.create_membership(
                    problem_set=problem_set, problem=problem, order=order
                )
                added_problems.append(slug)
            else:
                missing_problems.append(slug)

        # Report if some problems were not found
        if missing_problems:
            logger.warning(
                f"Problem set created but some problems not found: {missing_problems}"
            )

        return {
            "problems_added": len(added_problems),
            "missing_problems": missing_problems,
        }

    @staticmethod
    def update_problem_set_with_problems(
        problem_set: "ProblemSet", problem_slugs: list[str] | None
    ) -> dict[str, Any]:
        """
        Update problem set with new problem memberships.

        Args:
            problem_set: ProblemSet instance
            problem_slugs: List of problem slugs to set (None to skip)

        Returns:
            Dictionary with results
        """
        import json

        if problem_slugs is None:
            return {}

        # Parse JSON string if needed
        if isinstance(problem_slugs, str):
            try:
                problem_slugs = json.loads(problem_slugs)
            except json.JSONDecodeError:
                raise ValidationError(
                    "Invalid problem_slugs format - must be a JSON array"
                ) from None

        # Validate that problem_slugs is a list
        if not isinstance(problem_slugs, list):
            raise ValidationError("problem_slugs must be an array")

        # Clear existing memberships
        ProblemSetMembershipRepository.delete_problem_set_memberships(problem_set)

        # Collect results
        missing_problems = []
        added_problems = []

        # Add new memberships
        for order, slug in enumerate(problem_slugs):
            problem = ProblemRepository.get_problem_by_slug(slug)
            if problem:
                ProblemSetMembershipRepository.create_membership(
                    problem_set=problem_set, problem=problem, order=order
                )
                added_problems.append(slug)
            else:
                missing_problems.append(slug)

        # Report if some problems were not found
        if missing_problems:
            logger.warning(
                f"Problem set updated but some problems not found: {missing_problems}"
            )

        return {
            "problems_updated": len(added_problems),
            "missing_problems": missing_problems,
        }

    @staticmethod
    def get_all_problems_optimized() -> list:
        """
        Get all problems with optimized queries for admin interface.

        Returns:
            List with select_related and prefetch_related optimizations
        """
        return ProblemRepository.get_all_problems()

    @staticmethod
    def get_problem_by_slug(slug: str) -> Optional["Problem"]:
        """
        Get a problem by slug.

        Args:
            slug: Problem slug

        Returns:
            Problem instance or None
        """
        return ProblemRepository.get_problem_by_slug(slug)

    @staticmethod
    def get_problem_set_by_slug(slug: str) -> Optional["ProblemSet"]:
        """
        Get a problem set by slug.

        Args:
            slug: Problem set slug

        Returns:
            ProblemSet instance or None
        """
        return ProblemRepository.get_problem_set_by_slug(slug)

    @staticmethod
    def create_problem(validated_data: dict) -> "Problem":
        """
        Create a new problem using repository.

        Args:
            validated_data: Validated problem data

        Returns:
            Created Problem instance
        """
        return ProblemRepository.create(**validated_data)

    @staticmethod
    def validate_programming_language(
        problem_type: str, language: str, problem: Optional["Problem"] = None
    ) -> str | None:
        """Check a programming language for a new or existing problem.

        The language must be supported by the problem type's handler and
        enabled by ``settings.ENABLED_PROGRAMMING_LANGUAGES`` (an existing
        problem may keep a language that has since been disabled), and an
        existing problem's language cannot change once it has submissions.

        Args:
            problem_type: Registered handler type, e.g. ``"eipl"``.
            language: Requested programming language key.
            problem: The problem being updated, or ``None`` on create.

        Returns:
            An error message, or ``None`` if the language is acceptable.
        """
        from purplex.submissions.repositories import SubmissionRepository

        from .language_service import LanguageService
        from .validation_service import ProblemValidationService

        is_valid, error = ProblemValidationService.validate_programming_language(
            problem_type, language
        )
        if not is_valid:
            return error
        changed = problem is None or language != problem.programming_language
        if changed and not LanguageService.is_enabled(language):
            return f"{LANGUAGES[language].label} is not enabled on this server"
        if problem is not None and language != problem.programming_language:
            submission_count = SubmissionRepository.count_for_problem(problem)
            if submission_count:
                return (
                    "The programming language cannot be changed because this "
                    f"problem has {submission_count} student submission(s)."
                )
        return None

    @staticmethod
    def resolve_test_run_language(data: dict) -> tuple[str, str | None, str | None]:
        """Language and signature for testing a reference solution.

        Args:
            data: The test request: ``programming_language`` (default
                Python) and ``function_signature``.

        Returns:
            ``(language, signature, error)``. ``error`` is a message when the
            language is unknown, not enabled, or needs a signature that is
            missing; nothing should run then.
        """
        from .language_service import LanguageService

        language = data.get("programming_language") or DEFAULT_LANGUAGE
        signature = data.get("function_signature") or None
        if not isinstance(language, str) or language not in LANGUAGES:
            return (
                DEFAULT_LANGUAGE,
                None,
                (f"Unknown programming language: {language!r}"),
            )
        label = LANGUAGES[language].label
        if not LanguageService.is_enabled(language):
            return language, None, f"{label} is not enabled on this server"
        if language != DEFAULT_LANGUAGE and not isinstance(signature, str):
            return (
                language,
                None,
                (f"function_signature is required to test {label} code"),
            )
        return language, signature, None

    @staticmethod
    def validate_language_definition(
        attrs: dict, problem: Optional["Problem"] = None
    ) -> dict[str, list[str]]:
        """Check a problem being written against its language's rules.

        Merges ``attrs`` (validated serializer data, possibly partial) over
        the existing ``problem``, so a partial update is checked as the
        problem will be saved: the stored test cases are checked when the
        update leaves them out. A Refute problem's claim predicate and known
        counterexample are checked too, and its reference solution is
        compiled. Python problems get no checks here.

        Args:
            attrs: Validated fields being written.
            problem: The problem being updated, or ``None`` on create.

        Returns:
            Field name to error messages; empty when the problem is valid.
        """
        from .oracle_service import OracleService
        from .probe_service import validate_probe_input
        from .test_case_service import TestCaseService
        from .validation_service import ProblemValidationService

        def current(field: str) -> Any:
            if field in attrs:
                return attrs[field]
            return getattr(problem, field, None) if problem is not None else None

        language = current("programming_language") or DEFAULT_LANGUAGE
        if language == DEFAULT_LANGUAGE or language not in LANGUAGES:
            return {}
        if "test_cases" in attrs:
            test_cases = attrs["test_cases"] or []
        elif problem is not None:
            test_cases = TestCaseService.get_test_cases_for_testing(problem)
        else:
            test_cases = []
        errors: dict[str, list[str]] = {}
        for field, message in ProblemValidationService.validate_language_definition(
            language,
            current("function_signature") or "",
            current("function_name") or "",
            current("reference_solution") or "",
            test_cases,
        ):
            errors.setdefault(field, []).append(message)
        if "function_signature" in errors:
            return errors  # the checks below read its parameters

        # Refute only: other problem types have neither field.
        signature = current("function_signature") or ""
        predicate_error = ProblemValidationService.validate_claim_predicate(
            current("claim_predicate") or "", signature
        )
        if predicate_error:
            errors["claim_predicate"] = [predicate_error]
        counterexample = current("expected_counterexample")
        if counterexample:
            if not isinstance(counterexample, dict):
                errors["expected_counterexample"] = [
                    "Must be an object mapping parameter names to values"
                ]
            else:
                is_valid, message = validate_probe_input(
                    signature, counterexample, language=language
                )
                if not is_valid:
                    errors["expected_counterexample"] = [message]

        # The other types' editors run the reference solution against the test
        # cases. Refute has none, so a mistake would first reach the students.
        if not errors and current("claim_text") is not None:
            solution = current("reference_solution") or ""
            message = OracleService.compile_error(
                solution,
                default_function_name(get_language(language), signature, solution)
                or "f",
                language=language,
                signature=signature,
            )
            if message:
                errors["reference_solution"] = [
                    f"The reference solution does not compile:\n{message}"
                ]
        return errors

    @staticmethod
    def validate_claim_predicate(
        attrs: dict, problem: Optional["Problem"] = None
    ) -> str | None:
        """Check a Refute problem's claim predicate as it will be saved.

        Every save needs one: without it, grading falls back to matching words
        of the claim. A problem stored without one still loads and grades.
        A Python problem's predicate is only checked when it, the signature or
        the language is new, so a stored one never stops a save;
        ``validate_language_definition`` checks the other languages.

        Args:
            attrs: Validated fields being written, possibly partial.
            problem: The problem being updated, or ``None`` on create.

        Returns:
            An error message, or ``None`` when the problem may be saved.
        """
        from .validation_service import ProblemValidationService

        def current(field: str) -> str:
            return attrs.get(field, getattr(problem, field, None)) or ""

        predicate = current("claim_predicate")
        if not predicate.strip():
            return (
                "A claim predicate is required: a Python expression that is True "
                "when the claim holds (for example: result > 0)"
            )
        if (current("programming_language") or DEFAULT_LANGUAGE) != DEFAULT_LANGUAGE:
            return None
        is_new = problem is None or any(
            current(field) != (getattr(problem, field, None) or "")
            for field in (
                "claim_predicate",
                "function_signature",
                "programming_language",
            )
        )
        if not is_new:
            return None
        return ProblemValidationService.validate_claim_predicate(
            predicate, current("function_signature")
        )

    @staticmethod
    def validate_probe_settings(
        attrs: dict, problem: Optional["Problem"] = None
    ) -> dict[str, str]:
        """Check a probeable problem's probe settings as they will be saved.

        Args:
            attrs: Validated fields being written, possibly partial.
            problem: The problem being updated, or ``None`` on create.

        Returns:
            Field name to error message; empty when the settings are valid.
        """
        from .probe_service import validate_probe_input

        def current(field: str) -> Any:
            return attrs.get(field, getattr(problem, field, None))

        errors = probe_settings_errors(current)
        default_probe = current("default_probe")
        if default_probe is None:
            return errors
        if not isinstance(default_probe, dict):
            errors["default_probe"] = (
                "Must be an object mapping parameter names to values"
            )
            return errors
        # Checked on every save, so a changed signature cannot strand it.
        is_valid, message = validate_probe_input(
            current("function_signature") or "",
            default_probe,
            language=current("programming_language") or DEFAULT_LANGUAGE,
        )
        if not is_valid:
            errors["default_probe"] = message
        return errors

    @staticmethod
    def validate_test_case_for_language(
        problem: "Problem", test_case: dict
    ) -> list[str]:
        """Check one test case being added to or changed on ``problem``.

        Args:
            problem: The problem the test case belongs to.
            test_case: Its ``inputs`` and ``expected_output``.

        Returns:
            Error messages; empty when the test case fits the problem.
        """
        from .validation_service import ProblemValidationService

        errors = ProblemValidationService.validate_language_definition(
            problem.programming_language,
            getattr(problem, "function_signature", "") or "",
            getattr(problem, "function_name", "") or "",
            "",
            [test_case],
        )
        return [message for _, message in errors]

    @staticmethod
    def update_problem(instance: "Problem", validated_data: dict) -> "Problem":
        """
        Update an existing problem.

        Args:
            instance: Problem instance to update
            validated_data: Validated data for update

        Returns:
            Updated Problem instance
        """
        return ProblemRepository.update_problem(instance, **validated_data)

    @staticmethod
    def get_categories_by_ids(category_ids: list[int]) -> list["ProblemCategory"]:
        """
        Get categories by their IDs.

        Args:
            category_ids: List of category IDs

        Returns:
            List of ProblemCategory model instances
        """
        return ProblemCategoryRepository.get_categories_by_ids(category_ids)

    @staticmethod
    def validate_test_case_ids(problem: "Problem", test_cases: list[dict]) -> list[str]:
        """Check that the ids in a payload name this problem's test cases, once each.

        Args:
            problem: The problem being updated.
            test_cases: Its test cases as sent; a new one has no ``id``.

        Returns:
            Error messages; empty when the ids are valid.
        """
        known = {tc.id for tc in TestCaseRepository.get_problem_test_cases(problem)}
        errors = []
        seen = set()
        for number, test_case in enumerate(test_cases, start=1):
            test_case_id = test_case.get("id")
            if test_case_id is None:
                continue
            if test_case_id not in known:
                errors.append(
                    f"Test {number}: this problem has no test case with id "
                    f"{test_case_id}. It may have been deleted; reload the problem."
                )
            elif test_case_id in seen:
                errors.append(f"Test {number}: test case {test_case_id} is sent twice.")
            seen.add(test_case_id)
        return errors

    @staticmethod
    def with_kept_values(
        problem: Optional["Problem"], test_cases: list[dict]
    ) -> list[dict]:
        """Put the stored values where the author did not edit them.

        See ``TestCaseRepository.with_kept_values``.
        """
        return TestCaseRepository.with_kept_values(problem, test_cases)

    @staticmethod
    def save_test_cases(problem: "Problem", test_cases: list[dict]) -> None:
        """Make ``test_cases``, in this order, the test cases of ``problem``.

        Stored ones are updated in place, so past results keep their test. Call
        it in a transaction.

        Args:
            problem: The problem being saved.
            test_cases: Validated data; ``id`` names a stored test case.
        """
        TestCaseRepository.save_problem_test_cases(problem, test_cases)

    @staticmethod
    def create_course(validated_data: dict) -> "Course":
        """
        Create a new course using repository.

        Args:
            validated_data: Validated course data

        Returns:
            Created Course instance
        """
        from ..repositories import CourseRepository

        return CourseRepository.create(**validated_data)

    @staticmethod
    def get_problem_set_by_id(problem_set_id: int) -> Optional["ProblemSet"]:
        """
        Get a problem set by ID.

        Args:
            problem_set_id: Problem set ID

        Returns:
            ProblemSet instance or None
        """
        return ProblemSetRepository.get_by_id(problem_set_id)

    @staticmethod
    def create_course_problem_set(
        course: "Course", problem_set: "ProblemSet", order: int = 0
    ) -> "CourseProblemSet":
        """
        Create a course-problem set relationship.

        Args:
            course: Course instance
            problem_set: ProblemSet instance
            order: Order in the course

        Returns:
            Created CourseProblemSet instance
        """
        from ..repositories import CourseProblemSetRepository

        return CourseProblemSetRepository.create(
            course=course, problem_set=problem_set, order=order
        )

    @staticmethod
    def check_course_exists(course_id: str) -> bool:
        """
        Check if a course with the given course_id exists.

        Args:
            course_id: Course ID to check

        Returns:
            True if course exists, False otherwise
        """
        from ..repositories import CourseRepository

        return CourseRepository.course_exists(course_id)

    @staticmethod
    def get_test_case(test_case_id: int, problem_slug: str) -> Optional["TestCase"]:
        """
        Get a test case by ID and problem slug.

        Args:
            test_case_id: Test case ID
            problem_slug: Problem slug for validation

        Returns:
            TestCase instance or None
        """
        problem = ProblemRepository.get_problem_by_slug(problem_slug)
        if not problem:
            return None

        # Get the test case and verify it belongs to the problem
        return ProblemRepository.get_problem_test_case_by_id(
            problem, test_case_id, include_hidden=True
        )

    @staticmethod
    def delete_problem(problem: "Problem") -> dict:
        """
        Delete a problem.

        Args:
            problem: Problem instance to delete

        Returns:
            Dict with 'success' bool and optional 'error' message
        """
        from purplex.submissions.repositories import SubmissionRepository

        # Check for existing submissions
        submission_count = SubmissionRepository.count_for_problem(problem)
        if submission_count > 0:
            return {
                "success": False,
                "error": f"This problem has {submission_count} student submission(s). To preserve academic records, problems with submissions cannot be deleted. You can deactivate the problem instead to hide it from students.",
            }

        try:
            problem.delete()
            return {"success": True}
        except Exception as e:
            logger.error(f"Failed to delete problem {problem.slug}: {str(e)}")
            return {"success": False, "error": f"Failed to delete problem: {str(e)}"}

    @staticmethod
    def delete_problem_set(problem_set: "ProblemSet") -> bool:
        """
        Delete a problem set.

        Args:
            problem_set: ProblemSet instance to delete

        Returns:
            True if deleted successfully
        """
        try:
            problem_set.delete()
            return True
        except Exception as e:
            logger.error(f"Failed to delete problem set {problem_set.slug}: {str(e)}")
            return False

    @staticmethod
    def delete_test_case(test_case_id: int) -> bool:
        """
        Delete a test case by ID.

        Args:
            test_case_id: Test case ID to delete

        Returns:
            True if deleted successfully
        """
        return TestCaseRepository.delete_test_case(test_case_id)

    @staticmethod
    def update_problem_set_relations(
        problem: "Problem", problem_sets: list["ProblemSet"]
    ) -> None:
        """
        Update problem set relationships for a problem.

        Args:
            problem: Problem instance
            problem_sets: List of ProblemSet instances to associate
        """
        # Clear existing memberships for this problem
        ProblemSetMembershipRepository.delete_problem_memberships(problem)

        # Create new memberships with proper ordering
        for problem_set in problem_sets:
            # Get the current count of problems in the set for ordering
            order = ProblemSetMembershipRepository.count_problem_set_memberships(
                problem_set
            )
            ProblemSetMembershipRepository.create_membership(
                problem_set=problem_set, problem=problem, order=order
            )
