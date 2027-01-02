from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.core.exceptions import ValidationError
from django.db import transaction
from django.utils import timezone

from config.organizers import require_organizer
from realtime.announce import announce

from .models import (
    PaymentAttempt,
    Registration,
    RegistrationMember,
    RegistrationStatusEvent,
)
from .payment_attempts import review_payment_attempt
from .reservations import (
    expire_due_registrations,
    is_expired,
    lock_registration,
    payment_state,
)


def _transition_registration(
    *,
    actor,
    registration_id: int,
    expected_status: str,
    to_status: str,
    note: str = "",
) -> Registration:
    require_organizer(actor, "registrations.change_registration")
    with transaction.atomic():
        registration = lock_registration(registration_id)
        expire_due_registrations(division_id=registration.tournament_game_id)
        registration.refresh_from_db()
        if is_expired(registration, now=timezone.now()):
            raise ValidationError("Payment reservation has expired.")
        if registration.status != expected_status:
            raise ValidationError(
                f"Cannot move a {registration.status} registration to {to_status}."
            )
        if (
            to_status == Registration.Status.WITHDRAWN
            and registration.competition_entries.filter(
                is_selected=True,
                status="ACTIVE",
                competition__stages__published_at__isnull=False,
            ).exists()
        ):
            raise ValidationError(
                "This entry is in a published bracket. Withdraw it in the "
                "competition first."
            )
        verified_attempt_id = None
        if (
            settings.IN_APP_PAYMENTS_ENABLED
            and to_status == Registration.Status.APPROVED
            and registration.fee_amount_snapshot > 0
        ):
            if payment_state(registration) == "VERIFIED":
                if (
                    not registration.payment_attempts.filter(
                        status=PaymentAttempt.Status.VERIFIED
                    )
                    .exclude(proof_file="")
                    .exists()
                ):
                    raise ValidationError("Payment proof is required before approval.")
            else:
                attempt = (
                    registration.payment_attempts.filter(
                        status=PaymentAttempt.Status.PENDING
                    )
                    .order_by("-pk")
                    .first()
                )
                if attempt is None or not attempt.proof_file:
                    raise ValidationError("Payment proof is required before approval.")
                review_payment_attempt(
                    actor=actor,
                    payment_attempt_id=attempt.pk,
                    status=PaymentAttempt.Status.VERIFIED,
                )
                verified_attempt_id = attempt.pk
        registration.status = to_status
        registration.save(update_fields=("status", "updated_at"))
        RegistrationStatusEvent.objects.create(
            registration=registration,
            from_status=expected_status,
            to_status=to_status,
            actor=actor,
            note=note.strip(),
            note_visible_to_player=to_status
            in (Registration.Status.REJECTED, Registration.Status.WITHDRAWN),
        )
        announce(f"registration:{registration.pk}")
        audit = f"Registration {expected_status} -> {to_status}"
        if verified_attempt_id is not None:
            audit += f"; payment attempt #{verified_attempt_id} PENDING -> VERIFIED"
        if note.strip():
            audit += f"; reason: {note.strip()}"
        LogEntry.objects.log_actions(
            user_id=actor.pk,
            queryset=[registration],
            action_flag=CHANGE,
            change_message=audit,
        )
        return registration


def start_review(*, actor, registration_id: int, note: str = "") -> Registration:
    return _transition_registration(
        actor=actor,
        registration_id=registration_id,
        expected_status=Registration.Status.SUBMITTED,
        to_status=Registration.Status.UNDER_REVIEW,
        note=note,
    )


def approve_registration(
    *, actor, registration_id: int, note: str = ""
) -> Registration:
    return _transition_registration(
        actor=actor,
        registration_id=registration_id,
        expected_status=Registration.Status.UNDER_REVIEW,
        to_status=Registration.Status.APPROVED,
        note=note,
    )


def reject_registration(*, actor, registration_id: int, note: str) -> Registration:
    if not note.strip():
        raise ValidationError("A rejection reason is required.")
    return _transition_registration(
        actor=actor,
        registration_id=registration_id,
        expected_status=Registration.Status.UNDER_REVIEW,
        to_status=Registration.Status.REJECTED,
        note=note,
    )


def withdraw_registration(*, actor, registration_id: int, note: str) -> Registration:
    if not note.strip():
        raise ValidationError("A withdrawal reason is required.")
    return _transition_registration(
        actor=actor,
        registration_id=registration_id,
        expected_status=Registration.Status.APPROVED,
        to_status=Registration.Status.WITHDRAWN,
        note=note,
    )


def release_gamer_tag(
    *, actor, registration_id: int, member: RegistrationMember, note: str = ""
) -> None:
    require_organizer(actor, "registrations.change_registration")
    with transaction.atomic():
        registration = lock_registration(registration_id)
        if registration.status not in Registration.active_statuses():
            raise ValidationError("This registration no longer holds a gamer tag.")
        if member.registration_id != registration.pk:
            raise ValidationError("This player is not in the registration.")
        member.tag_released = True
        member.save(update_fields=("tag_released",))
        LogEntry.objects.log_actions(
            user_id=actor.pk,
            queryset=[registration],
            action_flag=CHANGE,
            change_message=f"Released gamer tag {member.gamer_tag_snapshot}",
        )
