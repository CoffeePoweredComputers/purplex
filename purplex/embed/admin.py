from django.contrib import admin
from django.template.response import TemplateResponse
from django.urls import reverse

from .models import (
    Embed,
    PrairieLearnAccount,
    PrairieLearnIntegration,
    PrairieLearnKey,
    PrairieLearnLaunch,
)


@admin.register(Embed)
class EmbedAdmin(admin.ModelAdmin):
    """Create embeds and switch them off (inactive revokes every token)."""

    list_display = ("public_id", "label", "mode", "problem", "active", "created_at")
    list_filter = ("mode", "active")
    search_fields = ("public_id", "label", "problem__slug")
    readonly_fields = ("public_id", "created_by", "created_at", "updated_at")
    raw_id_fields = ("problem", "problem_set")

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
