"""Data access for LTI registrations, deployments, accounts, resource links,
launches and the submissions made in them."""

from datetime import datetime

from django.db import IntegrityError, transaction
from django.utils import timezone

from purplex.embed.models import (
    Embed,
    LtiAccount,
    LtiDeployment,
    LtiLaunch,
    LtiRegistration,
    LtiResourceLink,
    LtiSubmission,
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
        deployment: LtiDeployment,
        resource_link_id: str,
        *,
        embed: Embed,
        lineitem_url: str,
        scopes: list[str],
    ) -> LtiResourceLink:
        """The link, with what this launch says about it.

        A launch that names no line item leaves the one already known: the
        platform may omit it for some launches of the same link.
        """
        values = {"embed": embed}
        if lineitem_url:
            values |= {"lineitem_url": lineitem_url, "scopes": scopes}
        link, _ = LtiResourceLink.objects.update_or_create(
            deployment=deployment, resource_link_id=resource_link_id, defaults=values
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
        code_hash: str,
        state_hash: str,
        cookie_bound: bool,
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
                    code_hash=code_hash,
                    state_hash=state_hash,
                    cookie_bound=cookie_bound,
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
        embed (every page load is a new launch). None when there is none.
        """
        made_here = LtiSubmission.objects.filter(
            launch__account_id=launch.account_id,
            launch__resource_link_id=launch.resource_link_id,
            launch__embed_id=launch.embed_id,
        )
        return SubmissionRepository.get_latest_completed(
            launch.account.user_id,
            launch.embed.problem_id,
            among=made_here.values("submission_id"),
        )
