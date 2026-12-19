from django.contrib import admin

from .models import Embed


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
