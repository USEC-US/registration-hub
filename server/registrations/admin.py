from pathlib import Path

from django import forms
from django.contrib import admin, messages
from django.contrib.admin.helpers import ACTION_CHECKBOX_NAME
from django.core.exceptions import PermissionDenied, ValidationError
from django.http import Http404, HttpResponseNotAllowed, HttpResponseRedirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html, format_html_join
from unfold.admin import ModelAdmin, TabularInline
from unfold.decorators import action
from unfold.enums import ActionVariant
from unfold.widgets import UnfoldAdminSelectWidget, UnfoldAdminTextareaWidget

from config.organizers import is_organizer_staff

from .admin_forms import PaymentSettingsForm
from .bank_catalogue import BankCatalogueError, sync_bank_catalogue
from .models import (
    Bank,
    PaymentAttempt,
    PaymentIntent,
    PaymentSettings,
    Registration,
    RegistrationMember,
    RegistrationStatusEvent,
)
from .reservations import active_registrations, is_expired, payment_state
from .services import (
    approve_registration,
    normalize_gamer_tag,
    reject_registration,
    release_gamer_tag,
    start_review,
    withdraw_registration,
)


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


class RegistrationStatusEventInline(ImmutableInline, TabularInline):
    model = RegistrationStatusEvent
    collapsible = True
    readonly_fields = (
        "from_status",
        "to_status",
        "actor",
        "note",
        "note_visible_to_player",
        "created_at",
    )


REVIEW_FIRST = " Mark new entries under review first."


def _messages(error):
    return getattr(error, "messages", None) or [str(error)]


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
        "enabled",
        "bank_bin",
        "bank_name",
        "account_number",
        "account_holder",
        "payment_hold_minutes",
    )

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


class ReviewFilter(admin.SimpleListFilter):
    title = "review"
    parameter_name = "review"

    def lookups(self, request, model_admin):
        return (("waiting", "Waiting for review"),)

    def queryset(self, request, queryset):
        if self.value() == "waiting":
            return queryset.filter(status__in=Registration.review_statuses())
        return queryset


@admin.register(Registration)
class RegistrationAdmin(GuardedReadOnlyAdmin):
    list_display = (
        "entry_name",
        "tournament_game",
        "responsible_name",
        "contact_phone_snapshot",
        "status",
        "submitted_at",
    )
    list_filter = (
        ReviewFilter,
        "status",
        "submitter_role",
        "tournament_game__tournament",
        "tournament_game",
        "tournament_game__game",
    )
    search_fields = (
        "team_name",
        "team_tag",
        "submitted_by__email",
        "manager_name_snapshot",
        "contact_phone_snapshot",
        "contact_facebook_snapshot",
        "contact_email_snapshot",
        "contact_discord_snapshot",
    )

    def get_search_fields(self, request):
        fields = list(self.search_fields)
        if request.user.has_perm("registrations.view_paymentintent"):
            fields.extend(
                ("payment_intent__reference", "payment_intent__transfer_content")
            )
        if request.user.has_perm("registrations.view_registrationmember"):
            fields.extend(
                (
                    "members__gamer_tag_snapshot",
                    "members__first_name_snapshot",
                    "members__last_name_snapshot",
                    "members__student_id_snapshot",
                    "members__school_snapshot",
                )
            )
        return tuple(fields)

    list_display_links = ("entry_name",)
    list_after_template = "admin/registrations/registration/row_links.html"
    list_select_related = ("tournament_game",)
    fieldsets = (
        (
            "Registration",
            {
                "classes": ("collapse",),
                "fields": (
                    "tournament_game",
                    "submitted_by",
                    "team_name",
                    "team_tag",
                    "status",
                ),
            },
        ),
        (
            "Private contact",
            {
                "classes": ("collapse",),
                "fields": (
                    "submitter_role",
                    "manager_name_snapshot",
                    "contact_phone_snapshot",
                    "contact_facebook_snapshot",
                    "contact_email_snapshot",
                    "contact_discord_snapshot",
                ),
            },
        ),
        (
            "Payment",
            {
                "classes": ("collapse",),
                "fields": (
                    "fee_amount_snapshot",
                    "fee_currency_snapshot",
                    "payment_due_at",
                    "payment_hold_minutes_snapshot",
                ),
            },
        ),
        (
            "Timestamps",
            {
                "classes": ("collapse",),
                "fields": ("submitted_at", "created_at", "updated_at"),
            },
        ),
    )
    inlines = (RegistrationStatusEventInline,)
    change_form_before_template = "admin/registrations/registration/review_panel.html"
    actions = ("mark_under_review", "approve_selected", "reject_selected")
    actions_detail = (
        "start_review_detail",
        "approve_detail",
        "reject_detail",
        "withdraw_detail",
        "release_tag_detail",
    )

    def get_queryset(self, request):
        return (
            super()
            .get_queryset(request)
            .select_related(
                "tournament_game__tournament", "tournament_game__game", "payment_intent"
            )
            .prefetch_related(
                "members__institution", "members__user", "payment_attempts"
            )
        )

    def change_view(self, request, object_id, form_url="", extra_context=None):
        registration = self.get_object(request, object_id)
        if registration is not None and self.has_view_or_change_permission(
            request, registration
        ):
            extra_context = {
                **(extra_context or {}),
                "review": self.review_panel(request, registration),
            }
        return super().change_view(request, object_id, form_url, extra_context)

    def review_panel(self, request, registration):
        payment = None
        if registration.fee_amount_snapshot > 0:
            visible = request.user.has_perm("registrations.view_paymentattempt")
            attempt = (
                max(
                    registration.payment_attempts.all(),
                    key=lambda item: (item.created_at, item.pk),
                    default=None,
                )
                if visible
                else None
            )
            try:
                intent = registration.payment_intent
            except PaymentIntent.DoesNotExist:
                intent = None
            payment = {
                "fee": f"{registration.fee_amount_snapshot:,.0f}",
                "currency": registration.fee_currency_snapshot,
                "visible": visible,
                "attempt": attempt,
                "proof": payment_proof_preview(attempt) if attempt else "",
                "transfer_content": (
                    intent.transfer_content
                    if visible
                    and intent
                    and request.user.has_perm("registrations.view_paymentintent")
                    else ""
                ),
                "record_url": (
                    reverse(
                        "admin:registrations_paymentattempt_change", args=[attempt.pk]
                    )
                    if attempt
                    else None
                ),
            }
        overdue = is_expired(registration, now=timezone.now())
        return {
            "overdue": overdue,
            "awaiting_payment": (
                not overdue
                and registration.status in Registration.review_statuses()
                and payment_state(registration) in ("UNPAID", "REJECTED")
            ),
            # Same rule the roster inline had: its own view permission.
            "members": (
                self._members_with_tag_conflicts(registration)
                if request.user.has_perm("registrations.view_registrationmember")
                else None
            ),
            "responsible": (
                f"{registration.get_submitter_role_display()} "
                f"{self.responsible_name(registration)}"
            ).strip(),
            "payment": payment,
        }

    @staticmethod
    def _members_with_tag_conflicts(registration):
        conflicts = {}
        if registration.status in Registration.active_statuses():
            for other in RegistrationMember.objects.filter(
                registration__in=active_registrations(now=timezone.now()).filter(
                    tournament_game=registration.tournament_game_id
                )
            ).exclude(registration=registration):
                tag = normalize_gamer_tag(other.gamer_tag_snapshot)
                conflicts.setdefault(tag, []).append(other.registration_id)
        members = list(registration.members.all())
        for member in members:
            tag = normalize_gamer_tag(member.gamer_tag_snapshot)
            member.tag_conflicts = conflicts.get(tag, [])
        return members

    @staticmethod
    def _approval_needs_payment(registration):
        return (
            registration.fee_amount_snapshot > 0
            and payment_state(registration) != "VERIFIED"
        )

    def _can_approve(self, request, registration):
        return not self._approval_needs_payment(registration) or request.user.has_perm(
            "registrations.change_paymentattempt"
        )

    def _approval_label(self, registration):
        return (
            "Verify payment and approve"
            if self._approval_needs_payment(registration)
            else "Approve registration"
        )

    @admin.display(description="Entry", ordering="team_name")
    def entry_name(self, obj):
        captain = next(iter(obj.members.all()), None)
        name = (
            obj.team_name
            or obj.team_tag
            or (captain.gamer_tag_snapshot if captain else f"#{obj.pk}")
        )
        return format_html('<span class="entry-name" title="{0}">{0}</span>', name)

    @admin.display(description="Responsible person")
    def responsible_name(self, obj):
        if obj.submitter_role == Registration.SubmitterRole.MANAGER:
            return obj.manager_name_snapshot or "—"
        captain = next(
            (member for member in obj.members.all() if member.is_captain), None
        )
        if captain is None:
            return "—"
        return (
            " ".join(
                filter(None, (captain.last_name_snapshot, captain.first_name_snapshot))
            )
            or captain.gamer_tag_snapshot
        )

    def get_list_display(self, request):
        if not self.has_change_permission(request):
            return self.list_display

        @admin.display(description="Review decision")
        def decision_links(obj):
            names = {
                Registration.Status.SUBMITTED: (
                    ("start_review_detail", "Start review"),
                ),
                Registration.Status.UNDER_REVIEW: (
                    ("approve_detail", self._approval_label(obj)),
                    ("reject_detail", "Reject"),
                ),
            }.get(obj.status, ())
            if not self._can_approve(request, obj):
                names = tuple(item for item in names if item[0] != "approve_detail")
            return format_html_join(
                " ",
                '<a class="font-medium text-primary-600 underline dark:text-primary-400" href="{}">{}</a>',
                (
                    (
                        reverse(
                            f"admin:registrations_registration_{name}", args=[obj.pk]
                        ),
                        label,
                    )
                    for name, label in names
                ),
            )

        return (*self.list_display, decision_links)

    def get_actions_detail(self, request, object_id):
        actions = super().get_actions_detail(request, object_id)
        registration = self.get_object(request, object_id)
        if registration is None:
            return []
        valid = {
            Registration.Status.SUBMITTED: {"start_review_detail"},
            Registration.Status.UNDER_REVIEW: {"approve_detail", "reject_detail"},
            Registration.Status.APPROVED: {"withdraw_detail"},
        }.get(registration.status, set())
        if (
            registration.status in Registration.active_statuses()
            and request.user.has_perm("registrations.view_registrationmember")
        ):
            valid.add("release_tag_detail")
        if not self._can_approve(request, registration):
            valid.discard("approve_detail")
        return [item for item in actions if item.method.original_function_name in valid]

    def _decision_view(
        self,
        request,
        object_id,
        title,
        command,
        form_class=forms.Form,
        variant="primary",
    ):
        if request.method not in ("GET", "POST"):
            return HttpResponseNotAllowed(["GET", "POST"])
        registration = self.get_object(request, object_id)
        if registration is None:
            raise Http404
        form = form_class(request.POST if request.method == "POST" else None)
        if request.method == "POST" and form.is_valid():
            fields = dict(form.cleaned_data)
            try:
                command(
                    actor=request.user,
                    registration_id=registration.pk,
                    note=fields.pop("reason", ""),
                    **fields,
                )
            except ValidationError as error:
                form.add_error(None, error)
            else:
                self.message_user(
                    request, f"{title} completed.", level=messages.SUCCESS
                )
                return HttpResponseRedirect(
                    reverse("admin:registrations_registration_change", args=[object_id])
                )
        return TemplateResponse(
            request,
            "admin/registrations/registration_decision.html",
            {
                **self.admin_site.each_context(request),
                "title": title,
                "registration": registration,
                "form": form,
                "button_variant": variant,
                "opts": self.model._meta,
                "change_url": reverse(
                    "admin:registrations_registration_change", args=[object_id]
                ),
            },
        )

    @action(
        permissions=["change"],
        description="Start review",
        variant=ActionVariant.PRIMARY,
    )
    def start_review_detail(self, request, object_id):
        return self._decision_view(request, object_id, "Start review", start_review)

    @action(
        permissions=["change"],
        description="Approve registration",
        # The theme's primary colour is red, too close to the Reject button.
        variant=ActionVariant.SUCCESS,
    )
    def approve_detail(self, request, object_id):
        registration = self.get_object(request, object_id)
        if registration is None:
            raise Http404
        if not self._can_approve(request, registration):
            raise PermissionDenied
        return self._decision_view(
            request,
            object_id,
            self._approval_label(registration),
            approve_registration,
            variant="success",
        )

    @action(permissions=["change"], description="Reject", variant=ActionVariant.DANGER)
    def reject_detail(self, request, object_id):
        return self._decision_view(
            request,
            object_id,
            "Reject",
            reject_registration,
            RejectionReasonForm,
            "danger",
        )

    @action(
        permissions=["change"], description="Withdraw", variant=ActionVariant.DANGER
    )
    def withdraw_detail(self, request, object_id):
        return self._decision_view(
            request,
            object_id,
            "Withdraw",
            withdraw_registration,
            WithdrawalReasonForm,
            "danger",
        )

    @action(permissions=["change"], description="Release a gamer tag")
    def release_tag_detail(self, request, object_id):
        if not request.user.has_perm("registrations.view_registrationmember"):
            raise PermissionDenied
        return self._decision_view(
            request,
            object_id,
            "Release a gamer tag",
            release_gamer_tag,
            lambda data: ReleaseTagForm(data, registration_id=object_id),
        )

    def _run_transition(
        self, request, queryset, command, *, label, note="", required, hint=""
    ):
        completed = 0
        skipped = []
        for registration in queryset:
            if registration.status != required:
                skipped.append(f"#{registration.pk}")
                continue
            try:
                command(
                    actor=request.user,
                    registration_id=registration.pk,
                    **({"note": note} if note else {}),
                )
            except (PermissionDenied, ValidationError) as error:
                self.message_user(
                    request,
                    f"Registration {registration.pk}: {' '.join(_messages(error))}",
                    level=messages.ERROR,
                )
            else:
                completed += 1
        if skipped:
            self.message_user(
                request,
                f"Skipped {len(skipped)} registration(s) that are not "
                f"{required.label.lower()}: {', '.join(skipped)}.{hint}",
                level=messages.WARNING,
            )
        if completed:
            self.message_user(
                request,
                f"{label} {completed} registration(s).",
                level=messages.SUCCESS,
            )

    def _bulk_confirmation(self, request, queryset, *, action_name, title, form):
        return TemplateResponse(
            request,
            "admin/registrations/registration_bulk_decision.html",
            {
                **self.admin_site.each_context(request),
                "title": title,
                "form": form,
                "items": [
                    (
                        registration,
                        self._approval_label(registration)
                        if action_name == "approve_selected"
                        else title,
                    )
                    for registration in queryset
                ],
                "action_name": action_name,
                "action_checkbox_name": ACTION_CHECKBOX_NAME,
                "opts": self.model._meta,
            },
        )

    @admin.action(
        permissions=["change"], description="Mark selected registrations under review"
    )
    def mark_under_review(self, request, queryset):
        self._run_transition(
            request,
            queryset,
            start_review,
            label="Started review for",
            required=Registration.Status.SUBMITTED,
        )

    @admin.action(permissions=["change"], description="Approve selected registrations")
    def approve_selected(self, request, queryset):
        if request.POST.get("confirm_action") != "1":
            return self._bulk_confirmation(
                request,
                queryset,
                action_name="approve_selected",
                title="Confirm registration approvals",
                form=forms.Form(),
            )
        self._run_transition(
            request,
            queryset,
            approve_registration,
            label="Approved",
            required=Registration.Status.UNDER_REVIEW,
            hint=REVIEW_FIRST,
        )

    @admin.action(permissions=["change"], description="Reject selected registrations")
    def reject_selected(self, request, queryset):
        form = RejectionReasonForm(
            request.POST if request.POST.get("confirm_action") == "1" else None
        )
        if not form.is_valid():
            return self._bulk_confirmation(
                request,
                queryset,
                action_name="reject_selected",
                title="Reject registrations",
                form=form,
            )
        self._run_transition(
            request,
            queryset,
            reject_registration,
            label="Rejected",
            note=form.cleaned_data["reason"],
            required=Registration.Status.UNDER_REVIEW,
            hint=REVIEW_FIRST,
        )


class RejectionReasonForm(forms.Form):
    reason = forms.CharField(
        label="Rejection reason",
        help_text="The player will see this reason.",
        widget=UnfoldAdminTextareaWidget,
        strip=True,
    )


class WithdrawalReasonForm(RejectionReasonForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["reason"].label = "Withdrawal reason"


class ReleaseTagForm(forms.Form):
    member = forms.ModelChoiceField(
        queryset=None,
        label="Player",
        help_text=(
            "Someone else can then register with this gamer tag. This entry stays "
            "as it is."
        ),
        widget=UnfoldAdminSelectWidget,
    )

    def __init__(self, *args, registration_id, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = RegistrationMember.objects.filter(
            registration=registration_id, tag_released=False
        )
        self.fields["member"].label_from_instance = lambda member: (
            member.gamer_tag_snapshot
        )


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
