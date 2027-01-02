from django.contrib.auth.signals import user_logged_in, user_logged_out
from django.dispatch import receiver

from .models import ActivityEvent
from .services import request_origin, try_record_activity


@receiver(user_logged_in)
def record_login(request, user, **kwargs):
    try_record_activity(
        ActivityEvent.Kind.LOGIN, user=user, origin=request_origin(request)
    )


@receiver(user_logged_out)
def record_logout(request, user, **kwargs):
    # Signing out twice sends the signal again, without a user.
    if user is not None:
        try_record_activity(
            ActivityEvent.Kind.LOGOUT, user=user, origin=request_origin(request)
        )
