from django.contrib.auth.signals import user_logged_in
from django.dispatch import receiver

STAFF_SESSION_SECONDS = 12 * 60 * 60


@receiver(user_logged_in)
def shorten_staff_session(request, user, **kwargs):
    # Access removed in Authentik only takes effect at the next sign-in.
    if user.is_staff:
        request.session.set_expiry(STAFF_SESSION_SECONDS)
