from django.contrib import admin
from django.db.models import Q
from unfold.contrib.filters.admin import RangeDateFilter

from accounts.admin import SuperuserOnlyAdmin

from .models import ActivityEvent
from .services import clean_ip, clean_ray_id


@admin.register(ActivityEvent)
class ActivityEventAdmin(SuperuserOnlyAdmin):
    list_display = (
        "at",
        "kind",
        "email",
        "ip",
        "source_port",
        "registration_id",
        "ray_id",
    )
    list_filter = (("at", RangeDateFilter), "kind")
    list_filter_submit = True
    search_fields = ("email",)  # shows the search box; see get_search_results
    search_help_text = "Whole email, IP address, registration number or ray ID."

    def get_search_results(self, request, queryset, search_term):
        """Exact matches only: the result may be handed to the authorities."""
        term = search_term.strip()
        if not term:
            return queryset, False
        match = Q(email__iexact=term)
        if ip := clean_ip(term):
            match |= Q(ip=ip)
        if ray_id := clean_ray_id(term):
            match |= Q(ray_id=ray_id)
        if term.isdecimal() and len(term) <= 18:
            match |= Q(registration_id=int(term))
        return queryset.filter(match), False

    # A record that can be edited proves nothing.
    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
