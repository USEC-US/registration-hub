import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator, RegexValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from tournaments.models import TournamentGame
from tournaments.payment_links import validate_club_facebook_url


class Registration(models.Model):
    class SubmitterRole(models.TextChoices):
        CAPTAIN = "captain", "Captain"
        MANAGER = "manager", "Manager"

    class Status(models.TextChoices):
        SUBMITTED = "SUBMITTED", "Submitted"
        UNDER_REVIEW = "UNDER_REVIEW", "Under review"
        APPROVED = "APPROVED", "Approved"
        REJECTED = "REJECTED", "Rejected"
        EXPIRED = "EXPIRED", "Expired"
        WITHDRAWN = "WITHDRAWN", "Withdrawn"

    tournament_game = models.ForeignKey(
        TournamentGame,
        on_delete=models.PROTECT,
        related_name="registrations",
        verbose_name="division",
    )
    submitted_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="submitted_registrations",
        null=True,
        blank=True,
    )
    submitter_role = models.CharField(
        max_length=10, choices=SubmitterRole.choices, blank=True
    )
    manager_name_snapshot = models.CharField(max_length=100, blank=True)
    contact_facebook_snapshot = models.CharField(max_length=255, blank=True)
    contact_phone_snapshot = models.CharField(max_length=32, blank=True)
    contact_email_snapshot = models.EmailField(blank=True)
    contact_discord_snapshot = models.CharField(max_length=100, blank=True)
    team_name = models.CharField(max_length=100, blank=True)
    team_tag = models.CharField(max_length=5, blank=True)
    status = models.CharField(max_length=20, choices=Status.choices)
    fee_amount_snapshot = models.DecimalField(max_digits=12, decimal_places=2)
    fee_currency_snapshot = models.CharField(max_length=3)
    payment_due_at = models.DateTimeField(null=True, blank=True)
    payment_hold_minutes_snapshot = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        validators=[MinValueValidator(15), MaxValueValidator(1440)],
    )
    submitted_at = models.DateTimeField(default=timezone.now)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @classmethod
    def active_statuses(cls) -> tuple[str, ...]:
        return (cls.Status.SUBMITTED, cls.Status.UNDER_REVIEW, cls.Status.APPROVED)

    @classmethod
    def review_statuses(cls) -> tuple[str, ...]:
        return (cls.Status.SUBMITTED, cls.Status.UNDER_REVIEW)

    def __str__(self) -> str:
        return f"Registration #{self.pk} ({self.team_name or 'individual'})"


class RegistrationMember(models.Model):
    class RosterRole(models.TextChoices):
        MAIN = "main", "Main player"
        SUBSTITUTE = "substitute", "Substitute"

    registration = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="members"
    )
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="claimed_registration_memberships",
    )
    gamer_tag_snapshot = models.CharField(max_length=64)
    first_name_snapshot = models.CharField("first name", max_length=150, blank=True)
    last_name_snapshot = models.CharField("last name", max_length=150, blank=True)
    date_of_birth_snapshot = models.DateField("date of birth", null=True, blank=True)
    student_id_snapshot = models.CharField("student ID", max_length=128, blank=True)
    institution = models.ForeignKey(
        "accounts.Institution",
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="registration_members",
    )
    school_snapshot = models.CharField(max_length=255, blank=True)
    is_captain = models.BooleanField(default=False)
    roster_role = models.CharField(
        max_length=10, choices=RosterRole.choices, default=RosterRole.MAIN
    )
    display_order = models.PositiveSmallIntegerField(validators=[MinValueValidator(1)])
    # Set by an organizer so that a disputed tag no longer blocks its real owner.
    tag_released = models.BooleanField(default=False, editable=False)

    class Meta:
        ordering = ("display_order", "pk")
        constraints = [
            models.CheckConstraint(
                condition=Q(roster_role__in=("main", "substitute")),
                name="registration_member_valid_roster_role",
            ),
            models.UniqueConstraint(
                fields=("registration",),
                condition=Q(is_captain=True),
                name="one_captain_per_registration",
            ),
            models.UniqueConstraint(
                fields=("registration", "display_order"),
                name="unique_member_display_order",
            ),
        ]

    def __str__(self) -> str:
        return (
            " ".join(filter(None, (self.last_name_snapshot, self.first_name_snapshot)))
            or self.gamer_tag_snapshot
        )


class PaymentAttempt(models.Model):
    class Method(models.TextChoices):
        MANUAL_PROOF = "MANUAL_PROOF", "Manual proof"

    class Status(models.TextChoices):
        PENDING = "PENDING", "Pending"
        VERIFIED = "VERIFIED", "Verified"
        REJECTED = "REJECTED", "Rejected"

    registration = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="payment_attempts"
    )
    method = models.CharField(max_length=20, choices=Method.choices)
    status = models.CharField(
        max_length=20, choices=Status.choices, default=Status.PENDING
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    proof_file = models.FileField(upload_to="payment-proofs/%Y/%m/", blank=True)
    reference = models.CharField(max_length=128, blank=True)
    reviewed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reviewed_payment_attempts",
    )
    reviewed_at = models.DateTimeField(null=True, blank=True)
    review_note = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Payment attempt #{self.pk} for registration #{self.registration_id}"


class RegistrationStatusEvent(models.Model):
    registration = models.ForeignKey(
        Registration, on_delete=models.CASCADE, related_name="status_events"
    )
    from_status = models.CharField(max_length=20, blank=True)
    to_status = models.CharField(max_length=20, choices=Registration.Status.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="registration_status_events",
    )
    note = models.TextField(blank=True)
    # Off by default: earlier notes were written for staff only.
    note_visible_to_player = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ("created_at", "pk")

    def __str__(self) -> str:
        return (
            f"{self.get_to_status_display()} for registration #{self.registration_id}"
        )


class PaymentIntent(models.Model):
    transfer_content_template = models.TextField(blank=True, editable=False)
    transfer_content_limit = models.PositiveSmallIntegerField(
        default=100, editable=False
    )
    transfer_content = models.CharField(max_length=150, blank=True, editable=False)
    # Private claim token; the payment reference itself never grants access.
    token = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    reference = models.CharField(max_length=14, unique=True, editable=False)
    tournament_game = models.ForeignKey(
        "tournaments.TournamentGame",
        on_delete=models.PROTECT,
        verbose_name="division",
    )
    registration = models.OneToOneField(
        Registration,
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="payment_intent",
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    currency = models.CharField(max_length=3)
    bank_name_snapshot = models.CharField(max_length=100, blank=True, editable=False)
    bank_bin_snapshot = models.CharField(max_length=6, blank=True, editable=False)
    account_number_snapshot = models.CharField(
        max_length=19, blank=True, editable=False
    )
    account_holder_snapshot = models.CharField(
        max_length=160, blank=True, editable=False
    )
    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self) -> str:
        return f"Payment reference {self.reference}"


class Bank(models.Model):
    bin = models.CharField(
        "BIN",
        max_length=6,
        unique=True,
        validators=[RegexValidator(r"\A[0-9]{6}\Z", "Enter exactly six ASCII digits.")],
    )
    name = models.CharField(max_length=255)
    short_name = models.CharField(max_length=100)
    code = models.CharField(max_length=50)
    logo_url = models.URLField(max_length=500, blank=True)
    swift_code = models.CharField(max_length=50, blank=True)
    transfer_supported = models.BooleanField(
        default=False,
        help_text="The provider reports that this bank's app can scan VietQR.",
    )
    lookup_supported = models.BooleanField(default=False)
    is_active = models.BooleanField(default=True)
    last_synced_at = models.DateTimeField()

    class Meta:
        ordering = ("short_name", "bin")

    def __str__(self):
        return f"{self.short_name} ({self.code}) — {self.bin}"


class PaymentSettings(models.Model):
    id = models.PositiveSmallIntegerField(primary_key=True, default=1, editable=False)
    payment_url = models.URLField(
        "Facebook payment link",
        max_length=500,
        blank=True,
        default="",
        db_default="",
        validators=[validate_club_facebook_url],
        help_text=(
            "Club-wide Facebook link shown for paid entries when in-app payments are "
            "disabled. Defaults to https://facebook.com/hcmusec when blank."
        ),
    )
    enabled = models.BooleanField(default=False)
    bank_name = models.CharField(max_length=100, blank=True, default="")
    bank_bin = models.CharField(max_length=6, blank=True, default="")
    account_number = models.CharField(max_length=19, blank=True, default="")
    account_holder = models.CharField(max_length=160, blank=True, default="")
    payment_hold_minutes = models.PositiveSmallIntegerField(
        default=60,
        validators=[MinValueValidator(15), MaxValueValidator(1440)],
    )

    class Meta:
        verbose_name_plural = "payment settings"
        constraints = [
            models.CheckConstraint(
                condition=Q(id=1), name="payment_settings_singleton_identity"
            ),
            models.CheckConstraint(
                condition=Q(payment_hold_minutes__range=(15, 1440)),
                name="payment_settings_hold_minutes_range",
            ),
        ]

    def clean(self):
        super().clean()
        if not self.enabled:
            return
        from .payment_settings import payment_destination_errors

        errors = payment_destination_errors(
            bank_name=self.bank_name,
            bank_bin=self.bank_bin,
            account_number=self.account_number,
            account_holder=self.account_holder,
        )
        if errors:
            raise ValidationError(errors)

    def __str__(self) -> str:
        return "Receiving bank settings"


class RegistrationAccess(models.Model):
    registration = models.OneToOneField(
        Registration, on_delete=models.CASCADE, related_name="saved_access"
    )
    credential_hash = models.CharField(max_length=64, unique=True, editable=False)
    request_digest = models.CharField(max_length=64, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
