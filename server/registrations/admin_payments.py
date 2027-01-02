from pathlib import Path

from django.conf import settings
from django.contrib import admin, messages
from django.core.exceptions import PermissionDenied
from django.http import HttpResponseNotAllowed, HttpResponseRedirect
from django.urls import path, reverse
from django.utils.html import format_html
from unfold.admin import ModelAdmin

from config.organizers import is_organizer_staff

from .admin_forms import PaymentSettingsForm
from .bank_catalogue import BankCatalogueError, sync_bank_catalogue
from .models import Bank, PaymentAttempt, PaymentIntent, PaymentSettings


class ImmutableInline:
    extra = 0
    can_delete = False

    def has_add_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False


@admin.display(description="Payment proof")
def payment_proof_preview(obj):
    if not obj.proof_file:
        return "—"
    url = obj.proof_file.url
    if Path(obj.proof_file.name).suffix.lower() not in {
        ".jpg",
        ".jpeg",
        ".png",
        ".webp",
    }:
        return format_html('<a href="{}">Download proof</a>', url)
    return format_html(
        '<a href="{}" target="_blank" rel="noopener">'
        '<img src="{}" alt="Payment proof" '
        'style="display:block;max-width:100%;max-height:70vh;object-fit:contain"></a>',
        url,
        url,
    )


class GuardedReadOnlyAdmin(ModelAdmin):
    def has_module_permission(self, request):
        return is_organizer_staff(request.user) and super().has_module_permission(
            request
        )

    def has_view_permission(self, request, obj=None):
        return is_organizer_staff(request.user) and super().has_view_permission(
            request, obj
        )

    def has_change_permission(self, request, obj=None):
        return is_organizer_staff(request.user) and super().has_change_permission(
            request, obj
        )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    def get_readonly_fields(self, request, obj=None):
        return tuple(field.name for field in self.model._meta.fields)


@admin.register(Bank)
class BankAdmin(GuardedReadOnlyAdmin):
    list_display = ("short_name", "name", "code", "bin", "is_active", "last_synced_at")
    list_filter = ("is_active",)
    search_fields = ("name", "short_name", "code", "bin", "swift_code")
    change_list_template = "admin/registrations/bank/change_list.html"

    def has_change_permission(self, request, obj=None):
        return False

    def has_sync_permission(self, request):
        return (
            is_organizer_staff(request.user)
            and request.user.has_perm("registrations.change_bank")
            and request.user.has_perm("registrations.view_bank")
        )

    def get_urls(self):
        return [
            path(
                "sync/",
                self.admin_site.admin_view(self.sync_view),
                name="registrations_bank_sync",
            ),
        ] + super().get_urls()

    def changelist_view(self, request, extra_context=None):
        return super().changelist_view(
            request,
            extra_context={
                **(extra_context or {}),
                "can_sync_banks": self.has_sync_permission(request),
            },
        )

    def sync_view(self, request):
        if not self.has_sync_permission(request):
            raise PermissionDenied
        if request.method != "POST":
            return HttpResponseNotAllowed(["POST"])
        try:
            result = sync_bank_catalogue(actor=request.user)
        except BankCatalogueError as error:
            self.message_user(request, str(error), level=messages.ERROR)
        else:
            self.message_user(
                request,
                f"Bank catalogue refreshed: {result['created']} new, "
                f"{result['updated']} refreshed, {result['deactivated']} inactive.",
                level=messages.SUCCESS,
            )
        return HttpResponseRedirect(reverse("admin:registrations_bank_changelist"))


@admin.register(PaymentSettings)
class PaymentSettingsAdmin(ModelAdmin):
    form = PaymentSettingsForm
    fields = (
        "payment_url",
        "enabled",
        "bank_bin",
        "bank_name",
        "account_number",
        "account_holder",
        "payment_hold_minutes",
    )

    def get_fields(self, request, obj=None):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            return ("payment_url",)
        return self.fields

    def has_module_permission(self, request):
        return is_organizer_staff(request.user) and super().has_module_permission(
            request
        )

    def has_view_permission(self, request, obj=None):
        return is_organizer_staff(request.user) and super().has_view_permission(
            request, obj
        )

    # Every fee goes to this account, so a stolen organizer login must not reach it.
    def has_change_permission(self, request, obj=None):
        return request.user.is_superuser and super().has_change_permission(request, obj)

    def has_add_permission(self, request):
        return (
            request.user.is_superuser
            and super().has_add_permission(request)
            and not PaymentSettings.objects.exists()
        )

    def changelist_view(self, request, extra_context=None):
        # A singleton: the list page only ever leads to its one form.
        if not self.has_view_or_change_permission(request):
            raise PermissionDenied
        settings = PaymentSettings.objects.first()
        if settings is None:
            if not self.has_add_permission(request):
                return super().changelist_view(request, extra_context)
            return HttpResponseRedirect(
                reverse("admin:registrations_paymentsettings_add")
            )
        return HttpResponseRedirect(
            reverse("admin:registrations_paymentsettings_change", args=[settings.pk])
        )

    def has_delete_permission(self, request, obj=None):
        return False


@admin.register(PaymentAttempt)
class PaymentAttemptAdmin(GuardedReadOnlyAdmin):
    list_display = ("id", "registration", "amount", "currency", "status", "created_at")
    list_filter = ("status", "currency", "registration__tournament_game__tournament")
    search_fields = ("reference",)

    def get_search_fields(self, request):
        fields = list(self.search_fields)
        if request.user.has_perm("registrations.view_registration"):
            fields.extend(
                (
                    "registration__team_name",
                    "registration__team_tag",
                    "registration__submitted_by__email",
                    "registration__manager_name_snapshot",
                    "registration__contact_phone_snapshot",
                )
            )
        if request.user.has_perm("registrations.view_paymentintent"):
            fields.extend(
                (
                    "registration__payment_intent__reference",
                    "registration__payment_intent__transfer_content",
                )
            )
        return tuple(fields)

    list_select_related = ("registration",)
    actions = ()

    def get_readonly_fields(self, request, obj=None):
        return (*super().get_readonly_fields(request, obj), payment_proof_preview)


@admin.register(PaymentIntent)
class PaymentIntentAdmin(GuardedReadOnlyAdmin):
    list_display = (
        "reference",
        "transfer_content",
        "tournament_game",
        "registration",
        "amount",
        "currency",
        "created_at",
    )
    search_fields = (
        "reference",
        "transfer_content",
        "registration__team_name",
        "registration__team_tag",
    )
    list_select_related = ("tournament_game", "registration")
