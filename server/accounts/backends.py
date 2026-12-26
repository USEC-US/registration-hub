"""Password sign-in with limits on failed attempts. Only Django Admin offers it."""

from contextlib import suppress
from hashlib import sha256

from django.contrib.auth import get_user_model
from django.contrib.auth.backends import ModelBackend
from django.core.cache import cache
from django.core.exceptions import ValidationError

FAILURE_WINDOW = 15 * 60
FAILURES_PER_ADDRESS = 100
# Kept well below the account limit, so one attacker cannot lock the owner out.
FAILURES_PER_ACCOUNT_AND_ADDRESS = 10
FAILURES_PER_ACCOUNT = 50


class RateLimitedModelBackend(ModelBackend):
    def authenticate(self, request, username=None, password=None, **kwargs):
        user_model = get_user_model()
        email = username or kwargs.get(user_model.USERNAME_FIELD)
        if request is None or not email or password is None:
            return super().authenticate(request, username, password, **kwargs)

        address = request.META.get("REMOTE_ADDR", "")
        account = sha256(user_model.objects.normalize_email(email).encode()).hexdigest()
        counted = []
        # Counted before the password check, so parallel guesses cannot slip past.
        # A refused attempt stops here and never reaches the account-wide count.
        for key, limit in (
            (f"sign-in:address:{address}", FAILURES_PER_ADDRESS),
            (f"sign-in:both:{address}:{account}", FAILURES_PER_ACCOUNT_AND_ADDRESS),
            (f"sign-in:account:{account}", FAILURES_PER_ACCOUNT),
        ):
            cache.add(key, 0, FAILURE_WINDOW)
            if cache.incr(key) > limit:
                raise ValidationError(
                    "Too many failed sign-in attempts. Try again in 15 minutes.",
                    code="too_many_attempts",
                )
            counted.append(key)

        user = super().authenticate(request, username, password, **kwargs)
        if user is not None:
            for key in counted:
                # The window may have ended during the password check.
                with suppress(ValueError):
                    cache.decr(key)
        return user
