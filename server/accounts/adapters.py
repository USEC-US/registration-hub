"""Rules for signing in with Authentik."""

import logging
from urllib.parse import urlencode, urlsplit

from allauth.account.utils import filter_users_by_email, user_field
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount
from allauth.socialaccount.providers.base import AuthError, AuthProcess
from allauth.usersessions.adapter import DefaultUserSessionsAdapter
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.models import Group
from django.shortcuts import redirect
from django.urls import reverse

from activity.models import ActivityEvent
from activity.services import try_record_activity

logger = logging.getLogger(__name__)

AUTHENTIK_ORGANIZER_GROUP = "USEC Organizers"


# The website translates these codes in web/src/routes/auth/sign-in/+page.svelte.
ERRORS = {
    "cancelled": "Sign-in was cancelled.",
    "failed": "Could not sign in with your USEC account. Try again.",
    "disabled": "This account is disabled.",
    "no_email": "Your USEC account has no email address.",
    "email_taken": (
        "An account here already uses your email address. Sign in with its "
        "password, then choose Connect USEC account."
    ),
}


def _refuse(request, error, next_url):
    """Go back to the sign-in page the person came from, with the reason."""
    target = urlsplit(next_url or "")
    if target.path.startswith("/admin/"):
        _refuse_in_admin(request, ERRORS[error])
    locale = "/en" if target.path.startswith("/en/") else ""
    query = {"error": error}
    if target.path:
        query["redirect"] = target._replace(scheme="", netloc="").geturl()
    raise ImmediateHttpResponse(
        redirect(f"{settings.WEBSITE_URL}{locale}/auth/sign-in?{urlencode(query)}")
    )


def _refuse_in_admin(request, message):
    messages.error(request, message)
    raise ImmediateHttpResponse(redirect("admin:login"))


def _sync_organizer(user, sociallogin):
    """Match organizer access to Authentik. Superusers are managed only in Django."""
    if user.is_superuser:
        return
    claims = sociallogin.account.get_provider_account().get_user_data() or {}
    is_organizer = AUTHENTIK_ORGANIZER_GROUP in (claims.get("groups") or [])
    if user.is_staff != is_organizer:
        user.is_staff = is_organizer
        user.save(update_fields=("is_staff",))
    organizers, _ = Group.objects.get_or_create(name="Organizers")
    if is_organizer:
        user.groups.add(organizers)
    else:
        user.groups.remove(organizers)


def _split_name(data):
    """Return the first and last name.

    Authentik has one name field and sends all of it as the given name. Split it in
    Vietnamese order, where the family name comes first.
    """
    if data.get("last_name"):
        return data.get("first_name") or "", data["last_name"]
    words = (data.get("name") or data.get("first_name") or "").split()
    return " ".join(words[1:] or words), words[0] if len(words) > 1 else ""


def _sync_name(user, sociallogin):
    """Authentik owns names, but allauth only copies them at the first sign-in."""
    account = sociallogin.account
    data = account.get_provider().extract_common_fields(account.extra_data)
    first_name, last_name = _split_name(data)
    if not (first_name or last_name):
        return
    user_field(user, "first_name", first_name)
    user_field(user, "last_name", last_name)
    user.save(update_fields=("first_name", "last_name"))


class AuthentikAdapter(DefaultSocialAccountAdapter):
    def populate_user(self, request, sociallogin, data):
        first_name, last_name = _split_name(data)
        data = {**data, "first_name": first_name, "last_name": last_name}
        return super().populate_user(request, sociallogin, data)

    def pre_social_login(self, request, sociallogin):
        process = sociallogin.state.get("process")
        if process == AuthProcess.CONNECT:
            # Being signed in here proves who owns the local account.
            self._check_connect(request, sociallogin)
            return
        next_url = sociallogin.state.get("next")
        if process != AuthProcess.LOGIN:
            _refuse(request, "failed", next_url)
        user = sociallogin.user
        if sociallogin.is_existing:
            if not user.is_active:
                _refuse(request, "disabled", next_url)
            _sync_name(user, sociallogin)
            _sync_organizer(user, sociallogin)
        elif not user.email:
            _refuse(request, "no_email", next_url)
        elif filter_users_by_email(user.email):
            # Never link by email: it would hand over the existing account.
            _refuse(request, "email_taken", next_url)

    def _check_connect(self, request, sociallogin):
        if not request.user.is_authenticated:
            _refuse_in_admin(request, "Sign in with your password first.")
        connected = SocialAccount.objects.filter(user=request.user)
        if connected.exclude(uid=sociallogin.account.uid).exists():
            _refuse_in_admin(
                request, "This account is already connected to a USEC account."
            )

    def get_connect_redirect_url(self, request, socialaccount):
        return reverse("admin:index")

    def save_user(self, request, sociallogin, form=None):
        user = super().save_user(request, sociallogin, form)
        _sync_organizer(user, sociallogin)
        return user

    def on_authentication_error(
        self, request, provider, error=None, exception=None, extra_context=None
    ):
        state = (extra_context or {}).get("state") or {}
        next_url = state.get("next")
        if state.get("process") == AuthProcess.CONNECT:
            next_url = reverse("admin:index")
        if error == AuthError.CANCELLED:
            _refuse(request, "cancelled", next_url)
        logger.warning("Authentik sign-in failed: %s", exception or error)
        _refuse(request, "failed", next_url)


class SessionsAdapter(DefaultUserSessionsAdapter):
    """Used when Authentik ends sessions."""

    def end_sessions(self, sessions):
        sessions = list(sessions)
        for session in sessions:
            # allauth keeps its row after a normal logout, which is already recorded.
            if session.exists():
                # The request comes from Authentik, so its address is not the user's.
                try_record_activity(ActivityEvent.Kind.SESSION_ENDED, user=session.user)
        super().end_sessions(sessions)
