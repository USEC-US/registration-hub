import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from ipaddress import ip_address, ip_network

from django.conf import settings
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.validators import validate_email
from django.db import IntegrityError, transaction
from django.utils import timezone

from accounts.models import Institution
from accounts.services.institutions import (
    normalize_institution_label,
    resolve_institution,
)
from activity.models import ActivityEvent
from activity.services import RequestOrigin, record_activity
from realtime.announce import announce
from tournaments.models import TournamentGame
from tournaments.payment_content import render_transfer_content

from .images import prepare_payment_image
from .models import (
    PaymentAttempt,
    PaymentIntent,
    Registration,
    RegistrationAccess,
    RegistrationMember,
    RegistrationStatusEvent,
)
from .payment_attempts import review_payment_attempt, submit_payment_attempt
from .payment_settings import require_payment_settings
from .payments import create_payment_intent
from .reservations import (
    active_registrations,
    expire_due_registrations,
    is_expired,
)
from .review_services import (
    approve_registration,
    reject_registration,
    release_gamer_tag,
    start_review,
    withdraw_registration,
)

__all__ = [
    "UNPAID_ENTRIES_PER_ADDRESS",
    "RegistrationMemberInput",
    "approve_registration",
    "gamer_tag_keys",
    "reject_registration",
    "release_gamer_tag",
    "review_payment_attempt",
    "start_review",
    "submit_payment_attempt",
    "submit_registration",
    "withdraw_registration",
]

# Unpaid entries hold a slot until their deadline. Players on a campus network can
# share one address, so this must leave room for many teams paying at once.
UNPAID_ENTRIES_PER_ADDRESS = 25


# Letters that render as nothing, so category alone does not catch them.
_BLANK_LETTERS = re.compile("[\u034f\u115f\u1160\u17b4\u17b5\ufe00-\ufe0f]")

# Letters that look like a Latin one: mostly from Unicode's confusables.txt, plus small
# capitals and a few near matches. Case matters: a Greek nu looks like "v", but its
# capital looks like "N".
# shortcut: only alphabets that are easy to type; add others if players use them.
_LOOK_ALIKES = str.maketrans(
    {
        letter: latin
        for letters, latins in (
            ("АВЕҺІЈКМНОРСТУҮХЅԌԚԜѴӀ", "ABEHIJKMHOPCTYYXSGQWVl"),
            ("аеһіјкморстуүхѕԁԛԝѵӏгь", "aehijkmopctyyxsdqwvlrb"),
            ("ΑΒΕΖΗΙΚΜΝΟΡΤΥΧͿ", "ABEZHIKMNOPTYXJ"),
            ("αβεηικνορστυχγϳ", "abenikvopotuxyj"),
            ("ՕՏՍօոսհյցզք", "OSUonuhjgqf"),
            ("ıȷɑɡɩ", "ijagi"),
            ("ᴀʙᴄᴅᴇꜰɢʜɪᴊᴋʟᴍɴᴏᴘʀꜱᴛᴜᴠᴡʏᴢ", "abcdefghijklmnoprstuvwyz"),
        )
        for letter, latin in zip(letters, latins, strict=True)
    }
)


def gamer_tag_keys(value: str) -> set[str]:
    """Two tags are the same if they share a key; no keys means nothing visible.

    One key ignores case, the other is what the tag looks like as typed. A single key
    cannot do both, because a look-alike often resembles different Latin letters in
    upper and lower case.
    """
    text = unicodedata.normalize("NFKC", " ".join(value.split()))
    text = "".join(c for c in text if not unicodedata.category(c).startswith("C"))
    text = _BLANK_LETTERS.sub("", text)
    # Split accents off first, so an accented look-alike matches its Latin twin.
    look = unicodedata.normalize("NFD", text).translate(_LOOK_ALIKES)
    look = unicodedata.normalize("NFC", look)
    return {normalize_institution_label(text), normalize_institution_label(look)} - {""}


def _network_of(address: str) -> str:
    """One IPv6 connection can use every address in its /64, so count that as one."""
    try:
        parsed = ip_address(address)
    except ValueError:
        return address
    if parsed.version == 4 or parsed.ipv4_mapped:
        return address
    return str(ip_network((int(parsed), 64), strict=False))


@dataclass(frozen=True)
class RegistrationMemberInput:
    gamer_tag_snapshot: str
    is_captain: bool
    display_order: int
    first_name_snapshot: str = ""
    last_name_snapshot: str = ""
    date_of_birth_snapshot: date | None = None
    student_id_snapshot: str = ""
    roster_role: str = RegistrationMember.RosterRole.MAIN
    institution_id: int | None = None
    institution_label: str | None = None
    # Historical service callers only; never accepted by the API.
    school_snapshot: str = ""


def submit_registration(
    *,
    submitted_by,
    tournament_game_id: int,
    team_name: str,
    team_tag: str = "",
    members: Sequence[RegistrationMemberInput],
    submitter_role: str,
    contact_facebook_snapshot: str,
    contact_phone_snapshot: str,
    manager_name_snapshot: str = "",
    contact_email_snapshot: str = "",
    contact_discord_snapshot: str = "",
    proof_file=None,
    reference: str = "",
    payment_intent_token=None,
    access_credential: str | None = None,
    request_digest: str | None = None,
    client_address: str = "",
    origin: RequestOrigin | None = None,
) -> Registration:
    """Only visitors' submissions, which have an origin, go in the activity log."""
    from .access import hash_credential, lock_submission_credential, replay_registration

    credential_hash = (
        hash_credential(access_credential) if access_credential is not None else None
    )
    if credential_hash and (
        not isinstance(request_digest, str)
        or not re.fullmatch(r"[0-9a-f]{64}", request_digest)
    ):
        raise ValidationError(
            "A canonical request digest is required for saved access."
        )
    attempt = None
    try:
        with transaction.atomic():
            if credential_hash:
                lock_submission_credential(credential_hash)
                replay = replay_registration(
                    credential_hash=credential_hash,
                    request_digest=request_digest,
                    submitted_by=submitted_by,
                    tournament_game_id=tournament_game_id,
                )
                if replay is not None:
                    return replay
            contacts = {
                "manager_name_snapshot": manager_name_snapshot.strip(),
                "contact_facebook_snapshot": contact_facebook_snapshot.strip(),
                "contact_phone_snapshot": contact_phone_snapshot.strip(),
                "contact_email_snapshot": contact_email_snapshot.strip(),
                "contact_discord_snapshot": contact_discord_snapshot.strip(),
            }
            if submitter_role not in Registration.SubmitterRole.values:
                raise ValidationError({"submitter_role": "Choose captain or manager."})
            for field in ("contact_facebook_snapshot", "contact_phone_snapshot"):
                if not contacts[field]:
                    raise ValidationError({field: "This field is required."})
            if submitter_role == "manager" and not contacts["manager_name_snapshot"]:
                raise ValidationError(
                    {"manager_name_snapshot": "Enter the manager name."}
                )
            if submitter_role == "captain" and contacts["manager_name_snapshot"]:
                raise ValidationError(
                    {"manager_name_snapshot": "Captain submissions have no manager."}
                )
            if contacts["contact_email_snapshot"]:
                validate_email(contacts["contact_email_snapshot"])
            tournament_game = (
                TournamentGame.objects.select_for_update()
                .select_related("tournament")
                .get(pk=tournament_game_id)
            )
            if not tournament_game.tournament.is_published:
                raise ValidationError("Tournament is not published.")
            if (
                not tournament_game.registration_opens_at
                <= timezone.now()
                < tournament_game.registration_closes_at
            ):
                raise ValidationError("Registration is not open.")
            expire_due_registrations(division_id=tournament_game.pk)
            active = active_registrations(now=timezone.now()).filter(
                tournament_game=tournament_game
            )
            if (
                tournament_game.registration_capacity is not None
                and active.count() >= tournament_game.registration_capacity
            ):
                raise ValidationError("Registration capacity has been reached.")
            holds_key = (
                f"unpaid-entries:{tournament_game.pk}:{_network_of(client_address)}"
            )
            held_ids = cache.get(holds_key, [])
            if (
                settings.IN_APP_PAYMENTS_ENABLED
                and tournament_game.fee_amount > 0
                and client_address
                and active.filter(pk__in=held_ids)
                .exclude(payment_attempts__status__in=("PENDING", "VERIFIED"))
                .count()
                >= UNPAID_ENTRIES_PER_ADDRESS
            ):
                raise ValidationError(
                    "Too many unpaid registrations from this network. Pay for one of "
                    "them, or try again later."
                )
            _validate_roster(
                tournament_game=tournament_game, team_name=team_name, members=members
            )
            normalized_team_tag = team_tag.strip()
            if tournament_game.is_team:
                if not re.fullmatch(r"[A-Za-z0-9]{2,5}", normalized_team_tag):
                    raise ValidationError(
                        {"team_tag": "Enter 2–5 letters (A–Z) or digits (0–9)."}
                    )
            elif normalized_team_tag:
                raise ValidationError(
                    {"team_tag": "Solo registrations have no team tag."}
                )
            if submitter_role == "captain" and not any(
                m.display_order == 1 and m.is_captain for m in members
            ):
                raise ValidationError(
                    {"members": "Captain submitters must occupy roster slot 1."}
                )
            if not settings.IN_APP_PAYMENTS_ENABLED:
                if proof_file is not None or reference.strip():
                    raise ValidationError(
                        {"proof_file": "In-app payments are disabled."}
                    )
                if payment_intent_token:
                    raise ValidationError(
                        {"payment_intent_token": "In-app payments are disabled."}
                    )
            if tournament_game.fee_amount <= 0 and (
                proof_file is not None or reference.strip()
            ):
                raise ValidationError(
                    {"proof_file": "This registration has no payment due."}
                )
            payment_settings = (
                require_payment_settings(
                    amount=tournament_game.fee_amount,
                    currency=tournament_game.fee_currency,
                )
                if settings.IN_APP_PAYMENTS_ENABLED and tournament_game.fee_amount > 0
                else None
            )
            payment_intent = None
            if payment_intent_token:
                payment_intent = (
                    PaymentIntent.objects.select_for_update()
                    .filter(
                        token=payment_intent_token,
                        tournament_game=tournament_game,
                        registration__isnull=True,
                    )
                    .first()
                )
                if not payment_intent:
                    raise ValidationError(
                        {
                            "payment_intent_token": "Invalid or already used payment session."
                        }
                    )
                if (
                    payment_intent.amount != tournament_game.fee_amount
                    or payment_intent.currency != tournament_game.fee_currency
                ):
                    raise ValidationError(
                        {
                            "payment_intent_token": "The fee has changed. Contact the organizers before making any further payment."
                        }
                    )
            elif (
                submitted_by is None
                and proof_file is not None
                and tournament_game.fee_amount > 0
            ):
                raise ValidationError(
                    {
                        "payment_intent_token": "Load the transfer instructions before transferring and submitting proof."
                    }
                )
            prepared = (
                prepare_payment_image(proof_file) if proof_file is not None else None
            )
            resolved = []
            for member in members:
                school_label = member.institution_label or member.school_snapshot
                institution = None
                if member.institution_id or school_label.strip():
                    try:
                        institution = resolve_institution(
                            institution_id=member.institution_id,
                            institution_label=school_label,
                        )
                    except Institution.DoesNotExist as error:
                        raise ValidationError(
                            {"members": "Select an available institution."}
                        ) from error
                resolved.append((member, institution))
            claims = [
                (
                    gamer_tag_keys(m.gamer_tag_snapshot),
                    m.institution_id,
                    normalize_institution_label(m.school_snapshot),
                )
                for m in RegistrationMember.objects.filter(
                    registration__in=active, tag_released=False
                )
            ]
            other_entries = len(claims)
            for number, (member, institution) in enumerate(resolved, 1):
                tag_keys = gamer_tag_keys(member.gamer_tag_snapshot)
                label = (
                    normalize_institution_label(institution.label)
                    if institution
                    else ""
                )
                clash = next(
                    (
                        position
                        for position, (old_keys, old_id, old_label) in enumerate(claims)
                        if tag_keys & old_keys
                        and (
                            institution is None
                            or (old_id is None and not old_label)
                            or (
                                institution.pk == old_id
                                if old_id is not None
                                else label == old_label
                            )
                        )
                    ),
                    None,
                )
                if clash is not None:
                    problem = (
                        "this gamer tag already has an active registration in this "
                        "division."
                        if clash < other_entries
                        else f'gamer tag "{member.gamer_tag_snapshot.strip()}" is '
                        f"already used by player {clash - other_entries + 1}."
                    )
                    raise ValidationError({"members": f"Player {number}: {problem}"})
                claims.append(
                    (tag_keys, institution.pk if institution else None, label)
                )
            submitted_at = timezone.now()
            if submitted_at >= tournament_game.registration_closes_at:
                raise ValidationError("Registration is not open.")
            registration = Registration.objects.create(
                tournament_game=tournament_game,
                submitted_by=submitted_by,
                submitter_role=submitter_role,
                **contacts,
                team_name=team_name.strip(),
                team_tag=normalized_team_tag.upper(),
                status=Registration.Status.SUBMITTED,
                fee_amount_snapshot=tournament_game.fee_amount,
                fee_currency_snapshot=tournament_game.fee_currency,
                payment_hold_minutes_snapshot=payment_settings.payment_hold_minutes
                if payment_settings
                else None,
                payment_due_at=min(
                    submitted_at
                    + timedelta(minutes=payment_settings.payment_hold_minutes),
                    tournament_game.registration_closes_at,
                )
                if payment_settings
                else None,
            )
            RegistrationMember.objects.bulk_create(
                [
                    RegistrationMember(
                        registration=registration,
                        institution=institution,
                        user=submitted_by
                        if submitter_role == "captain" and member.display_order == 1
                        else None,
                        gamer_tag_snapshot=member.gamer_tag_snapshot.strip(),
                        first_name_snapshot=member.first_name_snapshot.strip(),
                        last_name_snapshot=member.last_name_snapshot.strip(),
                        date_of_birth_snapshot=member.date_of_birth_snapshot,
                        student_id_snapshot=member.student_id_snapshot.strip(),
                        school_snapshot=institution.label if institution else "",
                        is_captain=member.is_captain,
                        roster_role=member.roster_role,
                        display_order=display_order,
                    )
                    for display_order, (member, institution) in enumerate(
                        sorted(
                            resolved,
                            key=lambda pair: (
                                not pair[0].is_captain,
                                pair[0].display_order,
                            ),
                        ),
                        start=1,
                    )
                ]
            )
            if payment_intent:
                participant = (
                    registration.team_tag
                    or registration.members.order_by("display_order")
                    .first()
                    .gamer_tag_snapshot
                )
                payment_intent.transfer_content = render_transfer_content(
                    payment_intent.transfer_content_template,
                    participant,
                    payment_intent.transfer_content_limit,
                )
                payment_intent.registration = registration
                payment_intent.save(update_fields=["registration", "transfer_content"])
            elif settings.IN_APP_PAYMENTS_ENABLED and tournament_game.fee_amount > 0:
                create_payment_intent(
                    tournament_game=tournament_game,
                    registration=registration,
                    payment_settings=payment_settings,
                )
            RegistrationStatusEvent.objects.create(
                registration=registration,
                from_status="",
                to_status=Registration.Status.SUBMITTED,
                actor=submitted_by,
            )
            announce(f"registration:{registration.pk}")
            if payment_settings and client_address:
                # The division lock covers this read and write.
                cache.set(
                    holds_key,
                    [*held_ids, registration.pk],
                    payment_settings.payment_hold_minutes * 60,
                )
            if credential_hash:
                # Keep a savepoint around the durable unique constraint. No file has
                # been persisted yet, and the surrounding transaction owns all rows.
                with transaction.atomic():
                    RegistrationAccess.objects.create(
                        registration=registration,
                        credential_hash=credential_hash,
                        request_digest=request_digest,
                    )
            if prepared is not None:
                if is_expired(registration, now=timezone.now()):
                    raise ValidationError("Payment reservation has expired.")
                attempt = PaymentAttempt(
                    registration=registration,
                    method=PaymentAttempt.Method.MANUAL_PROOF,
                    status=PaymentAttempt.Status.PENDING,
                    amount=tournament_game.fee_amount,
                    currency=tournament_game.fee_currency,
                    proof_file=prepared,
                    reference=reference.strip(),
                )
                attempt.save()
            if origin is not None:
                record_activity(
                    ActivityEvent.Kind.REGISTRATION_SUBMITTED,
                    user=submitted_by,
                    origin=origin,
                    registration_id=registration.pk,
                )
                if attempt is not None:
                    record_activity(
                        ActivityEvent.Kind.PAYMENT_PROOF_UPLOADED,
                        user=submitted_by,
                        origin=origin,
                        registration_id=registration.pk,
                    )
            return registration
    except IntegrityError:
        if attempt is not None and attempt.proof_file and attempt.proof_file._committed:
            attempt.proof_file.delete(save=False)
        # Recover only a collision with a committed credential after the losing
        # transaction has rolled back all its rows. Other integrity errors remain
        # visible. Normal callers are already serialized by the key mutex.
        if credential_hash:
            replay = replay_registration(
                credential_hash=credential_hash,
                request_digest=request_digest,
                submitted_by=submitted_by,
                tournament_game_id=tournament_game_id,
            )
            if replay is not None:
                return replay
        raise
    except Exception:
        if attempt is not None and attempt.proof_file and attempt.proof_file._committed:
            attempt.proof_file.delete(save=False)
        raise


def _validate_roster(
    *,
    tournament_game: TournamentGame,
    team_name: str,
    members: Sequence[RegistrationMemberInput],
) -> None:
    for index, member in enumerate(members, 1):
        if (
            not member.first_name_snapshot.strip()
            or not member.last_name_snapshot.strip()
        ):
            raise ValidationError(
                {"members": f"Player {index}: first and last name are required."}
            )
        if (
            len(member.first_name_snapshot.strip()) > 150
            or len(member.last_name_snapshot.strip()) > 150
        ):
            raise ValidationError(
                {"members": f"Player {index}: names must not exceed 150 characters."}
            )
        if (
            type(member.date_of_birth_snapshot) is not date
            or member.date_of_birth_snapshot > timezone.localdate()
        ):
            raise ValidationError(
                {
                    "members": f"Player {index}: enter a valid date of birth that is not in the future."
                }
            )
        if len(member.student_id_snapshot.strip()) > 128:
            raise ValidationError(
                {
                    "members": f"Player {index}: student ID must not exceed 128 characters."
                }
            )
        if (
            tournament_game.tournament.students_only
            and not member.student_id_snapshot.strip()
        ):
            raise ValidationError(
                {
                    "members": f"Player {index}: student ID is required for student-only tournaments."
                }
            )
        if tournament_game.tournament.students_only and not (
            member.institution_id
            or (member.institution_label and member.institution_label.strip())
            or member.school_snapshot.strip()
        ):
            raise ValidationError(
                {
                    "members": f"Player {index}: school is required for student-only tournaments."
                }
            )
    if any(
        member.roster_role not in RegistrationMember.RosterRole.values
        for member in members
    ):
        raise ValidationError(
            {"members": "Choose a valid roster role for every player."}
        )
    if (
        sum(member.roster_role == "main" for member in members)
        != tournament_game.main_roster_size
    ):
        raise ValidationError(
            {
                "members": f"Exactly {tournament_game.main_roster_size} main players are required."
            }
        )
    if (
        sum(member.roster_role == "substitute" for member in members)
        > tournament_game.substitute_limit
    ):
        raise ValidationError(
            {
                "members": f"At most {tournament_game.substitute_limit} substitutes are allowed."
            }
        )
    if sum(member.is_captain for member in members) != 1:
        raise ValidationError("A registration must have exactly one captain.")
    if bool(team_name.strip()) != tournament_game.is_team:
        raise ValidationError("A team name is required exactly for team games.")
    if any(member.display_order < 1 for member in members):
        raise ValidationError("Roster display order must start at one.")
    if len({member.display_order for member in members}) != len(members):
        raise ValidationError("Roster display order must be unique.")
    if {member.display_order for member in members} != set(range(1, len(members) + 1)):
        raise ValidationError("Roster display order must be contiguous from one.")
    if any(not gamer_tag_keys(member.gamer_tag_snapshot) for member in members):
        raise ValidationError("Every player needs a gamer tag.")
