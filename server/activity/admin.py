from django.contrib import admin
from unfold.contrib.filters.admin import RangeDateFilter

from accounts.admin import SuperuserOnlyAdmin

from .models import ActivityEvent


@admin.register(ActivityEvent)
class ActivityEventAdmin(SuperuserOnlyAdmin):
    list_display = ("at", "kind", "email", "ip", "source_port", "registration_id")
    list_filter = (("at", RangeDateFilter), "kind")
    list_filter_submit = True
    search_fields = ("email", "ip", "registration_id", "ray_id")

    # A record that can be edited proves nothing.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
