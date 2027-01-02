from datetime import timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.utils import timezone

from activity.models import ActivityEvent
from activity.services import RequestOrigin, record_activity
from config.organizers import require_organizer
from realtime.announce import announce

from .images import prepare_payment_image
from .models import PaymentAttempt, Registration, RegistrationAccess
from .reservations import (
    expire_due_registrations,
    is_expired,
    lock_registration,
    payment_state,
)


def submit_payment_attempt(
    *,
    actor,
    registration_id: int,
    amount: Decimal,
    currency: str,
    proof_file=None,
    reference: str = "",
    registration_access=None,
    origin: RequestOrigin | None = None,
) -> PaymentAttempt:
    """Only visitors' uploads, which have an origin, go in the activity log."""
    if not settings.IN_APP_PAYMENTS_ENABLED:
        raise ValidationError("In-app payments are disabled.")
    attempt = None
    try:
        with transaction.atomic():
            registration = lock_registration(registration_id)
            if not registration.tournament_game.tournament.is_published:
                raise ValidationError("Tournament is not published.")
            if registration_access is not None:
                authorized = (
                    isinstance(registration_access, RegistrationAccess)
                    and registration_access.pk is not None
                    and RegistrationAccess.objects.filter(
                        pk=registration_access.pk,
                        registration_id=registration.pk,
                        credential_hash=registration_access.credential_hash,
                    ).exists()
                )
            else:
                authorized = (
                    actor is not None
                    and actor.is_authenticated
                    and actor.pk is not None
                    and registration.submitted_by_id == actor.pk
                )
            if not authorized:
                raise PermissionDenied("Only the submitter can add a payment attempt.")
            if registration.fee_amount_snapshot <= Decimal("0.00"):
                raise ValidationError("This registration has no payment due.")
            if amount != registration.fee_amount_snapshot:
                raise ValidationError("Payment amount must match the registration fee.")
            if currency.upper() != registration.fee_currency_snapshot:
                raise ValidationError(
                    "Payment currency must match the registration fee."
                )
            prepared = prepare_payment_image(proof_file)
            # Sanitization may cross the deadline. The authoritative check is after it.
            expire_due_registrations(division_id=registration.tournament_game_id)
            registration.refresh_from_db()
            if is_expired(registration, now=timezone.now()):
                raise ValidationError("Payment reservation has expired.")
            if registration.payment_due_at is not None and (
                registration.status not in Registration.active_statuses()
                or payment_state(registration) in ("PENDING", "VERIFIED")
            ):
                raise ValidationError(
                    "This registration cannot accept another payment proof."
                )
            attempt = PaymentAttempt(
                registration=registration,
                method=PaymentAttempt.Method.MANUAL_PROOF,
                status=PaymentAttempt.Status.PENDING,
                amount=amount,
                currency=currency.upper(),
                proof_file=prepared,
                reference=reference.strip(),
            )
            attempt.save()
            if origin is not None:
                record_activity(
                    ActivityEvent.Kind.PAYMENT_PROOF_UPLOADED,
                    user=actor,
                    origin=origin,
                    registration_id=registration.pk,
                )
            announce(f"registration:{registration.pk}")
        return attempt
    except Exception:
        if attempt is not None and attempt.proof_file and attempt.proof_file._committed:
            attempt.proof_file.delete(save=False)
        raise


def review_payment_attempt(
    *,
    actor,
    payment_attempt_id: int,
    status: str,
    note: str = "",
) -> PaymentAttempt:
    require_organizer(actor, "registrations.change_paymentattempt")
    if status not in {PaymentAttempt.Status.VERIFIED, PaymentAttempt.Status.REJECTED}:
        raise ValidationError("A payment attempt may only be verified or rejected.")

    if status == PaymentAttempt.Status.REJECTED and not note.strip():
        raise ValidationError("A rejection reason is required.")
    with transaction.atomic():
        registration_id = PaymentAttempt.objects.values_list(
            "registration_id", flat=True
        ).get(pk=payment_attempt_id)
        registration = lock_registration(registration_id)
        expire_due_registrations(division_id=registration.tournament_game_id)
        registration.refresh_from_db()
        if registration.payment_due_at is not None and (
            is_expired(registration, now=timezone.now())
            or registration.status not in Registration.active_statuses()
        ):
            raise ValidationError("This registration is no longer active.")
        payment_attempt = PaymentAttempt.objects.select_for_update().get(
            pk=payment_attempt_id
        )
        if payment_attempt.status != PaymentAttempt.Status.PENDING:
            raise ValidationError("Only a pending payment attempt may be reviewed.")
        if status == PaymentAttempt.Status.VERIFIED and not payment_attempt.proof_file:
            raise ValidationError("Payment proof is required before verification.")
        payment_attempt.status = status
        payment_attempt.reviewed_by = actor
        payment_attempt.reviewed_at = timezone.now()
        payment_attempt.review_note = note.strip()
        payment_attempt.save(
            update_fields=("status", "reviewed_by", "reviewed_at", "review_note")
        )
        announce(f"registration:{registration.pk}")
        audit = f"Payment attempt PENDING -> {status}"
        if note.strip():
            audit += f"; reason: {note.strip()}"
        LogEntry.objects.log_actions(
            user_id=actor.pk,
            queryset=[payment_attempt],
            action_flag=CHANGE,
            change_message=audit,
        )
        if (
            status == PaymentAttempt.Status.REJECTED
            and registration.payment_due_at is not None
            and payment_state(registration) not in ("PENDING", "VERIFIED")
        ):
            registration.payment_due_at = payment_attempt.reviewed_at + timedelta(
                minutes=registration.payment_hold_minutes_snapshot
            )
            registration.save(update_fields=("payment_due_at", "updated_at"))
        return payment_attempt
