"""
Repository for User model data access.
"""

import uuid
from typing import Any

from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q, QuerySet

from purplex.problems_app.repositories.base_repository import BaseRepository


class UserRepository(BaseRepository):
    """
    Repository for all User-related database queries.

    This repository handles all data access for Django User model
    ensuring consistent data access patterns and separation of
    concerns from business logic.
    """

    model_class = User

    @classmethod
    def get_by_id(cls, user_id: int) -> User | None:
        """
        Get a user by their primary key ID.

        Args:
            user_id: The primary key of the user

        Returns:
            User instance or None if not found
        """
        try:
            return User.objects.get(pk=user_id)
        except User.DoesNotExist:
            return None

    @classmethod
    def get_with_profile(cls, user_id: int) -> User | None:
        """
        Get a user with their profile pre-fetched.

        Args:
            user_id: The primary key of the user

        Returns:
            User instance with profile or None if not found
        """
        try:
            return User.objects.select_related("profile").get(id=user_id)
        except User.DoesNotExist:
            return None

    @classmethod
    def get_by_username(cls, username: str) -> User | None:
        """
        Get a user by their username.

        Args:
            username: The username to search for

        Returns:
            User instance or None if not found
        """
        try:
            return User.objects.get(username=username)
        except User.DoesNotExist:
            return None

    @classmethod
    def get_by_email(cls, email: str) -> User | None:
        """Get a user by their email address."""
        try:
            return User.objects.select_related("profile").get(email__iexact=email)
        except User.DoesNotExist:
            return None
        except User.MultipleObjectsReturned:
            # DB unique constraint should prevent this, but handle defensively.
            # Return the most recently active account.
            return (
                User.objects.select_related("profile")
                .filter(email__iexact=email)
                .order_by("-last_login", "-date_joined")
                .first()
            )

    @classmethod
    def get_service_account(cls) -> User | None:
        """
        Get the service account user.

        Returns:
            Service account User instance or None if not found
        """
        try:
            return User.objects.get(username="service_account")
        except User.DoesNotExist:
            return None

    @classmethod
    def username_exists(cls, username: str) -> bool:
        """
        Check if a username already exists.

        Args:
            username: The username to check

        Returns:
            True if username exists, False otherwise
        """
        return User.objects.filter(username=username).exists()

    @classmethod
    def create(cls, **kwargs) -> User:
        """
        Create a new user.

        Args:
            **kwargs: User fields (username, email, etc.)

        Returns:
            Created User instance
        """
        return User.objects.create(**kwargs)

    @classmethod
    def create_user(
        cls, username: str, email: str = None, password: str = None, **kwargs
    ) -> User:
        """
        Create a new user with proper password hashing.

        Args:
            username: Username for the new user
            email: Email address (optional)
            password: Raw password (will be hashed)
            **kwargs: Additional user fields

        Returns:
            Created User instance
        """
        return User.objects.create_user(
            username=username, email=email, password=password, **kwargs
        )

    @classmethod
    @transaction.atomic
    def create_demo_user(cls, language: str = "en") -> User:
        """Create a throwaway account for one anonymous demo-embed visitor.

        No usable password, no Firebase account (``firebase_uid`` is
        ``demo:<uuid>``), and a unique non-routable email (``.invalid``,
        RFC 2606): auth_user.email is unique (migration 0006), so an empty
        email would collide from the second visitor on.

        Args:
            language: The visitor's language (``profile.language_preference``),
                already validated by the caller.

        Returns:
            The new User, with ``profile.account_kind == "demo"``.
        """
        from purplex.users_app.models import AccountKind

        return cls._create_embed_user(AccountKind.DEMO, language)

    @classmethod
    @transaction.atomic
    def create_prairielearn_user(cls, language: str = "en") -> User:
        """Create the account of one identified PrairieLearn student.

        Like a demo account (no password, no Firebase account, a unique
        ``.invalid`` placeholder email, ``firebase_uid`` ``pl:<uuid>``) but
        ``account_kind="pl"``: kept, never purged, exported for research only
        with the student's RESEARCH_USE consent. The PrairieLearn uid is kept
        on ``PrairieLearnAccount``, not here. ``language`` seeds
        ``profile.language_preference``, already validated by the caller.
        """
        from purplex.users_app.models import AccountKind

        return cls._create_embed_user(AccountKind.PL, language)

    @classmethod
    @transaction.atomic
    def create_lti_user(cls) -> User:
        """Create the account of one identified user of an LTI platform.

        Like a PrairieLearn student's, with ``account_kind="lti"``. The
        platform's id, name and email of the person are kept on
        ``LtiAccount``, never here: this email stays a placeholder, so the
        account can never be taken for a Firebase one.
        """
        from purplex.users_app.models import AccountKind

        return cls._create_embed_user(AccountKind.LTI, "en")

    @classmethod
    def set_language_preference(cls, user_id: int, language: str) -> None:
        """Set ``profile.language_preference``, validated by the caller."""
        from purplex.users_app.models import UserProfile

        UserProfile.objects.filter(user_id=user_id).update(language_preference=language)

    @staticmethod
    def _create_embed_user(kind: str, language: str) -> User:
        from purplex.users_app.models import UserProfile

        uid = str(uuid.uuid4())
        user = User(
            username=f"{kind}_{uid.replace('-', '')}", email=f"{uid}@{kind}.invalid"
        )
        user.set_unusable_password()
        user.save()
        UserProfile.objects.create(
            user=user,
            firebase_uid=f"{kind}:{uid}",
            account_kind=kind,
            language_preference=language,
        )
        return user

    @classmethod
    def get_by_role(cls, role: str) -> QuerySet:
        """
        Get all users with a specific role.

        Args:
            role: The role to filter by (from UserProfile)

        Returns:
            QuerySet of users with the specified role
        """
        return User.objects.filter(profile__role=role).select_related("profile")

    @classmethod
    def search(cls, query: dict[str, Any]) -> QuerySet:
        """
        Search users based on multiple criteria.

        Args:
            query: Dictionary of search criteria

        Returns:
            QuerySet of matching users
        """
        queryset = User.objects.all()

        if "username" in query:
            queryset = queryset.filter(username__icontains=query["username"])

        if "email" in query:
            queryset = queryset.filter(email__icontains=query["email"])

        if "first_name" in query:
            queryset = queryset.filter(first_name__icontains=query["first_name"])

        if "last_name" in query:
            queryset = queryset.filter(last_name__icontains=query["last_name"])

        if "is_active" in query:
            queryset = queryset.filter(is_active=query["is_active"])

        if "is_staff" in query:
            queryset = queryset.filter(is_staff=query["is_staff"])

        if "role" in query:
            queryset = queryset.filter(profile__role=query["role"])

        return queryset.select_related("profile")

    @classmethod
    def get_all_users(cls) -> QuerySet:
        """
        Get all users with their profiles.

        Returns:
            QuerySet of all users with profiles pre-fetched
        """
        return User.objects.all().select_related("profile")

    @classmethod
    def get_active_users(cls) -> QuerySet:
        """
        Get all active users.

        Returns:
            QuerySet of active users
        """
        return User.objects.filter(is_active=True).select_related("profile")

    @classmethod
    def update(cls, user_id: int, **kwargs) -> User | None:
        """
        Update a user's fields.

        Args:
            user_id: The user's primary key
            **kwargs: Fields to update

        Returns:
            Updated User instance or None if not found
        """
        updated = User.objects.filter(pk=user_id).update(**kwargs)
        if updated:
            return cls.get_by_id(user_id)
        return None

    @classmethod
    def search_users(cls, query: str, limit: int = 20) -> list[dict[str, Any]]:
        """
        Search users by username, email, first name, or last name.

        Args:
            query: Search query string
            limit: Maximum number of results to return

        Returns:
            List of user dictionaries with profile data
        """
        users = User.objects.filter(
            Q(username__icontains=query)
            | Q(email__icontains=query)
            | Q(first_name__icontains=query)
            | Q(last_name__icontains=query)
        ).select_related("profile")[:limit]

        return [
            {
                "id": user.id,
                "username": user.username,
                "email": user.email,
                "first_name": user.first_name,
                "last_name": user.last_name,
                "is_active": user.is_active,
                "date_joined": user.date_joined,
                "role": user.profile.role if hasattr(user, "profile") else "user",
            }
            for user in users
        ]
