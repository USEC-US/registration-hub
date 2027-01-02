import json
import logging
import re
from dataclasses import dataclass
from datetime import timedelta
from ipaddress import ip_address

from django.db import transaction

from .models import ActivityEvent

logger = logging.getLogger("activity")
# Errors on this logger are also posted to Discord.
error_logger = logging.getLogger("django.request")

# The law asks for at least 12 months. Loki keeps its copy just as long.
RETENTION = timedelta(days=400)

_RAY_ID = re.compile(r"[0-9a-f]{1,32}")


@dataclass(frozen=True)
class RequestOrigin:
    ip: str | None = None
    ray_id: str = ""


def clean_ip(text: str) -> str | None:
    """The address in the form it is stored in, or None when unusable."""
    try:
        address = ip_address(text)
    except ValueError:
        return None
    # PostgreSQL does not accept a zone, as in fe80::1%eth0.
    if getattr(address, "scope_id", None):
        return None
    return str(getattr(address, "ipv4_mapped", None) or address)


def clean_ray_id(text: str) -> str:
    # Cloudflare sends "<ray id>-<data center>", but its logs have only the ray id.
    ray_id = text.partition("-")[0]
    return ray_id if _RAY_ID.fullmatch(ray_id) else ""


def request_origin(request) -> RequestOrigin:
    return RequestOrigin(
        clean_ip(request.META.get("REMOTE_ADDR", "")),
        clean_ray_id(request.headers.get("Cf-Ray", "")),
    )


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


def fill_source_ports(ports: dict[str, int]) -> int:
    """Add the ports Cloudflare reported, by ray id. Returns the number of events."""
    known = {
        ray_id: port for ray_id, port in ports.items() if _RAY_ID.fullmatch(ray_id)
    }
    missing = ActivityEvent.objects.filter(source_port=None)
    filled = 0
    with transaction.atomic():
        for ray_id in set(
            missing.filter(ray_id__in=known).values_list("ray_id", flat=True)
        ):
            filled += missing.filter(ray_id=ray_id).update(source_port=known[ray_id])
            line = json.dumps(
                {
                    "activity": "source_port",
                    "ray_id": ray_id,
                    "source_port": known[ray_id],
                }
            )
            transaction.on_commit(lambda line=line: logger.info(line))
    return filled
