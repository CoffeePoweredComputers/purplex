"""
Repository for TestCase model data access.
"""

from collections.abc import Iterable
from typing import Any

from purplex.problems_app.models import Problem, TestCase

from .base_repository import BaseRepository


def _is_what_a_browser_sends(sent: Any, stored: Any) -> bool:
    """Whether ``sent`` is ``stored`` after JavaScript read and wrote its JSON.

    JavaScript has only doubles: 2.0 comes back as 2, an integer above 2**53
    rounded, and one too large for a double as null.
    """
    if isinstance(stored, bool) or isinstance(sent, bool):
        return stored is sent
    if isinstance(stored, int | float):
        try:
            as_double = float(stored)
        except OverflowError:
            return sent is None
        return isinstance(sent, int | float) and sent == as_double
    if isinstance(stored, list):
        return (
            isinstance(sent, list)
            and len(sent) == len(stored)
            and all(map(_is_what_a_browser_sends, sent, stored))
        )
    if isinstance(stored, dict):
        return (
            isinstance(sent, dict)
            and sent.keys() == stored.keys()
            and all(_is_what_a_browser_sends(sent[key], stored[key]) for key in stored)
        )
    return type(sent) is type(stored) and sent == stored


class TestCaseRepository(BaseRepository):
    """
    Repository for all TestCase-related database queries.

    This repository handles all data access for test cases,
    including retrieval, creation, and management of problem test cases.
    """

    model_class = TestCase

    @classmethod
    def get_problem_test_cases(
        cls, problem: Problem, include_hidden: bool = True
    ) -> list[TestCase]:
        """
        Get all test cases for a specific problem.

        Args:
            problem: The problem to get test cases for
            include_hidden: Whether to include hidden test cases

        Returns:
            List of test cases ordered by 'order' and 'id'
        """
        queryset = TestCase.objects.filter(problem=problem)

        if not include_hidden:
            queryset = queryset.filter(is_hidden=False)

        return list(queryset.order_by("order", "id"))

    @classmethod
    def get_visible_test_cases(cls, problem: Problem) -> list[TestCase]:
        """
        Get only visible (non-hidden) test cases for a problem.

        Args:
            problem: The problem to get test cases for

        Returns:
            List of visible test cases
        """
        return list(
            TestCase.objects.filter(problem=problem, is_hidden=False).order_by(
                "order", "id"
            )
        )

    @classmethod
    def get_sample_test_cases(cls, problem: Problem) -> list[TestCase]:
        """
        Get only sample test cases for a problem.

        Args:
            problem: The problem to get sample test cases for

        Returns:
            List of sample test cases
        """
        return list(
            TestCase.objects.filter(problem=problem, is_sample=True).order_by(
                "order", "id"
            )
        )

    @classmethod
    def get_first_visible_sample_inputs(cls, problem: Problem) -> list[Any] | None:
        """
        Get the inputs of the first sample test case that students may see.

        Reads ``problem.test_cases.all()`` so a prefetched list is reused.

        Args:
            problem: The problem to get the inputs for

        Returns:
            The inputs, or None without such a test case or when its inputs
            are not a list. Never those of a hidden test case, even if it is
            also marked as a sample.
        """
        if problem.pk is None:
            return None  # not saved yet, so it has no test cases
        for test_case in problem.test_cases.all():
            if test_case.is_sample and not test_case.is_hidden:
                inputs = test_case.inputs
                return inputs if isinstance(inputs, list) else None
        return None

    @classmethod
    def get_test_case_by_id(cls, test_case_id: int) -> TestCase | None:
        """Get a specific test case by ID."""
        return TestCase.objects.filter(id=test_case_id).first()

    @classmethod
    def create_test_case(
        cls, problem: Problem, inputs: list, expected_output: Any, **kwargs
    ) -> TestCase:
        """
        Create a new test case for a problem.

        Args:
            problem: The problem this test case belongs to
            inputs: List of input arguments
            expected_output: Expected output value
            **kwargs: Additional fields (description, is_hidden, is_sample, order)

        Returns:
            Created TestCase instance
        """
        return TestCase.objects.create(
            problem=problem, inputs=inputs, expected_output=expected_output, **kwargs
        )

    @classmethod
    def bulk_create_test_cases(cls, test_cases: list[dict[str, Any]]) -> list[TestCase]:
        """
        Bulk create multiple test cases.

        Args:
            test_cases: List of dicts with test case data

        Returns:
            List of created TestCase instances
        """
        test_case_objects = [
            TestCase(
                problem=tc["problem"],
                inputs=tc["inputs"],
                expected_output=tc["expected_output"],
                description=tc.get("description", ""),
                is_hidden=tc.get("is_hidden", False),
                is_sample=tc.get("is_sample", False),
                order=tc.get("order", 0),
            )
            for tc in test_cases
        ]
        return list(TestCase.objects.bulk_create(test_case_objects))

    @staticmethod
    def with_kept_values(
        problem: Problem | None, test_cases: list[dict[str, Any]]
    ) -> list[dict[str, Any]]:
        """Put the stored values where the author did not edit them.

        A stored value that is no longer the one the author loaded (someone else
        saved meanwhile) is not kept: the values sent belong with the solution
        sent.

        Args:
            problem: The problem being updated, or None for a new one.
            test_cases: Its test cases as sent, with valid ids. ``kept_inputs``
                (positions) and ``kept_expected_output`` name the unedited values.

        Returns:
            The test cases without those two keys.
        """
        rows = TestCase.objects.filter(problem=problem) if problem else []
        stored = {tc.id: tc for tc in rows}
        result = []
        for sent in test_cases:
            fields = dict(sent)
            positions = fields.pop("kept_inputs", [])
            keeps_output = fields.pop("kept_expected_output", False)
            test_case = stored.get(fields.get("id"))
            if test_case is not None and "inputs" in fields:
                fields["inputs"] = [
                    test_case.inputs[i]
                    if i in positions
                    and i < len(test_case.inputs)
                    and _is_what_a_browser_sends(value, test_case.inputs[i])
                    else value
                    for i, value in enumerate(fields["inputs"])
                ]
            if (
                test_case is not None
                and keeps_output
                and "expected_output" in fields
                and _is_what_a_browser_sends(
                    fields["expected_output"], test_case.expected_output
                )
            ):
                fields["expected_output"] = test_case.expected_output
            result.append(fields)
        return result

    @classmethod
    def save_problem_test_cases(
        cls, problem: Problem, test_cases: list[dict[str, Any]]
    ) -> None:
        """
        Make the given test cases, in this order, the problem's test cases.

        A stored test case named by ``id`` is updated in place and keeps the
        fields left out; an entry without a known ``id`` is created; stored test
        cases that are not named are deleted. The ``order`` numbers change only
        when the sequence does. Call it in a transaction.

        Args:
            problem: The problem whose test cases to save
            test_cases: Dicts with test case fields and, for a stored one, ``id``
        """
        # The lock waits for grading that refers to these tests (see
        # keep_test_cases_by_ids), so that its results are seen by the delete.
        locked = TestCase.objects.filter(problem=problem).order_by("id")
        stored = {tc.id: tc for tc in locked.select_for_update()}
        sequence = sorted(stored.values(), key=lambda tc: (tc.order, tc.id))
        same_sequence = [tc.id for tc in sequence] == [d.get("id") for d in test_cases]
        kept, new, sent_fields = [], [], {"order"}
        for order, data in enumerate(test_cases):
            fields = {**data, "order": order}
            test_case = stored.pop(fields.pop("id", None), None)
            if test_case is None:
                new.append(TestCase(problem=problem, **fields))
                continue
            if same_sequence:
                fields["order"] = test_case.order
            for field, value in fields.items():
                setattr(test_case, field, value)
            sent_fields.update(fields)
            kept.append(test_case)
        TestCase.objects.filter(id__in=list(stored)).delete()
        TestCase.objects.bulk_update(kept, sent_fields)
        TestCase.objects.bulk_create(new)
        # Loaded with the problem before the save.
        getattr(problem, "_prefetched_objects_cache", {}).pop("test_cases", None)

    @classmethod
    def keep_test_cases_by_ids(cls, ids: Iterable[int]) -> dict[int, TestCase]:
        """
        Get test cases by ID and keep them from being deleted until the caller's
        transaction ends; IDs that do not exist are left out.

        Without the lock, a test deleted between this read and the commit fails
        the foreign key check of the rows stored for it. FOR KEY SHARE is the lock
        PostgreSQL takes for that check: it does not block other grading. Django
        has no option for it, hence the SQL.

        Args:
            ids: The test case IDs

        Returns:
            Test cases by ID
        """
        rows = TestCase.objects.raw(
            "SELECT * FROM problems_app_testcase WHERE id = ANY(%s) "
            "ORDER BY id FOR KEY SHARE",
            [list(set(ids))],
        )
        return {test_case.id: test_case for test_case in rows}

    @classmethod
    def update_test_case(cls, test_case_id: int, **kwargs) -> bool:
        """
        Update a test case by ID.

        Args:
            test_case_id: The test case ID
            **kwargs: Fields to update

        Returns:
            True if updated, False if not found
        """
        updated = TestCase.objects.filter(id=test_case_id).update(**kwargs)
        return updated > 0

    @classmethod
    def delete_test_case(cls, test_case_id: int) -> bool:
        """
        Delete a test case by ID.

        Args:
            test_case_id: The test case ID

        Returns:
            True if deleted, False if not found
        """
        deleted, _ = TestCase.objects.filter(id=test_case_id).delete()
        return deleted > 0

    @classmethod
    def delete_problem_test_cases(cls, problem: Problem) -> int:
        """
        Delete all test cases for a problem.

        Args:
            problem: The problem whose test cases to delete

        Returns:
            Number of test cases deleted
        """
        deleted, _ = TestCase.objects.filter(problem=problem).delete()
        return deleted

    @classmethod
    def count_problem_test_cases(
        cls, problem: Problem, include_hidden: bool = True
    ) -> int:
        """
        Count test cases for a problem.

        Args:
            problem: The problem to count test cases for
            include_hidden: Whether to include hidden test cases

        Returns:
            Number of test cases
        """
        queryset = TestCase.objects.filter(problem=problem)

        if not include_hidden:
            queryset = queryset.filter(is_hidden=False)

        return queryset.count()

    @classmethod
    def count_problem_test_cases_by_id(
        cls, problem_id: int, include_hidden: bool = True
    ) -> int:
        """
        Count test cases for a problem by ID.

        Args:
            problem_id: The problem ID to count test cases for
            include_hidden: Whether to include hidden test cases

        Returns:
            Number of test cases
        """
        queryset = TestCase.objects.filter(problem_id=problem_id)

        if not include_hidden:
            queryset = queryset.filter(is_hidden=False)

        return queryset.count()

    @classmethod
    def update_test_case_order(cls, test_case_id: int, new_order: int) -> bool:
        """
        Update the order of a test case.

        Args:
            test_case_id: The test case ID
            new_order: The new order value

        Returns:
            True if updated, False if not found
        """
        updated = TestCase.objects.filter(id=test_case_id).update(order=new_order)
        return updated > 0
