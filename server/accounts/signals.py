from django.contrib.auth.signals import user_logged_in
from django.db import connections, transaction
from django.dispatch import receiver

STAFF_SESSION_SECONDS = 12 * 60 * 60


@receiver(user_logged_in)
def shorten_staff_session(request, user, **kwargs):
    # Access removed in Authentik only takes effect at the next sign-in.
    if user.is_staff:
        request.session.set_expiry(STAFF_SESSION_SECONDS)


def drop_token_tables(using, **kwargs):
    """Remove what djangorestframework-simplejwt left behind.

    Its tables still reference users, so deleting a user who once had a token would fail.
    Forgetting its migrations lets an older release create the tables again. A migration
    would run only once and miss those, so this runs after every `migrate`.
    """
    with transaction.atomic(using=using), connections[using].cursor() as cursor:
        cursor.execute("DROP TABLE IF EXISTS token_blacklist_blacklistedtoken")
        cursor.execute("DROP TABLE IF EXISTS token_blacklist_outstandingtoken")
        cursor.execute("DELETE FROM django_migrations WHERE app = 'token_blacklist'")
