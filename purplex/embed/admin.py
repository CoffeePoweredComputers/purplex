from urllib.parse import urlsplit

from django.contrib import admin
from django.template.response import TemplateResponse
from django.urls import reverse

from .models import (
    Embed,
    EmbedMode,
    LtiAccount,
    LtiDeployment,
    LtiGrade,
    LtiLaunch,
    LtiRegistration,
    LtiResourceLink,
    PrairieLearnAccount,
    PrairieLearnIntegration,
    PrairieLearnKey,
    PrairieLearnLaunch,
)
from .services import lti_grade_service, lti_service


@admin.register(Embed)
class EmbedAdmin(admin.ModelAdmin):
    """Create embeds and switch them off (inactive revokes every token)."""

    list_display = ("public_id", "label", "mode", "problem", "active", "created_at")
    list_filter = ("mode", "active")
    search_fields = ("public_id", "label", "problem__slug")
    readonly_fields = (
        "public_id",
        "lti_address",
        "created_by",
        "created_at",
        "updated_at",
    )
    raw_id_fields = ("problem", "problem_set")

    def get_readonly_fields(self, request, obj=None):
        # The add form has an id of its own, which is not the one saved.
        fields = super().get_readonly_fields(request, obj)
        if obj is None:
            return [f for f in fields if f not in ("public_id", "lti_address")]
        return fields

    @admin.display(description="Address for the course site")
    def lti_address(self, obj):
        """What the instructor pastes into the assignment (LTI embeds)."""
        if obj.mode != EmbedMode.LTI or not lti_service.enabled():
            return "-"
        return lti_service.embed_address(obj)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(PrairieLearnIntegration)
class PrairieLearnIntegrationAdmin(admin.ModelAdmin):
    """A PrairieLearn course or server whose pages may frame PL embeds.

    Inactive refuses every launch and every visitor token of its embeds.
    Keys are added on the PrairieLearn keys page (the secret is shown once).
    """

    list_display = ("name", "active", "created_at")
    list_filter = ("active",)
    search_fields = ("name",)
    readonly_fields = ("created_by", "created_at")

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(PrairieLearnKey)
class PrairieLearnKeyAdmin(admin.ModelAdmin):
    """Shared secrets of PrairieLearn integrations.

    The secret is generated on Add and shown once, on the page that follows
    (served with ``Cache-Control: no-store``, never put in a message or
    cookie); the change page never shows it. Rotate by adding a key and then
    unticking Active on the old one (its visitors' sessions end with it).
    """

    list_display = ("key_id", "integration", "label", "active", "created_at")
    list_filter = ("active", "integration")
    search_fields = ("key_id", "label", "integration__name")

    def get_fields(self, request, obj=None):
        if obj is None:
            return ("integration", "label")
        return ("integration", "key_id", "label", "active", "created_at")

    def get_readonly_fields(self, request, obj=None):
        if obj is None:
            return ()
        return ("integration", "key_id", "created_at")

    def response_add(self, request, obj, post_url_continue=None):
        response = TemplateResponse(
            request,
            "admin/embed/prairielearnkey/created.html",
            {
                **self.admin_site.each_context(request),
                "key": obj,
                "opts": self.model._meta,
                "changelist_url": reverse("admin:embed_prairielearnkey_changelist"),
            },
        )
        response["Cache-Control"] = "no-store"
        return response


@admin.register(PrairieLearnAccount)
class PrairieLearnAccountAdmin(admin.ModelAdmin):
    """Purplex accounts of PrairieLearn students (created on first launch)."""

    list_display = ("uid", "integration", "user", "created_at")
    list_filter = ("integration",)
    search_fields = ("uid", "user__username")
    readonly_fields = ("integration", "uid", "user", "created_at")

    def has_add_permission(self, request):
        return False


@admin.register(PrairieLearnLaunch)
class PrairieLearnLaunchAdmin(admin.ModelAdmin):
    """Verified launches (read-only record)."""

    list_display = ("created_at", "account", "embed", "key", "variant", "question")
    list_filter = ("embed",)
    search_fields = ("account__uid", "variant", "question")
    readonly_fields = [
        "account",
        "embed",
        "key",
        "nonce",
        "variant",
        "question",
        "course_instance",
        "assessment",
        "issued_at",
        "created_at",
    ]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class ReadOnlyAdmin(admin.ModelAdmin):
    """Records Purplex writes itself: staff look at them, nothing more."""

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False


class LtiDeploymentInline(admin.TabularInline):
    """Installations of the tool in the platform; a launch from one that is
    not listed, or not active, is refused."""

    model = LtiDeployment
    extra = 1
    fields = ("deployment_id", "label", "active")


@admin.register(LtiRegistration)
class LtiRegistrationAdmin(admin.ModelAdmin):
    """An LTI platform (say a university's Canvas) that opens LTI embeds.

    Inactive refuses every launch and every visitor token of its embeds.
    """

    list_display = ("name", "issuer", "client_id", "active", "created_at")
    list_filter = ("active",)
    search_fields = ("name", "issuer", "client_id")
    readonly_fields = ("created_by", "created_at")
    inlines = (LtiDeploymentInline,)

    def save_model(self, request, obj, form, change):
        if not change:
            obj.created_by = request.user
        super().save_model(request, obj, form, change)


@admin.register(LtiAccount)
class LtiAccountAdmin(ReadOnlyAdmin):
    """Purplex accounts of a platform's users (created on first launch)."""

    list_display = ("sub", "name", "email", "registration", "user", "created_at")
    list_filter = ("registration",)
    search_fields = ("sub", "name", "email", "user__username")


@admin.register(LtiResourceLink)
class LtiResourceLinkAdmin(ReadOnlyAdmin):
    """Assignments and other places that opened an embed."""

    list_display = ("resource_link_id", "deployment", "embed", "updated_at")
    list_filter = ("deployment__registration",)
    search_fields = ("resource_link_id", "embed__public_id")


@admin.register(LtiLaunch)
class LtiLaunchAdmin(ReadOnlyAdmin):
    """Verified launches."""

    list_display = ("created_at", "account", "embed", "learner", "code_used_at")
    list_filter = ("resource_link__deployment__registration",)
    search_fields = ("account__sub", "embed__public_id")
    list_select_related = ("account__registration", "embed")
    # Everything but the hashes of the login state and the launch code.
    fields = (
        "account",
        "resource_link",
        "embed",
        "roles",
        "lineitem_url",
        "scopes",
        "platform_family",
        "issued_at",
        "created_at",
        "code_used_at",
    )

    @admin.display(boolean=True)
    def learner(self, obj):
        return obj.is_learner


@admin.register(LtiGrade)
class LtiGradeAdmin(ReadOnlyAdmin):
    """Grades sent to course sites, and those that did not get there.

    Purplex tries again by itself while a grade is "refused for now". Resend is
    for a grade it gave up on, or one that was lost in the course site.
    """

    list_display = (
        "account",
        "column",
        "status",
        "posted_score",
        "posted_at",
        "next_attempt_at",
        "last_error",
    )
    list_filter = ("status", "account__registration")
    search_fields = ("account__sub", "account__user__username", "lineitem_url")
    list_select_related = ("account__registration",)
    actions = ("resend",)
    fields = (
        "account",
        "lineitem_url",
        "status",
        "posted_score",
        "posted_at",
        "attempts",
        "last_error",
        "next_attempt_at",
        "claimed_until",
        "score_timestamp",
        "created_at",
        "updated_at",
    )

    @admin.display(description="Gradebook column", ordering="lineitem_url")
    def column(self, obj):
        # The host is the registration's; the path says which column.
        return urlsplit(obj.lineitem_url).path

    def has_resend_permission(self, request):
        return request.user.has_perm("embed.change_ltigrade")

    @admin.action(description="Resend to the course site", permissions=["resend"])
    def resend(self, request, queryset):
        grade_ids = list(queryset.values_list("pk", flat=True))
        lti_grade_service.resend(grade_ids)
        self.message_user(request, f"Sending {len(grade_ids)} grade(s).")
