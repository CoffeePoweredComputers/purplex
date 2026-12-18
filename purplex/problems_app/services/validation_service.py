"""Problem validation service."""

import re

from ..languages import DEFAULT_LANGUAGE, LANGUAGES, get_language


class ProblemValidationService:
    """Service for validating problem definitions and user inputs"""

    # Python keywords that cannot be used as function names
    PYTHON_KEYWORDS = {
        "and",
        "as",
        "assert",
        "break",
        "class",
        "continue",
        "def",
        "del",
        "elif",
        "else",
        "except",
        "exec",
        "finally",
        "for",
        "from",
        "global",
        "if",
        "import",
        "in",
        "is",
        "lambda",
        "not",
        "or",
        "pass",
        "print",
        "raise",
        "return",
        "try",
        "while",
        "with",
        "yield",
        "None",
        "True",
        "False",
    }

    # Validation constants
    MIN_TITLE_LENGTH = 3
    MAX_TITLE_LENGTH = 200
    MIN_DESCRIPTION_LENGTH = 10

    @staticmethod
    def validate_problem_data(data: dict) -> tuple[bool, str | None]:
        """
        Validate problem data before saving

        Returns:
            (is_valid, error_message)
        """
        problem_type = data.get("problem_type", "eipl")

        # Title is always required
        if not data.get("title"):
            return False, "title is required"

        # Title validation
        title = data["title"].strip()
        if len(title) < ProblemValidationService.MIN_TITLE_LENGTH:
            return (
                False,
                f"Title must be at least {ProblemValidationService.MIN_TITLE_LENGTH} characters long",
            )
        if len(title) > ProblemValidationService.MAX_TITLE_LENGTH:
            return (
                False,
                f"Title must not exceed {ProblemValidationService.MAX_TITLE_LENGTH} characters",
            )

        # MCQ-specific validation
        if problem_type == "mcq":
            # MCQ requires description (the question text)
            if not data.get("description"):
                return (
                    False,
                    "Description is required for MCQ problems (this is the question text)",
                )
            # MCQ doesn't need reference_solution or function_signature
            return True, None

        # For non-MCQ problems: require reference_solution and function_signature
        required_fields = ["reference_solution", "function_signature"]
        for field in required_fields:
            if not data.get(field):
                return False, f"{field} is required"

        # Description validation (optional for non-MCQ)
        if data.get("description"):
            description = data["description"].strip()
            # Only validate if provided (for backwards compatibility)
            if (
                description
                and len(description) < ProblemValidationService.MIN_DESCRIPTION_LENGTH
            ):
                return (
                    False,
                    f"Description must be at least {ProblemValidationService.MIN_DESCRIPTION_LENGTH} characters long",
                )

        # Function name validation (now optional - auto-extracted from reference solution)
        if data.get("function_name"):
            function_name = data["function_name"]
            is_valid, error = ProblemValidationService.validate_function_name(
                function_name
            )
            if not is_valid:
                return False, error

        # Function signature validation (required for test case parsing)
        function_signature = data["function_signature"].strip()
        if not function_signature.startswith("def"):
            return False, "Function signature must start with 'def'"
        if ":" not in function_signature:
            return (
                False,
                "Function signature must include type hints (e.g., def func(x: int) -> int:)",
            )

        # Reference solution validation (now required)
        ref_solution = data["reference_solution"].strip()
        if not ref_solution.startswith("def"):
            return False, "Reference solution must be a valid function definition"

        # Extract and validate function name from reference solution if not provided
        if not data.get("function_name"):
            language = get_language(
                data.get("programming_language") or DEFAULT_LANGUAGE
            )
            extracted_name = language.extract_function_name(ref_solution)
            if extracted_name is None:
                return (
                    False,
                    "Reference solution must contain a valid function definition with a function name",
                )
            # Optionally validate the extracted function name
            is_valid, error = ProblemValidationService.validate_function_name(
                extracted_name
            )
            if not is_valid:
                return False, f"Function name in reference solution is invalid: {error}"

        return True, None

    @staticmethod
    def validate_programming_language(
        problem_type: str, language: str
    ) -> tuple[bool, str | None]:
        """Validate that a problem type supports a programming language.

        Args:
            problem_type: Registered handler type, e.g. ``"eipl"``.
            language: Programming language key, e.g. ``"python"``.

        Returns:
            (is_valid, error_message)
        """
        from ..handlers import get_handler

        if language not in LANGUAGES:
            return False, f"Unknown programming language: '{language}'"
        if language not in get_handler(problem_type).SUPPORTED_LANGUAGES:
            return (
                False,
                f"{LANGUAGES[language].label} is not supported for "
                f"'{problem_type}' problems",
            )
        return True, None

    @staticmethod
    def validate_function_name(name: str) -> tuple[bool, str]:
        """
        Validate Python function name

        Args:
            name: Function name to validate

        Returns:
            tuple[bool, str]: (is_valid, error_message)
        """
        if not name:
            return False, "Function name cannot be empty"

        # Check Python identifier pattern
        if not re.match(r"^[a-zA-Z_][a-zA-Z0-9_]*$", name):
            return False, "Function name must be a valid Python identifier"

        # Check against Python keywords
        if name.lower() in ProblemValidationService.PYTHON_KEYWORDS:
            return (
                False,
                f"'{name}' is a Python keyword and cannot be used as a function name",
            )

        # Check for common conventions
        if name.startswith("__") and name.endswith("__"):
            return (
                False,
                "Dunder methods (names starting and ending with __) are not allowed",
            )

        return True, ""
