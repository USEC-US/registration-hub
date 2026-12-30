import json
import logging
import re
from dataclasses import dataclass
from ipaddress import ip_address

from django.db import transaction

from .models import ActivityEvent

logger = logging.getLogger("activity")
# Errors on this logger are also posted to Discord.
error_logger = logging.getLogger("django.request")

_RAY_ID = re.compile(r"[0-9a-f]{1,32}")


@dataclass(frozen=True)
class RequestOrigin:
    ip: str | None = None
    ray_id: str = ""


def request_origin(request) -> RequestOrigin:
    address = request.META.get("REMOTE_ADDR", "")
    try:
        ip_address(address)
    except ValueError:
        address = None
    else:
        # PostgreSQL does not accept a zone, as in fe80::1%eth0.
        address = None if "%" in address else address
    # Cloudflare sends "<ray id>-<data center>", but its logs have only the ray id.
    ray_id = request.headers.get("Cf-Ray", "").partition("-")[0]
    return RequestOrigin(address, ray_id if _RAY_ID.fullmatch(ray_id) else "")


def record_activity(
    kind: str,
    *,
    user=None,
    origin: RequestOrigin = RequestOrigin(),
    registration_id: int | None = None,
) -> ActivityEvent:
    """Save an event, and print it once the transaction commits.

    The printed copy goes to Loki. Never add contact details or credentials to it.
    """
    event = ActivityEvent.objects.create(
        kind=kind,
        user_id=getattr(user, "pk", None),
        email=getattr(user, "email", ""),
        registration_id=registration_id,
        ip=origin.ip,
        ray_id=origin.ray_id,
    )
    line = json.dumps(
        {
            "activity": str(kind),
            "id": event.pk,
            "at": event.at.isoformat(),
            "user_id": event.user_id,
            "email": event.email,
            "ip": event.ip,
            "ray_id": event.ray_id,
            "registration_id": event.registration_id,
        }
    )
    transaction.on_commit(lambda: logger.info(line))
    return event


def try_record_activity(kind: str, *, user, origin: RequestOrigin = RequestOrigin()):
    """For sign-ins and sign-outs, which must work even when recording fails."""
    try:
        with transaction.atomic():
            record_activity(kind, user=user, origin=origin)
    except Exception:
        error_logger.exception("Activity log write failed")
