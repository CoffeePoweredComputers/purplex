"""Data access for LTI registrations, deployments, accounts, resource links,
launches, the submissions made in them and the grades sent for them."""

from datetime import datetime, timedelta

from django.db import IntegrityError, transaction
from django.db.models import Q
from django.utils import timezone

from purplex.embed.models import (
    Embed,
    LtiAccount,
    LtiDeployment,
    LtiGrade,
    LtiGradeStatus,
    LtiLaunch,
    LtiRegistration,
    LtiResourceLink,
    LtiSubmission,
    lineitem_digest,
)
from purplex.submissions.repositories import SubmissionRepository
from purplex.users_app.repositories.user_repository import UserRepository

from .prairielearn_repository import NonceAlreadyUsed


class LtiRepository:
    """All ORM access to the LTI models."""

    @staticmethod
    def find_registration(issuer: str, client_id: str) -> LtiRegistration | None:
        """The active registration of this platform and client ID, or None."""
        return LtiRegistration.objects.filter(
            issuer=issuer, client_id=client_id, active=True
        ).first()

    @staticmethod
    def get_active_registration(registration_id: int) -> LtiRegistration | None:
        return LtiRegistration.objects.filter(pk=registration_id, active=True).first()

    @staticmethod
    def get_active_registrations() -> list[LtiRegistration]:
        return list(LtiRegistration.objects.filter(active=True))

    @staticmethod
    def get_registration(reference: str) -> LtiRegistration | None:
        """The registration with this client ID or primary key, active or not."""
        registrations = LtiRegistration.objects.order_by("-active", "id")
        found = registrations.filter(client_id=reference).first()
        if found is None and reference.isdecimal():
            found = registrations.filter(pk=reference).first()
        return found

    @staticmethod
    def get_active_deployment(
        registration: LtiRegistration, deployment_id: str
    ) -> LtiDeployment | None:
        return LtiDeployment.objects.filter(
            registration=registration, deployment_id=deployment_id, active=True
        ).first()

    @staticmethod
    def get_or_create_account(
        registration: LtiRegistration, sub: str
    ) -> tuple[LtiAccount, bool]:
        """The person's account in ``registration``, created on first launch.

        Two first launches at once create one account: the loser of the
        unique (registration, sub) constraint reads the winner's.
        """
        accounts = LtiAccount.objects.select_related("user")
        account = accounts.filter(registration=registration, sub=sub).first()
        if account is not None:
            return account, False
        try:
            with transaction.atomic():
                user = UserRepository.create_lti_user()
                account = LtiAccount.objects.create(
                    registration=registration, sub=sub, user=user
                )
            return account, True
        except IntegrityError:
            return accounts.get(registration=registration, sub=sub), False

    @staticmethod
    def update_account_details(account: LtiAccount, name: str, email: str) -> None:
        """Keep the name and email the platform sent; "" leaves one as it is."""
        changed = [
            field
            for field, value in (("name", name), ("email", email))
            if value and getattr(account, field) != value
        ]
        if not changed:
            return
        account.name = name or account.name
        account.email = email or account.email
        account.save(update_fields=changed)

    @staticmethod
    def upsert_resource_link(
        deployment: LtiDeployment, resource_link_id: str, *, embed: Embed
    ) -> LtiResourceLink:
        """The link, which now opens ``embed``."""
        link, _ = LtiResourceLink.objects.update_or_create(
            deployment=deployment,
            resource_link_id=resource_link_id,
            defaults={"embed": embed},
        )
        return link

    @staticmethod
    def record_launch(
        *,
        account: LtiAccount,
        resource_link: LtiResourceLink,
        embed: Embed,
        nonce: str,
        roles: list[str],
        lineitem_url: str,
        scopes: list[str],
        platform_family: str,
        code_hash: str,
        state_hash: str,
        issued_at: datetime,
    ) -> LtiLaunch:
        """Record a verified launch; its nonce can be recorded only once.

        Raises:
            NonceAlreadyUsed: The nonce was recorded before.
        """
        try:
            with transaction.atomic():
                return LtiLaunch.objects.create(
                    account=account,
                    resource_link=resource_link,
                    embed=embed,
                    nonce=nonce,
                    roles=roles,
                    lineitem_url=lineitem_url,
                    scopes=scopes,
                    platform_family=platform_family,
                    code_hash=code_hash,
                    state_hash=state_hash,
                    issued_at=issued_at,
                )
        except IntegrityError as error:
            raise NonceAlreadyUsed(nonce) from error

    @staticmethod
    def use_code(code_hash: str, issued_after: datetime) -> LtiLaunch | None:
        """The launch of this one-time code, which is thereby used up.

        None when the code is unknown, was used before, or belongs to a launch
        from before ``issued_after``. Of two requests at once, one gets it.
        """
        used = LtiLaunch.objects.filter(
            code_hash=code_hash,
            code_used_at__isnull=True,
            created_at__gte=issued_after,
        ).update(code_used_at=timezone.now())
        if not used:
            return None
        return LtiLaunch.objects.select_related("account__user").get(
            code_hash=code_hash
        )

    @staticmethod
    def is_first_session(launch: LtiLaunch) -> bool:
        """Whether the person never opened a session from an earlier launch."""
        return (
            not LtiLaunch.objects.filter(
                account_id=launch.account_id, code_used_at__isnull=False
            )
            .exclude(pk=launch.pk)
            .exists()
        )

    @staticmethod
    def get_launch(launch_id: int, user_id: int) -> LtiLaunch | None:
        """Launch ``launch_id`` of user ``user_id``, with its account, embed
        and link (deployment and registration included) loaded, or None."""
        return (
            LtiLaunch.objects.select_related(
                "account", "embed", "resource_link__deployment__registration"
            )
            .filter(pk=launch_id, account__user_id=user_id)
            .first()
        )

    @staticmethod
    def record_submission(launch_id: int, submission) -> LtiSubmission:
        """Record that ``submission`` was made in launch ``launch_id``."""
        return LtiSubmission.objects.create(launch_id=launch_id, submission=submission)

    @staticmethod
    def get_latest_completed_submission(launch: LtiLaunch):
        """The person's newest graded submission to the link of ``launch``.

        Made in this launch or an earlier one of the same person, link and
        embed (every page load is a new launch), whichever deployment it came
        through: installing the tool anew changes the deployment but not the
        platform's id of the link. None when there is none.
        """
        link = launch.resource_link
        made_here = LtiSubmission.objects.filter(
            launch__account_id=launch.account_id,
            launch__resource_link__resource_link_id=link.resource_link_id,
            launch__embed_id=launch.embed_id,
        )
        return SubmissionRepository.get_latest_completed(
            launch.account.user_id,
            launch.embed.problem_id,
            among=made_here.values("submission_id"),
        )

    # ─── Grades ────────────────────────────────────────────────────────────

    @staticmethod
    def get_launch_of_submission(submission_pk: int) -> LtiLaunch | None:
        """The launch a submission was made in, with its account loaded; None
        outside LTI embeds."""
        made_in = (
            LtiSubmission.objects.select_related("launch__account")
            .filter(submission_id=submission_pk)
            .first()
        )
        return made_in.launch if made_in is not None else None

    @staticmethod
    def get_graded_work(account_id: int, lineitem_url: str) -> list[LtiSubmission]:
        """The person's graded submissions that count for this column, oldest
        first: made as a learner, in launches that named the column and
        allowed scores."""
        column = lineitem_digest(lineitem_url)
        addresses = (
            LtiLaunch.objects.filter(account_id=account_id)
            .order_by()
            .values_list("lineitem_url", flat=True)
            .distinct()
        )
        made_for_it = (
            LtiSubmission.objects.select_related("launch", "submission__problem_set")
            .filter(
                launch__account_id=account_id,
                launch__lineitem_url__in=[
                    url for url in addresses if url and lineitem_digest(url) == column
                ],
                submission__execution_status="completed",
            )
            .order_by("submission__submitted_at", "submission_id")
        )
        return [work for work in made_for_it if work.launch.is_graded]

    @staticmethod
    def get_grade(account_id: int, lineitem_url: str) -> LtiGrade | None:
        return LtiGrade.objects.filter(
            account_id=account_id, lineitem_hash=lineitem_digest(lineitem_url)
        ).first()

    @staticmethod
    def mark_grade_due(account_id: int, lineitem_url: str) -> LtiGrade:
        """The person's grade in this column, to be looked at now."""
        grade, _ = LtiGrade.objects.update_or_create(
            account_id=account_id,
            lineitem_hash=lineitem_digest(lineitem_url),
            defaults={
                "lineitem_url": lineitem_url,
                "status": LtiGradeStatus.PENDING,
                "next_attempt_at": timezone.now(),
                "attempts": 0,
                "last_error": "",
            },
        )
        return grade

    @staticmethod
    def mark_grades_for_resending(grade_ids: list[int]) -> list[int]:
        """Have these grades sent even if the platform confirmed them before;
        returns the registrations they belong to."""
        grades = LtiGrade.objects.filter(pk__in=grade_ids)
        grades.update(
            status=LtiGradeStatus.PENDING,
            next_attempt_at=timezone.now(),
            attempts=0,
            last_error="",
            posted_at=None,
        )
        return _registrations_of(grades)

    @staticmethod
    def get_registrations_with_due_grades() -> list[int]:
        """The registrations that ``get_due_grade_ids`` has something for."""
        return _registrations_of(_due_grades())

    @staticmethod
    def get_due_grade_ids(registration_id: int, limit: int) -> list[int]:
        """Grades of a registration waiting to be sent that nobody is sending,
        longest first."""
        return list(
            _due_grades()
            .filter(account__registration_id=registration_id)
            .order_by("next_attempt_at")
            .values_list("pk", flat=True)[:limit]
        )

    @staticmethod
    def claim_grade(grade_id: int, lease: timedelta) -> LtiGrade | None:
        """Take on sending a grade, with its account and registration loaded.

        None when it is not due, when somebody else is sending it, or when its
        registration is switched off. A claim ends with ``lease`` at the
        latest, so a sender that dies does not hold the grade for ever.
        Every claim gets a later ``score_timestamp`` than the one before, and
        counts as an attempt whatever becomes of it.
        """
        with transaction.atomic():
            grade = (
                _due_grades()
                .select_for_update(of=("self",))
                .select_related("account__registration")
                .filter(pk=grade_id)
                .first()
            )
            if grade is None:
                return None
            now = timezone.now()
            # Platforms keep milliseconds.
            stamp = now.replace(microsecond=now.microsecond // 1000 * 1000)
            if grade.score_timestamp is not None:
                stamp = max(stamp, grade.score_timestamp + timedelta(milliseconds=1))
            grade.score_timestamp = stamp
            grade.claimed_until = now + lease
            grade.attempts += 1
            grade.save(
                update_fields=[
                    "score_timestamp",
                    "claimed_until",
                    "attempts",
                    "updated_at",
                ]
            )
            return grade

    @staticmethod
    def lock_grade(grade_id: int) -> LtiGrade | None:
        """The grade, locked until the caller's transaction ends."""
        return LtiGrade.objects.select_for_update().filter(pk=grade_id).first()

    @staticmethod
    def release_grade(grade: LtiGrade) -> None:
        """Save what came of sending a grade and give up the claim to it."""
        grade.claimed_until = None
        grade.save()


def _due_grades():
    now = timezone.now()
    return LtiGrade.objects.filter(
        Q(claimed_until__isnull=True) | Q(claimed_until__lte=now),
        next_attempt_at__lte=now,
        account__registration__active=True,
    )


def _registrations_of(grades) -> list[int]:
    return list(
        grades.order_by().values_list("account__registration_id", flat=True).distinct()
    )
