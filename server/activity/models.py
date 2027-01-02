from django.db import models
from django.utils import timezone


class ActivityEvent(models.Model):
    """Who did what, when and from where. See docs/deployment/logging.md."""

    class Kind(models.TextChoices):
        LOGIN = "login", "Login"
        LOGOUT = "logout", "Logout"
        SESSION_ENDED = "session_ended", "Session ended by Authentik"
        REGISTRATION_SUBMITTED = "registration_submitted", "Registration submitted"
        PAYMENT_PROOF_UPLOADED = "payment_proof_uploaded", "Payment proof uploaded"

    at = models.DateTimeField("time", default=timezone.now, db_index=True)
    kind = models.CharField(max_length=30, choices=Kind.choices)
    # Copies instead of foreign keys, so the record outlives what it is about.
    user_id = models.BigIntegerField(null=True, blank=True)
    email = models.CharField(max_length=254, blank=True)
    registration_id = models.BigIntegerField(null=True, blank=True, db_index=True)
    ip = models.GenericIPAddressField("IP", null=True, blank=True, unpack_ipv4=True)
    # Cloudflare delivers it a few minutes later, matched by ray id.
    source_port = models.PositiveIntegerField(null=True, blank=True)
    ray_id = models.CharField(max_length=32, blank=True, db_index=True)

    class Meta:
        ordering = ("-at", "-pk")
        verbose_name_plural = "activity log"

    def __str__(self) -> str:
        return f"{self.get_kind_display()} at {self.at:%Y-%m-%d %H:%M:%S}"
