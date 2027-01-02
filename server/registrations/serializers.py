import re

from django.conf import settings
from django.utils import timezone
from rest_framework import serializers

from tournaments.models import TournamentGame

from .models import (
    PaymentAttempt,
    PaymentSettings,
    Registration,
    RegistrationMember,
    RegistrationStatusEvent,
)
from .payment_settings import resolve_payment_url
from .reservations import is_expired, payment_state
from .services import RegistrationMemberInput, gamer_tag_keys


class TournamentGameSummarySerializer(serializers.ModelSerializer):
    tournament_name = serializers.CharField(source="tournament.name", read_only=True)
    game_name = serializers.CharField(source="game.name", read_only=True)

    class Meta:
        model = TournamentGame
        fields = (
            "id",
            "tournament_name",
            "game_name",
            "main_roster_size",
            "substitute_limit",
            "fee_amount",
            "fee_currency",
        )


class RegistrationMemberReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = RegistrationMember
        fields = (
            "gamer_tag_snapshot",
            "school_snapshot",
            "is_captain",
            "roster_role",
            "display_order",
        )


class RegistrationStatusEventReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = RegistrationStatusEvent
        fields = ("to_status", "created_at")


class PaymentAttemptReadSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAttempt
        fields = ("id", "status", "amount", "currency", "created_at")


class RegistrationReadSerializer(serializers.ModelSerializer):
    tournament_game = TournamentGameSummarySerializer(read_only=True)
    members = RegistrationMemberReadSerializer(many=True, read_only=True)
    status_events = RegistrationStatusEventReadSerializer(many=True, read_only=True)
    payment_attempts = PaymentAttemptReadSerializer(many=True, read_only=True)
    payment_state = serializers.SerializerMethodField()
    expired = serializers.SerializerMethodField()
    payment_required = serializers.SerializerMethodField()
    payment_url = serializers.SerializerMethodField()
    payment_reference = serializers.SerializerMethodField()
    decision_reason = serializers.SerializerMethodField()

    class Meta:
        model = Registration
        fields = (
            "id",
            "tournament_game",
            "team_name",
            "team_tag",
            "status",
            "decision_reason",
            "fee_amount_snapshot",
            "fee_currency_snapshot",
            "payment_required",
            "payment_url",
            "payment_state",
            "payment_due_at",
            "expired",
            "payment_reference",
            "submitted_at",
            "members",
            "status_events",
            "payment_attempts",
        )

    def get_payment_state(self, obj: Registration) -> str:
        return payment_state(obj)

    def get_expired(self, obj: Registration) -> bool:
        return is_expired(obj, now=timezone.now())

    def get_payment_reference(self, obj: Registration) -> str:
        try:
            return obj.payment_intent.reference
        except Registration.payment_intent.RelatedObjectDoesNotExist:
            return ""

    def get_decision_reason(self, obj: Registration) -> str:
        if obj.status not in (
            Registration.Status.REJECTED,
            Registration.Status.WITHDRAWN,
        ):
            return ""
        return next(
            (
                event.note
                for event in reversed(obj.status_events.all())
                if event.to_status == obj.status and event.note_visible_to_player
            ),
            "",
        )

    def get_payment_required(self, obj: Registration) -> bool:
        return obj.fee_amount_snapshot > 0

    def _payment_settings(self) -> PaymentSettings | None:
        key = "registration_payment_settings"
        if key not in self.context:
            self.context[key] = PaymentSettings.objects.filter(pk=1).first()
        return self.context[key]

    def get_payment_url(self, obj: Registration) -> str | None:
        if settings.IN_APP_PAYMENTS_ENABLED or obj.fee_amount_snapshot <= 0:
            return None
        return resolve_payment_url(
            obj.tournament_game.tournament,
            payment_settings=self._payment_settings(),
            loaded=True,
        )


class StrictFieldsSerializer(serializers.Serializer):
    def to_internal_value(self, data):
        if not hasattr(data, "keys"):
            return super().to_internal_value(data)
        unknown_fields = set(data.keys()) - set(self.fields)
        if unknown_fields:
            raise serializers.ValidationError(
                {
                    field: "This field is not allowed."
                    for field in sorted(unknown_fields)
                }
            )
        return super().to_internal_value(data)


class RegistrationMemberSubmissionSerializer(StrictFieldsSerializer):
    first_name_snapshot = serializers.CharField(max_length=150)
    last_name_snapshot = serializers.CharField(max_length=150)
    date_of_birth_snapshot = serializers.DateField()
    student_id_snapshot = serializers.CharField(
        max_length=128, required=False, allow_blank=True, default=""
    )
    gamer_tag_snapshot = serializers.CharField(max_length=64)
    institution_id = serializers.IntegerField(
        min_value=1, required=False, allow_null=True
    )
    institution_label = serializers.CharField(
        max_length=255, required=False, allow_blank=True
    )

    def validate(self, attrs):
        if attrs.get("institution_id") and attrs.get("institution_label"):
            raise serializers.ValidationError(
                "Choose a catalogue institution or enter a custom label."
            )
        return attrs

    def validate_date_of_birth_snapshot(self, value):
        if value > timezone.localdate():
            raise serializers.ValidationError("Date of birth cannot be in the future.")
        if value.year < timezone.localdate().year - 100:
            raise serializers.ValidationError("Enter a real date of birth.")
        return value

    def validate_gamer_tag_snapshot(self, value):
        if not gamer_tag_keys(value):
            raise serializers.ValidationError("This field may not be blank.")
        return value

    is_captain = serializers.BooleanField()
    roster_role = serializers.ChoiceField(
        choices=RegistrationMember.RosterRole.choices, default="main"
    )
    display_order = serializers.IntegerField(min_value=1)


class RegistrationSubmissionSerializer(StrictFieldsSerializer):
    submitter_role = serializers.ChoiceField(choices=Registration.SubmitterRole.choices)
    manager_name_snapshot = serializers.CharField(
        max_length=100, allow_blank=True, required=False
    )
    contact_facebook_snapshot = serializers.CharField(max_length=255)
    contact_phone_snapshot = serializers.CharField(max_length=32)
    contact_email_snapshot = serializers.EmailField(allow_blank=True, required=False)
    contact_discord_snapshot = serializers.CharField(
        max_length=100, allow_blank=True, required=False
    )

    tournament_game = serializers.PrimaryKeyRelatedField(
        queryset=TournamentGame.objects.filter(tournament__is_published=True)
    )
    team_name = serializers.CharField(max_length=100, allow_blank=True)
    team_tag = serializers.CharField(
        max_length=5, allow_blank=True, required=False, default=""
    )
    payment_intent_token = serializers.UUIDField(required=False, allow_null=True)
    members = RegistrationMemberSubmissionSerializer(many=True)
    turnstile_token = serializers.CharField(
        write_only=True, required=False, allow_blank=True
    )

    def validate_contact_phone_snapshot(self, value):
        digits = sum(c.isdecimal() for c in value)
        if not re.fullmatch(r"\+?[\d\s().-]+", value) or not 8 <= digits <= 15:
            raise serializers.ValidationError(
                "Enter a phone number with 8 to 15 digits."
            )
        return value

    def validate_contact_facebook_snapshot(self, value):
        # Names are fine too, so only refuse links that are not web links.
        if re.match(
            r"(?!https?://)([a-z][a-z0-9+.-]*://|(javascript|data|vbscript):)",
            value,
            re.IGNORECASE,
        ):
            raise serializers.ValidationError("Enter a Facebook link or name.")
        return value

    def to_member_inputs(self) -> list[RegistrationMemberInput]:
        return [
            RegistrationMemberInput(**member)
            for member in self.validated_data["members"]
        ]


class PaymentAttemptSubmissionSerializer(StrictFieldsSerializer):
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField(max_length=3)
    proof_file = serializers.FileField()
    reference = serializers.CharField(max_length=128, allow_blank=True, required=False)
    turnstile_token = serializers.CharField(
        write_only=True, required=False, allow_blank=True
    )


class PaymentAttemptReceiptSerializer(serializers.ModelSerializer):
    class Meta:
        model = PaymentAttempt
        fields = ("id", "status", "amount", "currency", "created_at")


class PaymentReferenceRequestSerializer(StrictFieldsSerializer):
    tournament_game = serializers.PrimaryKeyRelatedField(
        queryset=TournamentGame.objects.filter(tournament__is_published=True)
    )
    token = serializers.UUIDField(required=False, allow_null=True)


class PaymentReferenceReadSerializer(serializers.Serializer):
    token = serializers.UUIDField()
    transfer_content_template = serializers.CharField()
    transfer_content_limit = serializers.IntegerField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField()


class PaymentCodeReadSerializer(serializers.Serializer):
    reference = serializers.CharField()


class PaymentInstructionsReadSerializer(serializers.Serializer):
    transfer_content = serializers.CharField()
    transfer_content_limit = serializers.IntegerField()


class PrivatePaymentProofSerializer(StrictFieldsSerializer):
    proof_file = serializers.FileField()
    reference = serializers.CharField(max_length=128, allow_blank=True, required=False)
    turnstile_token = serializers.CharField(
        write_only=True, required=False, allow_blank=True
    )


class PrivatePaymentInstructionsSerializer(serializers.Serializer):
    bank_name = serializers.CharField()
    bank_bin = serializers.CharField()
    account_number = serializers.CharField()
    account_holder = serializers.CharField()
    amount = serializers.DecimalField(max_digits=12, decimal_places=2)
    currency = serializers.CharField()
    transfer_content = serializers.CharField()
    transfer_content_limit = serializers.IntegerField()
    qr_payload = serializers.CharField(allow_null=True)
    qr_png_data_url = serializers.CharField(allow_null=True)
    qr_contains_transfer_content = serializers.BooleanField()


class RegistrationPaymentSessionSerializer(serializers.Serializer):
    tournament_slug = serializers.CharField(read_only=True)
    registration = RegistrationReadSerializer()
    payment_state = serializers.ChoiceField(
        choices=("NOT_REQUIRED", "UNPAID", "PENDING", "VERIFIED", "REJECTED")
    )
    payment_due_at = serializers.DateTimeField(allow_null=True)
    server_now = serializers.DateTimeField()
    expired = serializers.BooleanField()
    can_upload_proof = serializers.BooleanField()
    can_retry_registration = serializers.BooleanField()
    replacement_note = serializers.CharField()
    saved_submission = serializers.DictField(allow_null=True)
    institution_labels = serializers.DictField(child=serializers.CharField())
    instructions = PrivatePaymentInstructionsSerializer(allow_null=True)
