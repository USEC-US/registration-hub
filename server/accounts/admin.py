from django.contrib import admin
from django.contrib.auth.admin import GroupAdmin as BaseGroupAdmin
from django.contrib.auth.admin import UserAdmin as BaseUserAdmin
from django.contrib.auth.models import Group
from unfold.admin import ModelAdmin

from tournaments.admin import OrganizerStaffAdmin

from .models import Institution, User


def _is_active_superuser(user) -> bool:
    return bool(user and user.is_active and user.is_superuser)


class SuperuserOnlyAdmin(ModelAdmin):
    def has_module_permission(self, request):
        return _is_active_superuser(request.user)

    def has_view_permission(self, request, obj=None):
        return _is_active_superuser(request.user)

    def has_add_permission(self, request):
        return _is_active_superuser(request.user)

    def has_change_permission(self, request, obj=None):
        return _is_active_superuser(request.user)

    def has_delete_permission(self, request, obj=None):
        return _is_active_superuser(request.user)


@admin.register(Institution)
class InstitutionAdmin(OrganizerStaffAdmin):
    list_display = (
        "label",
        "source",
        "review_status",
        "code",
        "short_name",
        "location",
    )
    list_filter = ("source", "review_status")
    search_fields = ("label", "code", "short_name", "english_name", "location")


@admin.register(User)
class AccountUserAdmin(SuperuserOnlyAdmin, BaseUserAdmin):
    model = User
    ordering = ("email",)
    list_display = (
        "email",
        "first_name",
        "last_name",
        "institution",
        "student_id",
        "is_staff",
        "is_active",
    )
    search_fields = (
        "email",
        "first_name",
        "last_name",
        "institution__label",
        "student_id",
    )
    fieldsets = (
        (None, {"fields": ("email", "password")}),
        (
            "Personal info",
            {"fields": ("first_name", "last_name", "institution")},
        ),
        (
            "Staff reference",
            {
                "fields": ("student_id",),
                "description": "Internal tracking only — not exposed to participants.",
            },
        ),
        (
            "Permissions",
            {
                "fields": (
                    "is_active",
                    "is_staff",
                    "is_superuser",
                    "groups",
                    "user_permissions",
                )
            },
        ),
        ("Important dates", {"fields": ("last_login", "date_joined")}),
    )
    add_fieldsets = (
        (
            None,
            {
                "classes": ("wide",),
                "fields": (
                    "email",
                    "first_name",
                    "last_name",
                    "institution",
                    "student_id",
                    "password1",
                    "password2",
                ),
            },
        ),
    )


admin.site.unregister(Group)


@admin.register(Group)
class SuperuserGroupAdmin(SuperuserOnlyAdmin, BaseGroupAdmin):
    pass
