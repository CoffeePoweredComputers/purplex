"""
Management command to seed E2E test data for Playwright tests.

Runs AFTER create_test_users, which creates users and the CS101-2024 course.
Creates problems, problem sets, test cases, hints, and progress data
needed for comprehensive E2E testing.

Idempotent: safe to run multiple times via get_or_create.
"""

from django.core.management.base import BaseCommand

from purplex.config.environment import config


class Command(BaseCommand):
    help = (
        "Seeds E2E test data (problems, problem sets, hints, etc.) for Playwright tests"
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--force",
            action="store_true",
            help="Force creation even in non-development environment",
        )

    def handle(self, *args, **options):
        if not config.is_development and not options["force"]:
            self.stdout.write(
                self.style.ERROR(
                    "E2E seed data can only be created in development environment.\n"
                    "Use --force to override this check (not recommended)."
                )
            )
            return

        if not config.is_development:
            self.stdout.write(
                self.style.WARNING(
                    "WARNING: Seeding E2E data in non-development environment!"
                )
            )

        # Import models inside handle to avoid import issues at module load time
        from datetime import timedelta

        from django.contrib.auth.models import User
        from django.utils import timezone

        from purplex.problems_app.models import (
            Course,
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
            PromptProblem,
            RefuteProblem,
            TestCase,
            UserProgress,
        )
        from purplex.submissions.models import Submission
        from purplex.users_app.models import (
            ConsentMethod,
            ConsentType,
            UserConsent,
        )

        # ------------------------------------------------------------------
        # Look up prerequisite objects created by create_test_users
        # ------------------------------------------------------------------
        try:
            instructor = User.objects.get(username="instructor")
            student = User.objects.get(username="student")
            admin = User.objects.get(username="admin")
        except User.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(
                    "Required test users not found. Run create_test_users first."
                )
            )
            raise

        try:
            course = Course.all_objects.get(course_id="CS101-2024")
        except Course.DoesNotExist:
            self.stdout.write(
                self.style.ERROR(
                    "CS101-2024 course not found. Run create_test_users first."
                )
            )
            raise

        # ------------------------------------------------------------------
        # 1. Categories
        # ------------------------------------------------------------------
        cat_arrays, created = ProblemCategory.objects.get_or_create(
            slug="arrays",
            defaults={"name": "Arrays", "description": "Array manipulation problems"},
        )
        self._report("ProblemCategory", "Arrays", created)

        cat_loops, created = ProblemCategory.objects.get_or_create(
            slug="loops",
            defaults={"name": "Loops", "description": "Loop-based problems"},
        )
        self._report("ProblemCategory", "Loops", created)

        # ------------------------------------------------------------------
        # 2. Problems (one per type, deterministic slugs)
        # ------------------------------------------------------------------
        mcq, created = McqProblem.objects.get_or_create(
            slug="e2e-mcq-1",
            defaults={
                "title": "E2E: What is a variable?",
                "question_text": (
                    "Which of the following best describes a variable in Python?"
                ),
                "options": [
                    {
                        "id": "a",
                        "text": "A named storage location in memory",
                        "is_correct": True,
                        "explanation": "Correct! A variable stores a value.",
                    },
                    {
                        "id": "b",
                        "text": "A type of loop",
                        "is_correct": False,
                        "explanation": "A loop is a control flow structure.",
                    },
                    {
                        "id": "c",
                        "text": "A built-in function",
                        "is_correct": False,
                        "explanation": "Functions are callable objects.",
                    },
                    {
                        "id": "d",
                        "text": "A comment in code",
                        "is_correct": False,
                        "explanation": "Comments are ignored by the interpreter.",
                    },
                ],
                "allow_multiple": False,
                "grading_mode": "deterministic",
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("McqProblem", "e2e-mcq-1", created)
        mcq.categories.add(cat_arrays, cat_loops)

        eipl, created = EiplProblem.objects.get_or_create(
            slug="e2e-eipl-1",
            defaults={
                "title": "E2E: Sum of List",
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
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("EiplProblem", "e2e-eipl-1", created)
        eipl.categories.add(cat_arrays, cat_loops)

        prompt, created = PromptProblem.objects.get_or_create(
            slug="e2e-prompt-1",
            defaults={
                "title": "E2E: Describe the Algorithm",
                "description": "Look at the image and describe the algorithm shown.",
                "function_signature": "def algorithm() -> str",
                "function_name": "algorithm",
                "reference_solution": 'def algorithm():\n    return "sorted"',
                "image_url": "https://example.com/e2e-algorithm.png",
                "image_alt_text": "A flowchart showing a sorting algorithm",
                "difficulty": "intermediate",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("PromptProblem", "e2e-prompt-1", created)
        prompt.categories.add(cat_arrays)

        prompt_terminal, created = PromptProblem.objects.get_or_create(
            slug="e2e-prompt-terminal-1",
            defaults={
                "title": "E2E: Describe the Program Output",
                "description": "Look at the terminal interaction and describe what the program does.",
                "function_signature": "def square(x: int) -> int",
                "function_name": "square",
                "reference_solution": "def square(x):\n    return x ** 2",
                "display_mode": "terminal",
                "display_data": {
                    "schema_version": 1,
                    "runs": [
                        {
                            "label": "Run 1",
                            "interactions": [
                                {"type": "output", "text": "Enter a number: "},
                                {"type": "input", "text": "5"},
                                {"type": "output", "text": "The square is: 25"},
                            ],
                        },
                        {
                            "label": "Run 2",
                            "interactions": [
                                {"type": "output", "text": "Enter a number: "},
                                {"type": "input", "text": "-3"},
                                {"type": "output", "text": "The square is: 9"},
                            ],
                        },
                    ],
                },
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("PromptProblem", "e2e-prompt-terminal-1", created)
        prompt_terminal.categories.add(cat_arrays)

        prompt_table, created = PromptProblem.objects.get_or_create(
            slug="e2e-prompt-table-1",
            defaults={
                "title": "E2E: Describe the Function",
                "description": "Look at the function call table and describe what the function does.",
                "function_signature": "def add(a: int, b: int) -> int",
                "function_name": "add",
                "reference_solution": "def add(a, b):\n    return a + b",
                "display_mode": "function_table",
                "display_data": {
                    "schema_version": 1,
                    "calls": [
                        {"args": [2, 3], "return_value": 5},
                        {"args": [0, 0], "return_value": 0},
                        {"args": [-1, 1], "return_value": 0},
                        {"args": [10, 20], "return_value": 30},
                    ],
                },
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("PromptProblem", "e2e-prompt-table-1", created)
        prompt_table.categories.add(cat_arrays)

        debugfix, created = DebugFixProblem.objects.get_or_create(
            slug="e2e-debugfix-1",
            defaults={
                "title": "E2E: Fix the Loop",
                "description": "The function should sum numbers from 1 to n, but it has a bug.",
                "function_signature": "def sum_to_n(n: int) -> int",
                "function_name": "sum_to_n",
                "reference_solution": (
                    "def sum_to_n(n):\n"
                    "    total = 0\n"
                    "    for i in range(1, n + 1):\n"
                    "        total += i\n"
                    "    return total"
                ),
                "buggy_code": (
                    "def sum_to_n(n):\n"
                    "    total = 0\n"
                    "    for i in range(1, n):  # Bug: should be n + 1\n"
                    "        total += i\n"
                    "    return total"
                ),
                "bug_hints": [
                    {"level": 1, "text": "Check the range boundaries"},
                    {"level": 2, "text": "range(1, n) excludes n itself"},
                ],
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("DebugFixProblem", "e2e-debugfix-1", created)
        debugfix.categories.add(cat_loops)

        probeable_code, created = ProbeableCodeProblem.objects.get_or_create(
            slug="e2e-probeable-code-1",
            defaults={
                "title": "E2E: Probe the Function",
                "description": "The client wants this list tidied up. Ask what they mean.",
                "function_signature": "def mystery(lst: list[int]) -> list[int]",
                "function_name": "mystery",
                "reference_solution": ("def mystery(lst):\n    return sorted(lst)"),
                "probe_mode": "explore",
                "max_probes": 10,
                "cooldown_attempts": 3,
                "cooldown_refill": 5,
                "difficulty": "intermediate",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("ProbeableCodeProblem", "e2e-probeable-code-1", created)
        probeable_code.categories.add(cat_arrays)

        # Primitive-typed signature so the probe panel's client-side type
        # validation (issue #135) can be exercised end to end.
        probeable_typed, created = ProbeableCodeProblem.objects.get_or_create(
            slug="e2e-probeable-code-typed",
            defaults={
                "title": "E2E: Probe a Typed Function",
                "description": "The client wants a new number from an old one. Ask what they mean.",
                "function_signature": "def double(n: int) -> int",
                "function_name": "double",
                "reference_solution": "def double(n):\n    return n * 2",
                "probe_mode": "explore",
                "max_probes": 10,
                "cooldown_attempts": 3,
                "cooldown_refill": 5,
                "difficulty": "beginner",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("ProbeableCodeProblem", "e2e-probeable-code-typed", created)
        probeable_typed.categories.add(cat_arrays)

        probeable_spec, created = ProbeableSpecProblem.objects.get_or_create(
            slug="e2e-probeable-spec-1",
            defaults={
                "title": "E2E: Probe the Spec",
                "description": "The client wants a number computed from x. Ask what they mean.",
                "function_signature": "def discover(x: int) -> int",
                "function_name": "discover",
                "reference_solution": "def discover(x):\n    return x ** 2",
                "probe_mode": "cooldown",
                "max_probes": 10,
                "cooldown_attempts": 3,
                "cooldown_refill": 5,
                "difficulty": "intermediate",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("ProbeableSpecProblem", "e2e-probeable-spec-1", created)
        probeable_spec.categories.add(cat_loops)

        refute, created = RefuteProblem.objects.get_or_create(
            slug="e2e-refute-1",
            defaults={
                "title": "E2E: Find Counterexample",
                "question_text": "Find an input that disproves the claim below.",
                "claim_text": "The function always returns a positive number",
                "claim_predicate": "result > 0",
                "reference_solution": "def f(x):\n    return x * 2",
                "function_signature": "def f(x: int) -> int",
                "expected_counterexample": {"x": -5},
                "grading_mode": "deterministic",
                "difficulty": "intermediate",
                "is_active": True,
                "created_by": instructor,
            },
        )
        self._report("RefuteProblem", "e2e-refute-1", created)
        refute.categories.add(cat_arrays)

        all_problems = [
            mcq,
            eipl,
            prompt,
            debugfix,
            probeable_code,
            probeable_spec,
            refute,
        ]

        # ------------------------------------------------------------------
        # 2b. Additional problems created by admin (ensures admin list >10)
        # ------------------------------------------------------------------
        admin_mcq, created = McqProblem.objects.get_or_create(
            slug="e2e-admin-mcq-1",
            defaults={
                "title": "E2E Admin: Data Types",
                "question_text": "Which of the following is an immutable data type in Python?",
                "options": [
                    {
                        "id": "a",
                        "text": "list",
                        "is_correct": False,
                        "explanation": "Lists are mutable.",
                    },
                    {
                        "id": "b",
                        "text": "dict",
                        "is_correct": False,
                        "explanation": "Dicts are mutable.",
                    },
                    {
                        "id": "c",
                        "text": "tuple",
                        "is_correct": True,
                        "explanation": "Correct! Tuples are immutable.",
                    },
                    {
                        "id": "d",
                        "text": "set",
                        "is_correct": False,
                        "explanation": "Sets are mutable.",
                    },
                ],
                "allow_multiple": False,
                "grading_mode": "deterministic",
                "difficulty": "beginner",
                "is_active": True,
                "created_by": admin,
            },
        )
        self._report("McqProblem", "e2e-admin-mcq-1", created)
        admin_mcq.categories.add(cat_arrays)

        admin_eipl, created = EiplProblem.objects.get_or_create(
            slug="e2e-admin-eipl-1",
            defaults={
                "title": "E2E Admin: Max of List",
                "description": "Explain what this function does in plain language.",
                "function_signature": "def max_list(numbers: list[int]) -> int",
                "function_name": "max_list",
                "reference_solution": (
                    "def max_list(numbers):\n"
                    "    result = numbers[0]\n"
                    "    for n in numbers:\n"
                    "        if n > result:\n"
                    "            result = n\n"
                    "    return result"
                ),
                "difficulty": "beginner",
                "is_active": True,
                "created_by": admin,
            },
        )
        self._report("EiplProblem", "e2e-admin-eipl-1", created)
        admin_eipl.categories.add(cat_arrays)

        admin_debugfix, created = DebugFixProblem.objects.get_or_create(
            slug="e2e-admin-debugfix-1",
            defaults={
                "title": "E2E Admin: Fix Factorial",
                "description": "The function should compute n!, but has a bug.",
                "function_signature": "def factorial(n: int) -> int",
                "function_name": "factorial",
                "reference_solution": (
                    "def factorial(n):\n"
                    "    if n <= 1:\n"
                    "        return 1\n"
                    "    return n * factorial(n - 1)"
                ),
                "buggy_code": (
                    "def factorial(n):\n"
                    "    if n <= 1:\n"
                    "        return 0\n"
                    "    return n * factorial(n - 1)"
                ),
                "bug_hints": [
                    {"level": 1, "text": "Check the base case return value"},
                ],
                "difficulty": "beginner",
                "is_active": True,
                "created_by": admin,
            },
        )
        self._report("DebugFixProblem", "e2e-admin-debugfix-1", created)
        admin_debugfix.categories.add(cat_loops)

        admin_prompt, created = PromptProblem.objects.get_or_create(
            slug="e2e-admin-prompt-1",
            defaults={
                "title": "E2E Admin: Describe the Pattern",
                "description": "Describe the pattern shown in the image.",
                "function_signature": "def pattern() -> str",
                "function_name": "pattern",
                "reference_solution": 'def pattern():\n    return "fibonacci"',
                "image_url": "https://example.com/e2e-pattern.png",
                "image_alt_text": "A diagram showing a number pattern",
                "difficulty": "intermediate",
                "is_active": True,
                "created_by": admin,
            },
        )
        self._report("PromptProblem", "e2e-admin-prompt-1", created)
        admin_prompt.categories.add(cat_arrays)

        admin_problems = [admin_mcq, admin_eipl, admin_debugfix, admin_prompt]
        all_problems.extend(admin_problems)

        # ------------------------------------------------------------------
        # 3. Test Cases (for executable types)
        # ------------------------------------------------------------------
        # EiPL test cases
        eipl_cases = [
            {
                "inputs": [[1, 2, 3]],
                "expected_output": 6,
                "is_sample": True,
                "order": 0,
            },
            {
                "inputs": [[10, 20]],
                "expected_output": 30,
                "is_sample": True,
                "order": 1,
            },
            {"inputs": [[]], "expected_output": 0, "is_sample": False, "order": 2},
        ]
        for tc_data in eipl_cases:
            _, created = TestCase.objects.get_or_create(
                problem=eipl,
                inputs=tc_data["inputs"],
                expected_output=tc_data["expected_output"],
                defaults={
                    "is_sample": tc_data["is_sample"],
                    "is_hidden": not tc_data["is_sample"],
                    "order": tc_data["order"],
                    "description": f"sum_list({tc_data['inputs'][0]}) = {tc_data['expected_output']}",
                },
            )
            self._report("TestCase (eipl)", f"inputs={tc_data['inputs']}", created)

        # DebugFix test cases
        debugfix_cases = [
            {"inputs": [5], "expected_output": 15, "is_sample": True, "order": 0},
            {"inputs": [1], "expected_output": 1, "is_sample": False, "order": 1},
        ]
        for tc_data in debugfix_cases:
            _, created = TestCase.objects.get_or_create(
                problem=debugfix,
                inputs=tc_data["inputs"],
                expected_output=tc_data["expected_output"],
                defaults={
                    "is_sample": tc_data["is_sample"],
                    "is_hidden": not tc_data["is_sample"],
                    "order": tc_data["order"],
                    "description": f"sum_to_n({tc_data['inputs'][0]}) = {tc_data['expected_output']}",
                },
            )
            self._report("TestCase (debugfix)", f"inputs={tc_data['inputs']}", created)

        # ProbeableCode test cases
        pc_cases = [
            {
                "inputs": [[3, 1, 2]],
                "expected_output": [1, 2, 3],
                "is_sample": True,
                "order": 0,
            },
        ]
        for tc_data in pc_cases:
            _, created = TestCase.objects.get_or_create(
                problem=probeable_code,
                inputs=tc_data["inputs"],
                expected_output=tc_data["expected_output"],
                defaults={
                    "is_sample": tc_data["is_sample"],
                    "is_hidden": False,
                    "order": tc_data["order"],
                    "description": f"mystery({tc_data['inputs'][0]}) = {tc_data['expected_output']}",
                },
            )
            self._report(
                "TestCase (probeable_code)", f"inputs={tc_data['inputs']}", created
            )

        _, created = TestCase.objects.get_or_create(
            problem=probeable_typed,
            inputs=[5],
            expected_output=10,
            defaults={
                "is_sample": True,
                "is_hidden": False,
                "order": 0,
                "description": "double(5) = 10",
            },
        )
        self._report("TestCase (probeable_code_typed)", "inputs=[5]", created)

        # ------------------------------------------------------------------
        # 4. Problem Sets
        # ------------------------------------------------------------------
        ps_basics, created = ProblemSet.objects.get_or_create(
            slug="e2e-basics",
            defaults={
                "title": "E2E Basics",
                "description": "Basic problems for E2E testing",
                "is_public": True,
                "created_by": instructor,
            },
        )
        self._report("ProblemSet", "e2e-basics", created)

        ps_code, created = ProblemSet.objects.get_or_create(
            slug="e2e-code",
            defaults={
                "title": "E2E Code Challenges",
                "description": "Code challenge problems for E2E testing",
                "is_public": True,
                "created_by": instructor,
            },
        )
        self._report("ProblemSet", "e2e-code", created)

        ps_mixed, created = ProblemSet.objects.get_or_create(
            slug="e2e-mixed",
            defaults={
                "title": "E2E Mixed Set",
                "description": "Mixed problem types for E2E testing",
                "is_public": True,
                "created_by": instructor,
            },
        )
        self._report("ProblemSet", "e2e-mixed", created)

        # ProblemSetMembership: e2e-basics -> mcq, eipl
        basics_members = [(mcq, 0), (eipl, 1)]
        for problem, order in basics_members:
            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=ps_basics,
                problem=problem,
                defaults={"order": order},
            )
            self._report("ProblemSetMembership (basics)", problem.slug, created)

        # ProblemSetMembership: e2e-code -> debugfix, probeable_code, probeable_typed
        code_members = [(debugfix, 0), (probeable_code, 1), (probeable_typed, 2)]
        for problem, order in code_members:
            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=ps_code,
                problem=problem,
                defaults={"order": order},
            )
            self._report("ProblemSetMembership (code)", problem.slug, created)

        # ProblemSetMembership: e2e-mixed -> all problems
        for idx, problem in enumerate(all_problems):
            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=ps_mixed,
                problem=problem,
                defaults={"order": idx},
            )
            self._report("ProblemSetMembership (mixed)", problem.slug, created)

        # Unassigned problem sets (NOT linked to CS101-2024)
        # These provide the "available to add" items for course management tests.
        ps_admin_set, created = ProblemSet.objects.get_or_create(
            slug="e2e-admin-set",
            defaults={
                "title": "E2E Admin Set",
                "description": "Admin-created problem set (unassigned)",
                "is_public": True,
                "created_by": admin,
            },
        )
        self._report("ProblemSet", "e2e-admin-set (unassigned)", created)

        for idx, problem in enumerate(admin_problems):
            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=ps_admin_set,
                problem=problem,
                defaults={"order": idx},
            )
            self._report("ProblemSetMembership (admin-set)", problem.slug, created)

        ps_extra, created = ProblemSet.objects.get_or_create(
            slug="e2e-extra",
            defaults={
                "title": "E2E Extra Practice",
                "description": "Extra practice problems (unassigned)",
                "is_public": True,
                "created_by": instructor,
            },
        )
        self._report("ProblemSet", "e2e-extra (unassigned)", created)

        extra_members = [(admin_debugfix, 0), (admin_eipl, 1)]
        for problem, order in extra_members:
            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=ps_extra,
                problem=problem,
                defaults={"order": order},
            )
            self._report("ProblemSetMembership (extra)", problem.slug, created)

        # ------------------------------------------------------------------
        # 5. CourseProblemSet linkages to CS101-2024
        # ------------------------------------------------------------------
        now = timezone.now()

        _, created = CourseProblemSet.objects.update_or_create(
            course=course,
            problem_set=ps_basics,
            defaults={
                "order": 1,
                "due_date": now + timedelta(days=30),
                "deadline_type": "soft",
                "is_required": True,
            },
        )
        self._report("CourseProblemSet", "e2e-basics -> CS101-2024", created)

        _, created = CourseProblemSet.objects.update_or_create(
            course=course,
            problem_set=ps_code,
            defaults={
                "order": 2,
                "due_date": now - timedelta(days=7),
                "deadline_type": "soft",
                "is_required": True,
            },
        )
        self._report("CourseProblemSet", "e2e-code -> CS101-2024 (past soft)", created)

        _, created = CourseProblemSet.objects.update_or_create(
            course=course,
            problem_set=ps_mixed,
            defaults={
                "order": 3,
                "due_date": now - timedelta(days=7),
                "deadline_type": "hard",
                "is_required": True,
            },
        )
        self._report("CourseProblemSet", "e2e-mixed -> CS101-2024 (past hard)", created)

        # ------------------------------------------------------------------
        # 5b. Probeable workflows set (e2e-probeable), soft deadline in 30 days
        #
        # URL: /courses/CS101-2024/problem-set/e2e-probeable?p=<index>
        #   p=0  e2e-probeable-timed      code, timed, 3 probes, +1 per 10 min
        #   p=1  e2e-probeable-cooldown   code, cooldown 2 probes, +2 per submit
        #   p=2  e2e-probeable-locked     code, explore, 4 tests (truncation)
        #   p=3  e2e-probeable-errors     code, timed 3 (+1 per 10 min), recip(0) raises
        #   p=4  e2e-probeable-hidden     code, explore, stored hidden setting (ignored)
        #   p=5  e2e-probeable-spec-open  spec, explore, no segmentation
        #   p=6  e2e-probeable-cooldown-2 code, cooldown 1 probe, +1 per 2 submits
        #   p=7  e2e-probeable-list       code, explore, tag(items: list[str], prefix)
        #   p=8  e2e-probeable-spec-segmented  spec, explore, segment analysis
        #   p=9  e2e-probeable-refill     code, timed, 1 probe, back after 10 s
        #   p=10 e2e-probeable-spec-refill    spec, timed, 1 probe, back after 10 s
        #   p=11 e2e-probeable-reminder       code, explore, ask-first reminder
        #   p=12 e2e-probeable-spec-reminder  spec, explore, ask-first reminder
        #
        # These slugs are separate from the older probeable problems so their
        # defaults can be relied on (get_or_create ignores changed defaults).
        # ------------------------------------------------------------------
        self._seed_probeable_workflows(course, instructor, now)

        # ------------------------------------------------------------------
        # 5c. Java and C problems (e2e-languages), soft deadline in 30 days
        #
        # URL: /courses/CS101-2024/problem-set/e2e-languages?p=<index>
        #   p=0  e2e-java-debugfix-1  isSorted, >= instead of >
        #   p=1  e2e-java-eipl-1      sumPositives
        #   p=2  e2e-java-prompt-1    maxOf, function table
        #   p=3  e2e-c-debugfix-1     sumArray, loop starts at 1
        #   p=4  e2e-c-eipl-1         countZeros
        #   p=5  e2e-java-probeable-code-1  repeatWord, ask then code
        #   p=6  e2e-c-probeable-code-1     countAbove, ask then code
        #   p=7  e2e-java-probeable-spec-1  isMultiple, ask then specify
        #   p=8  e2e-c-probeable-spec-1     largestOf, ask then specify
        #   p=9  e2e-java-refute-1          doubled, claim result > n
        #   p=10 e2e-c-refute-1             lastOf, claim result is the largest
        #   p=11 e2e-python-refute-1        halve, the same flow in Python
        # ------------------------------------------------------------------
        self._seed_compiled_languages(course, admin, now)

        # ------------------------------------------------------------------
        # 6. Hints for e2e-eipl-1
        # ------------------------------------------------------------------
        _, created = ProblemHint.objects.get_or_create(
            problem=eipl,
            hint_type="variable_fade",
            defaults={
                "is_enabled": True,
                "min_attempts": 2,
                "content": {
                    "mappings": [
                        {"from": "total", "to": "running sum"},
                        {"from": "n", "to": "each number"},
                    ]
                },
            },
        )
        self._report("ProblemHint", "variable_fade for e2e-eipl-1", created)

        _, created = ProblemHint.objects.get_or_create(
            problem=eipl,
            hint_type="subgoal_highlight",
            defaults={
                "is_enabled": True,
                "min_attempts": 2,
                "content": {
                    "subgoals": [
                        {
                            "line_start": 1,
                            "line_end": 1,
                            "title": "Initialize",
                            "explanation": "Set up a variable to hold the running total.",
                        },
                        {
                            "line_start": 2,
                            "line_end": 3,
                            "title": "Accumulate",
                            "explanation": "Loop through each number and add it to the total.",
                        },
                        {
                            "line_start": 4,
                            "line_end": 4,
                            "title": "Return",
                            "explanation": "Return the computed sum.",
                        },
                    ]
                },
            },
        )
        self._report("ProblemHint", "subgoal_highlight for e2e-eipl-1", created)

        _, created = ProblemHint.objects.get_or_create(
            problem=eipl,
            hint_type="suggested_trace",
            defaults={
                "is_enabled": True,
                "min_attempts": 2,
                "content": {
                    "suggested_call": "sum_list([1, 2, 3])",
                },
            },
        )
        self._report("ProblemHint", "suggested_trace for e2e-eipl-1", created)

        # ------------------------------------------------------------------
        # 7. Prior submission for student on e2e-mcq-1
        # ------------------------------------------------------------------
        existing_sub = Submission.objects.filter(
            user=student,
            problem=mcq,
            problem_set=ps_basics,
            course=course,
            submission_type="mcq",
            is_correct=True,
        ).first()
        if not existing_sub:
            Submission.objects.create(
                user=student,
                problem=mcq,
                problem_set=ps_basics,
                course=course,
                submission_type="mcq",
                raw_input="a",
                score=100,
                is_correct=True,
                passed_all_tests=True,
                completion_status="complete",
                execution_status="completed",
            )
            created = True
        else:
            created = False
        self._report("Submission", "student -> e2e-mcq-1 (mcq)", created)

        # ------------------------------------------------------------------
        # 8. Consent record for student (behavioral tracking)
        # ------------------------------------------------------------------
        for consent_type, label in [
            (ConsentType.BEHAVIORAL_TRACKING, "behavioral_tracking"),
            (ConsentType.AI_PROCESSING, "ai_processing"),
        ]:
            existing = UserConsent.objects.filter(
                user=student,
                consent_type=consent_type,
                granted=True,
            ).exists()
            if not existing:
                UserConsent.objects.create(
                    user=student,
                    consent_type=consent_type,
                    granted=True,
                    ip_address="127.0.0.1",
                    policy_version="1.0",
                    consent_method=ConsentMethod.REGISTRATION,
                )
                self._report("UserConsent", f"{label} for student", True)
            else:
                self._report("UserConsent", f"{label} for student", False)

        # ------------------------------------------------------------------
        # 9. UserProgress for student on e2e-mcq-1
        # ------------------------------------------------------------------
        _, created = UserProgress.objects.get_or_create(
            user=student,
            problem=mcq,
            problem_set=ps_basics,
            course=course,
            defaults={
                "status": "completed",
                "best_score": 100,
                "attempts": 1,
                "successful_attempts": 1,
                "is_completed": True,
                "completion_percentage": 100,
                "grade": "complete",
                "first_attempt": now,
                "last_attempt": now,
                "completed_at": now,
            },
        )
        self._report("UserProgress", "student -> e2e-mcq-1 (completed)", created)

        # ------------------------------------------------------------------
        # Summary
        # ------------------------------------------------------------------
        self.stdout.write(
            self.style.SUCCESS(
                "\nE2E seed data ready!\n"
                f"  Categories: 2\n"
                f"  Problems: {len(all_problems)} (7 by instructor + 4 by admin)"
                " + 12 probeable workflow problems + 12 language problems\n"
                f"  Problem Sets: 6 (4 assigned to CS101-2024, 2 unassigned)\n"
                f"  CourseProblemSet linkages: 4\n"
                f"  Hints: 3 (variable_fade, subgoal_highlight, suggested_trace)\n"
                f"  Submission: 1 (student -> e2e-mcq-1)\n"
                f"  Consent: 2 (behavioral_tracking, ai_processing)\n"
                f"  Progress: 1 (student -> e2e-mcq-1 completed)"
            )
        )

    def _seed_probeable_workflows(self, course, instructor, now):
        """Seed the e2e-probeable problem set used by the probeable E2E specs.

        Test case ``inputs`` is the positional argument list, so ``add(1, 2)``
        is ``[1, 2]`` and ``clamp(5)`` is ``[5]``.

        A test that is no sample is hidden: students get a count, not a row.
        All of clamp's are samples, so its ladder has a rung for each.

        Designed outcomes on e2e-probeable-locked (tests run in order
        5, 0, -3, 20; rows after the first failure are locked):
            return n                        -> 2/4, 3 rows (1 failing), 1 locked
            return max(0, n)                -> 3/4, 4 rows (1 failing), 0 locked
            return max(0, min(n, 10))       -> 4/4, 4 rows, 0 locked
            return n // 0                   -> 0/4, 1 error row, 3 locked
            return 0 if n == 5 else <ref>   -> 3/4, 1 failing row, 3 locked
        """
        from datetime import timedelta

        from purplex.problems_app.models import (
            CourseProblemSet,
            ProbeableCodeProblem,
            ProbeableSpecProblem,
            ProblemSet,
            ProblemSetMembership,
            TestCase,
        )

        add_signature = "def add(a: int, b: int) -> int"
        add_reference = "def add(a, b):\n    return a + b"
        recip_signature = "def recip(x: int) -> int"
        recip_reference = "def recip(x):\n    return 10 // x"

        square_spec = {
            "description": "Ask the client, then write the specification.",
            "function_signature": "def square(x: int) -> int",
            "function_name": "square",
            "reference_solution": "def square(x):\n    return x * x",
            # Plain pass/fail grade: no comprehension analysis.
            "segmentation_config": {"enabled": False},
            "requires_highlevel_comprehension": False,
        }
        square_cases = [([3], 9, True), ([-2], 4, False)]

        # (model, slug, defaults, test cases as (inputs, expected, is_sample))
        specs = [
            (
                ProbeableCodeProblem,
                "e2e-probeable-timed",
                {
                    "title": "E2E Probeable: Timed Refill",
                    "description": "Ask the client, then write the code.",
                    "function_signature": add_signature,
                    "function_name": "add",
                    "reference_solution": add_reference,
                    # Long enough that no probe comes back during a test.
                    "probe_mode": "timed",
                    "max_probes": 3,
                    "refill_seconds": 600,
                },
                [([1, 2], 3, True)],
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-cooldown",
                {
                    "title": "E2E Probeable: Cooldown Mode",
                    "description": "Ask the client, then write the code.",
                    "function_signature": add_signature,
                    "function_name": "add",
                    "reference_solution": add_reference,
                    "probe_mode": "cooldown",
                    "max_probes": 2,
                    "cooldown_attempts": 1,
                    "cooldown_refill": 2,
                },
                [([1, 2], 3, True)],
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-locked",
                {
                    "title": "E2E Probeable: Locked Tests",
                    "description": "Ask the client, then write the code.",
                    "function_signature": "def clamp(n: int) -> int",
                    "function_name": "clamp",
                    "reference_solution": "def clamp(n):\n    return max(0, min(n, 10))",
                    "probe_mode": "explore",
                },
                [([5], 5, True), ([0], 0, True), ([-3], 0, True), ([20], 10, True)],
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-errors",
                {
                    "title": "E2E Probeable: Oracle Errors",
                    "description": "Ask the client, then write the code.",
                    "function_signature": recip_signature,
                    "function_name": "recip",
                    "reference_solution": recip_reference,
                    "probe_mode": "timed",
                    "max_probes": 3,
                    "refill_seconds": 600,
                },
                [([2], 5, True)],
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-hidden",
                {
                    "title": "E2E Probeable: Stored Hidden Setting",
                    "description": "Ask the client, then write the code.",
                    "function_signature": recip_signature,
                    "function_name": "recip",
                    "reference_solution": recip_reference,
                    # The retired option, as old problems stored it: ignored.
                    "show_function_signature": False,
                    "probe_mode": "explore",
                },
                [([2], 5, True)],
            ),
            (
                ProbeableSpecProblem,
                "e2e-probeable-spec-open",
                {
                    "title": "E2E Probeable: Explain It",
                    **square_spec,
                    "probe_mode": "explore",
                },
                square_cases,
            ),
            (
                # Two submissions per refill, so the exhausted hint counts
                # down through the plural and singular texts.
                ProbeableCodeProblem,
                "e2e-probeable-cooldown-2",
                {
                    "title": "E2E Probeable: Two-Submission Cooldown",
                    "description": "Ask the client, then write the code.",
                    "function_signature": add_signature,
                    "function_name": "add",
                    "reference_solution": add_reference,
                    "probe_mode": "cooldown",
                    "max_probes": 1,
                    "cooldown_attempts": 2,
                    "cooldown_refill": 1,
                },
                [([1, 2], 3, True)],
            ),
            (
                # list[str] parameter: item types are validated on both sides.
                ProbeableCodeProblem,
                "e2e-probeable-list",
                {
                    "title": "E2E Probeable: List of Strings",
                    "description": "Ask the client, then write the code.",
                    "function_signature": (
                        "def tag(items: list[str], prefix: str) -> list[str]"
                    ),
                    "function_name": "tag",
                    "reference_solution": (
                        "def tag(items, prefix):\n"
                        "    return [prefix + item for item in items]"
                    ),
                    "probe_mode": "explore",
                },
                [([["a", "b"], "x"], ["xa", "xb"], True)],
            ),
            (
                # Segment analysis shows the code only with a passed result.
                ProbeableSpecProblem,
                "e2e-probeable-spec-segmented",
                {
                    "title": "E2E Probeable: Explain It in Few Words",
                    "description": "Ask the client, then write the specification.",
                    "function_signature": "def cube(x: int) -> int",
                    "function_name": "cube",
                    "reference_solution": "def cube(x):\n    return x * x * x",
                    "probe_mode": "explore",
                    "segmentation_config": {"enabled": True},
                    "requires_highlevel_comprehension": True,
                },
                [([3], 27, True), ([-2], -8, False)],
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-refill",
                {
                    "title": "E2E Probeable: Quick Refill",
                    "description": "Ask the client, then write the code.",
                    "function_signature": add_signature,
                    "function_name": "add",
                    "reference_solution": add_reference,
                    "probe_mode": "timed",
                    "max_probes": 1,
                    "refill_seconds": 10,
                },
                [([1, 2], 3, True)],
            ),
            (
                ProbeableSpecProblem,
                "e2e-probeable-spec-refill",
                {
                    "title": "E2E Probeable: Quick Refill Spec",
                    **square_spec,
                    "probe_mode": "timed",
                    "max_probes": 1,
                    "refill_seconds": 10,
                },
                square_cases,
            ),
            (
                ProbeableCodeProblem,
                "e2e-probeable-reminder",
                {
                    "title": "E2E Probeable: Ask First",
                    "description": "Ask the client, then write the code.",
                    "function_signature": add_signature,
                    "function_name": "add",
                    "reference_solution": add_reference,
                    "probe_mode": "explore",
                    "probe_first_reminder": True,
                },
                [([1, 2], 3, True)],
            ),
            (
                ProbeableSpecProblem,
                "e2e-probeable-spec-reminder",
                {
                    "title": "E2E Probeable: Ask First Spec",
                    **square_spec,
                    "probe_mode": "explore",
                    "probe_first_reminder": True,
                },
                square_cases,
            ),
        ]

        problem_set, created = ProblemSet.objects.get_or_create(
            slug="e2e-probeable",
            defaults={
                "title": "E2E Probeable Workflows",
                "description": "Probeable problems for E2E workflow tests",
                "is_public": True,
                "created_by": instructor,
            },
        )
        self._report("ProblemSet", "e2e-probeable", created)

        for index, (model, slug, defaults, cases) in enumerate(specs):
            problem, created = model.objects.get_or_create(
                slug=slug,
                defaults={
                    **defaults,
                    "difficulty": "beginner",
                    "is_active": True,
                    "created_by": instructor,
                },
            )
            self._report(model.__name__, slug, created)

            for order, (inputs, expected, is_sample) in enumerate(cases):
                _, created = TestCase.objects.get_or_create(
                    problem=problem,
                    inputs=inputs,
                    expected_output=expected,
                    defaults={
                        "is_sample": is_sample,
                        "is_hidden": not is_sample,
                        "order": order,
                        "description": (
                            f"{problem.function_name}"
                            f"({', '.join(map(str, inputs))}) = {expected}"
                        ),
                    },
                )
                self._report(f"TestCase ({slug})", f"inputs={inputs}", created)

            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=problem_set,
                problem=problem,
                defaults={"order": index},
            )
            self._report("ProblemSetMembership (probeable)", slug, created)

        _, created = CourseProblemSet.objects.update_or_create(
            course=course,
            problem_set=problem_set,
            defaults={
                "order": 4,
                "due_date": now + timedelta(days=30),
                "deadline_type": "soft",
                "is_required": True,
            },
        )
        self._report("CourseProblemSet", "e2e-probeable -> CS101-2024", created)

    def _seed_compiled_languages(self, course, owner, now):
        """Seed the e2e-languages problem set: Java and C problems, and one
        Python Refute problem (the other Python types have open sets already).

        Owned by ``admin``, not ``instructor``: the instructor's problem list
        is paginated (25 per page, newest first) and specs expect the oldest
        seeded instructor problems on its first page.

        The signatures stay canonical Python ``def`` strings; the language
        renders them (``list[int]`` is ``int[]`` in Java and
        ``const int* nums, int nums_len`` in C). Test values are JSON.
        """
        from datetime import timedelta

        from purplex.problems_app.models import (
            CourseProblemSet,
            DebugFixProblem,
            EiplProblem,
            ProbeableCodeProblem,
            ProbeableSpecProblem,
            ProblemSet,
            ProblemSetMembership,
            PromptProblem,
            RefuteProblem,
            TestCase,
        )

        java_is_sorted = (
            "public static boolean isSorted(int[] nums) {\n"
            "    for (int i = 0; i + 1 < nums.length; i++) {\n"
            "        if (nums[i] > nums[i + 1]) {\n"
            "            return false;\n"
            "        }\n"
            "    }\n"
            "    return true;\n"
            "}"
        )
        c_sum_array = (
            "int sumArray(const int* nums, int nums_len) {\n"
            "    int total = 0;\n"
            "    for (int i = 0; i < nums_len; i++) {\n"
            "        total += nums[i];\n"
            "    }\n"
            "    return total;\n"
            "}"
        )

        # (model, slug, defaults, test cases as (inputs, expected, is_sample))
        specs = [
            (
                DebugFixProblem,
                "e2e-java-debugfix-1",
                {
                    "title": "E2E Java: Fix isSorted",
                    "description": (
                        "isSorted should return true when the numbers never "
                        "decrease, but it rejects equal neighbours."
                    ),
                    "programming_language": "java",
                    "function_signature": "def isSorted(nums: list[int]) -> bool",
                    "function_name": "isSorted",
                    "reference_solution": java_is_sorted,
                    "buggy_code": java_is_sorted.replace(
                        "nums[i] > nums[i + 1]", "nums[i] >= nums[i + 1]"
                    ),
                    "bug_hints": [
                        {"level": 1, "text": "What about equal neighbours?"},
                    ],
                },
                [
                    ([[1, 2, 3]], True, True),
                    ([[3, 1]], False, True),
                    ([[1, 1, 2]], True, True),
                    ([[]], True, False),
                ],
            ),
            (
                EiplProblem,
                "e2e-java-eipl-1",
                {
                    "title": "E2E Java: Explain sumPositives",
                    "description": "Explain what this method does in plain language.",
                    "programming_language": "java",
                    "function_signature": "def sumPositives(nums: list[int]) -> int",
                    "function_name": "sumPositives",
                    "reference_solution": (
                        "public static int sumPositives(int[] nums) {\n"
                        "    int total = 0;\n"
                        "    for (int n : nums) {\n"
                        "        if (n > 0) {\n"
                        "            total += n;\n"
                        "        }\n"
                        "    }\n"
                        "    return total;\n"
                        "}"
                    ),
                },
                [
                    ([[1, -2, 3]], 4, True),
                    ([[-5]], 0, True),
                    ([[]], 0, False),
                ],
            ),
            (
                PromptProblem,
                "e2e-java-prompt-1",
                {
                    "title": "E2E Java: Describe maxOf",
                    "description": (
                        "Look at the function call table and describe what "
                        "the method does."
                    ),
                    "programming_language": "java",
                    "function_signature": "def maxOf(a: int, b: int) -> int",
                    "function_name": "maxOf",
                    "reference_solution": (
                        "public static int maxOf(int a, int b) {\n"
                        "    return a > b ? a : b;\n"
                        "}"
                    ),
                    "display_mode": "function_table",
                    "display_data": {
                        "schema_version": 1,
                        "calls": [
                            {"args": [2, 7], "return_value": 7},
                            {"args": [9, 4], "return_value": 9},
                            {"args": [-1, -3], "return_value": -1},
                        ],
                    },
                },
                [([2, 7], 7, True), ([9, 4], 9, True), ([-1, -3], -1, False)],
            ),
            (
                DebugFixProblem,
                "e2e-c-debugfix-1",
                {
                    "title": "E2E C: Fix sumArray",
                    "description": (
                        "sumArray should add up every element, but it skips one."
                    ),
                    "programming_language": "c",
                    "function_signature": "def sumArray(nums: list[int]) -> int",
                    "function_name": "sumArray",
                    "reference_solution": c_sum_array,
                    "buggy_code": c_sum_array.replace("int i = 0;", "int i = 1;"),
                    "bug_hints": [
                        {"level": 1, "text": "Where does the loop start?"},
                    ],
                },
                [
                    ([[1, 2, 3]], 6, True),
                    ([[5]], 5, True),
                    ([[]], 0, False),
                ],
            ),
            (
                EiplProblem,
                "e2e-c-eipl-1",
                {
                    "title": "E2E C: Explain countZeros",
                    "description": "Explain what this function does in plain language.",
                    "programming_language": "c",
                    "function_signature": "def countZeros(nums: list[int]) -> int",
                    "function_name": "countZeros",
                    "reference_solution": (
                        "int countZeros(const int* nums, int nums_len) {\n"
                        "    int count = 0;\n"
                        "    for (int i = 0; i < nums_len; i++) {\n"
                        "        if (nums[i] == 0) {\n"
                        "            count++;\n"
                        "        }\n"
                        "    }\n"
                        "    return count;\n"
                        "}"
                    ),
                },
                [
                    ([[0, 1, 0]], 2, True),
                    ([[4, 5]], 0, True),
                    ([[]], 0, False),
                ],
            ),
            (
                ProbeableCodeProblem,
                "e2e-java-probeable-code-1",
                {
                    "title": "E2E Java: Probe repeatWord",
                    "description": "Ask the client, then write the code.",
                    "programming_language": "java",
                    "function_signature": (
                        "def repeatWord(word: str, times: int) -> str"
                    ),
                    "function_name": "repeatWord",
                    "reference_solution": (
                        "public static String repeatWord(String word, int times) {\n"
                        "    return word.repeat(Math.max(0, times));\n"
                        "}"
                    ),
                    "probe_mode": "explore",
                },
                [
                    (["ab", 2], "abab", True),
                    (["x", 0], "", True),
                    (["x", -1], "", False),
                ],
            ),
            (
                ProbeableCodeProblem,
                "e2e-c-probeable-code-1",
                {
                    "title": "E2E C: Probe countAbove",
                    "description": "Ask the client, then write the code.",
                    "programming_language": "c",
                    "function_signature": (
                        "def countAbove(nums: list[int], limit: int) -> int"
                    ),
                    "function_name": "countAbove",
                    "reference_solution": (
                        "int countAbove(const int* nums, int nums_len, int limit) {\n"
                        "    int count = 0;\n"
                        "    for (int i = 0; i < nums_len; i++) {\n"
                        "        if (nums[i] > limit) {\n"
                        "            count++;\n"
                        "        }\n"
                        "    }\n"
                        "    return count;\n"
                        "}"
                    ),
                    "probe_mode": "explore",
                },
                [
                    ([[1, 5, 9], 4], 2, True),
                    ([[4, 4], 4], 0, True),
                    ([[], 0], 0, False),
                ],
            ),
            (
                ProbeableSpecProblem,
                "e2e-java-probeable-spec-1",
                {
                    "title": "E2E Java: Explain isMultiple",
                    "description": "Ask the client, then write the specification.",
                    "programming_language": "java",
                    "function_signature": "def isMultiple(n: int, of: int) -> bool",
                    "function_name": "isMultiple",
                    "reference_solution": (
                        "public static boolean isMultiple(int n, int of) {\n"
                        "    return of != 0 && n % of == 0;\n"
                        "}"
                    ),
                    "probe_mode": "explore",
                    "segmentation_config": {"enabled": False},
                },
                [([6, 3], True, True), ([7, 3], False, True), ([7, 0], False, False)],
            ),
            (
                ProbeableSpecProblem,
                "e2e-c-probeable-spec-1",
                {
                    "title": "E2E C: Explain largestOf",
                    "description": "Ask the client, then write the specification.",
                    "programming_language": "c",
                    "function_signature": "def largestOf(nums: list[int]) -> int",
                    "function_name": "largestOf",
                    "reference_solution": (
                        "int largestOf(const int* nums, int nums_len) {\n"
                        "    int best = nums_len > 0 ? nums[0] : 0;\n"
                        "    for (int i = 1; i < nums_len; i++) {\n"
                        "        if (nums[i] > best) {\n"
                        "            best = nums[i];\n"
                        "        }\n"
                        "    }\n"
                        "    return best;\n"
                        "}"
                    ),
                    "probe_mode": "explore",
                    "segmentation_config": {"enabled": False},
                },
                [([[3, 8, 5]], 8, True), ([[-2, -7]], -2, True), ([[]], 0, False)],
            ),
            (
                RefuteProblem,
                "e2e-java-refute-1",
                {
                    "title": "E2E Java: Refute doubled",
                    "question_text": "Find an input that disproves the claim below.",
                    "claim_text": "doubled always returns a larger number",
                    "claim_predicate": "result > n",
                    "programming_language": "java",
                    "function_signature": "def doubled(n: int) -> int",
                    "reference_solution": (
                        "public static int doubled(int n) {\n    return n * 2;\n}"
                    ),
                    "expected_counterexample": {"n": -1},
                    "grading_mode": "deterministic",
                },
                [],
            ),
            (
                RefuteProblem,
                "e2e-c-refute-1",
                {
                    "title": "E2E C: Refute lastOf",
                    "question_text": "Find an input that disproves the claim below.",
                    "claim_text": "lastOf always returns the largest number",
                    "claim_predicate": "len(nums) == 0 or result == max(nums)",
                    "programming_language": "c",
                    "function_signature": "def lastOf(nums: list[int]) -> int",
                    "reference_solution": (
                        "int lastOf(const int* nums, int nums_len) {\n"
                        "    return nums_len > 0 ? nums[nums_len - 1] : 0;\n"
                        "}"
                    ),
                    "expected_counterexample": {"nums": [2, 1]},
                    "grading_mode": "deterministic",
                },
                [],
            ),
            (
                RefuteProblem,
                "e2e-python-refute-1",
                {
                    "title": "E2E Python: Refute halve",
                    "question_text": "Find an input that disproves the claim below.",
                    "claim_text": "halve always returns a smaller number",
                    "claim_predicate": "result < n",
                    "function_signature": "def halve(n: int) -> int",
                    "reference_solution": "def halve(n):\n    return n // 2",
                    "expected_counterexample": {"n": 0},
                    "grading_mode": "deterministic",
                },
                [],
            ),
        ]

        problem_set, created = ProblemSet.objects.get_or_create(
            slug="e2e-languages",
            defaults={
                "title": "E2E Java and C",
                "description": "Java and C problems for E2E tests",
                "is_public": True,
                "created_by": owner,
            },
        )
        self._report("ProblemSet", "e2e-languages", created)

        for index, (model, slug, defaults, cases) in enumerate(specs):
            problem, created = model.objects.get_or_create(
                slug=slug,
                defaults={
                    **defaults,
                    "difficulty": "beginner",
                    "is_active": True,
                    "created_by": owner,
                },
            )
            self._report(model.__name__, slug, created)

            for order, (inputs, expected, is_sample) in enumerate(cases):
                _, created = TestCase.objects.get_or_create(
                    problem=problem,
                    inputs=inputs,
                    expected_output=expected,
                    defaults={
                        "is_sample": is_sample,
                        "is_hidden": not is_sample,
                        "order": order,
                        "description": f"{problem.function_name}{inputs}",
                    },
                )
                self._report(f"TestCase ({slug})", f"inputs={inputs}", created)

            _, created = ProblemSetMembership.objects.get_or_create(
                problem_set=problem_set,
                problem=problem,
                defaults={"order": index},
            )
            self._report("ProblemSetMembership (languages)", slug, created)

        _, created = CourseProblemSet.objects.update_or_create(
            course=course,
            problem_set=problem_set,
            defaults={
                "order": 5,
                "due_date": now + timedelta(days=30),
                "deadline_type": "soft",
                "is_required": True,
            },
        )
        self._report("CourseProblemSet", "e2e-languages -> CS101-2024", created)

    def _report(self, model_name: str, identifier: str, created: bool):
        """Print whether an object was created or already existed."""
        if created:
            self.stdout.write(f"  Created {model_name}: {identifier}")
        else:
            self.stdout.write(f"  Skipped {model_name}: {identifier} (already exists)")
