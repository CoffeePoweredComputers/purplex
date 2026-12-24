"""Data access for PrairieLearn integrations, keys, accounts, launches and
the submissions made in them."""

import uuid
from datetime import datetime

from django.db import IntegrityError, transaction

from purplex.embed.models import (
    Embed,
    PrairieLearnAccount,
    PrairieLearnIntegration,
    PrairieLearnKey,
    PrairieLearnLaunch,
    PrairieLearnSubmission,
)
from purplex.users_app.repositories.user_repository import UserRepository


class NonceAlreadyUsed(Exception):
    """A launch with this nonce was recorded before (replay)."""


class PrairieLearnRepository:
    """All ORM access to the PrairieLearn models."""

    @staticmethod
    def get_active_key(key_id: str) -> PrairieLearnKey | None:
        """The active key ``key_id`` of an active integration, or None."""
        return (
            PrairieLearnKey.objects.select_related("integration")
            .filter(key_id=key_id, active=True, integration__active=True)
            .first()
        )

    @staticmethod
    def get_or_create_account(
        integration: PrairieLearnIntegration, uid: str, language: str = "en"
    ) -> tuple[PrairieLearnAccount, bool]:
        """The student's account in ``integration``, created on first launch.

        ``language`` is the new account's ``language_preference``; an
        existing account is returned unchanged.

        Two first launches at once create one account: the loser of the
        unique (integration, uid) constraint reads the winner's.
        """
        account = (
            PrairieLearnAccount.objects.select_related("user")
            .filter(integration=integration, uid=uid)
            .first()
        )
        if account is not None:
            return account, False
        try:
            with transaction.atomic():
                user = UserRepository.create_prairielearn_user(language)
                account = PrairieLearnAccount.objects.create(
                    integration=integration, uid=uid, user=user
                )
            return account, True
        except IntegrityError:
            return (
                PrairieLearnAccount.objects.select_related("user").get(
                    integration=integration, uid=uid
                ),
                False,
            )

    @staticmethod
    def record_launch(
        *,
        account: PrairieLearnAccount,
        embed: Embed,
        key: PrairieLearnKey,
        nonce: str,
        variant: str,
        question: str,
        course_instance: str,
        assessment: str,
        issued_at: datetime,
    ) -> PrairieLearnLaunch:
        """Record a verified launch; its nonce can be recorded only once.

        Raises:
            NonceAlreadyUsed: The nonce was recorded before.
        """
        try:
            with transaction.atomic():
                return PrairieLearnLaunch.objects.create(
                    account=account,
                    embed=embed,
                    key=key,
                    nonce=nonce,
                    variant=variant,
                    question=question,
                    course_instance=course_instance,
                    assessment=assessment,
                    issued_at=issued_at,
                )
        except IntegrityError as error:
            raise NonceAlreadyUsed(nonce) from error

    @staticmethod
    def get_launch(launch_id: int, user_id: int) -> PrairieLearnLaunch | None:
        """Launch ``launch_id`` of user ``user_id``, with its key, embed and
        account loaded, or None."""
        return (
            PrairieLearnLaunch.objects.select_related(
                "key", "key__integration", "embed", "account"
            )
            .filter(pk=launch_id, account__user_id=user_id)
            .first()
        )

    @staticmethod
    def record_submission(launch_id: int, submission) -> PrairieLearnSubmission:
        """Record that ``submission`` was made in launch ``launch_id``."""
        return PrairieLearnSubmission.objects.create(
            launch_id=launch_id, submission=submission
        )

    @staticmethod
    def get_completed_submission_of_launch(
        launch_id: int, submission_id: str, user_id: int, problem_id: int
    ):
        """Graded submission ``submission_id`` made in launch ``launch_id``.

        None when it was made in another launch (or outside any), belongs to
        someone else or another problem, its grading has not completed, or
        the id is not a UUID.
        """
        try:
            uuid.UUID(str(submission_id))
        except ValueError:
            return None
        link = (
            PrairieLearnSubmission.objects.select_related("submission")
            .filter(
                launch_id=launch_id,
                submission__submission_id=submission_id,
                submission__user_id=user_id,
                submission__problem_id=problem_id,
                submission__execution_status="completed",
            )
            .first()
        )
        return link.submission if link is not None else None

    @staticmethod
    def get_latest_completed_submission(launch: PrairieLearnLaunch):
        """The student's newest graded submission to the question of ``launch``.

        Made in this launch or an earlier one of the same student, embed,
        variant, question, course instance and assessment (every page load is
        a new launch). None when there is none.
        """
        link = (
            PrairieLearnSubmission.objects.select_related("submission")
            .filter(
                launch__account_id=launch.account_id,
                launch__embed_id=launch.embed_id,
                launch__variant=launch.variant,
                launch__question=launch.question,
                launch__course_instance=launch.course_instance,
                launch__assessment=launch.assessment,
                submission__user_id=launch.account.user_id,
                submission__problem_id=launch.embed.problem_id,
                submission__execution_status="completed",
            )
            .order_by("-submission__submitted_at", "-submission__id")
            .first()
        )
        return link.submission if link is not None else None

    @staticmethod
    def get_account_of_user(user_id: int) -> PrairieLearnAccount | None:
        return (
            PrairieLearnAccount.objects.select_related("integration")
            .filter(user_id=user_id)
            .first()
        )
