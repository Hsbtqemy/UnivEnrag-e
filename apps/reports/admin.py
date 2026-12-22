from django.contrib import admin

from apps.accounts.capabilities import CapabilityAdminMixin

from .models import EventReport, EventReportVersion


class VersionInline(admin.TabularInline):
    model = EventReportVersion
    fields = ["created_at", "action", "actor", "user", "name_hidden", "note"]
    readonly_fields = fields
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False


@admin.register(EventReport)
class EventReportAdmin(CapabilityAdminMixin, admin.ModelAdmin):
    """Lecture seule : écrire, publier et masquer passent par la fiche de l'événement, qui
    garde une version et trace l'action (CLAUDE.md « Couches »)."""

    capability = "moderate"
    list_display = ["event", "is_public", "is_hidden", "updated_at"]
    list_filter = ["is_public", "is_hidden"]
    search_fields = ["event__title", "body"]
    fields = [
        "event",
        "body",
        "link",
        "attachment_name",
        "is_public",
        "attachment_public",
        "is_hidden",
        "hidden_reason",
        "created_at",
        "updated_at",
    ]
    readonly_fields = fields
    inlines = [VersionInline]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False  # on masque, on ne supprime pas (CLAUDE.md MOD-1)
