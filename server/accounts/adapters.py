"""Rules for signing in with Authentik."""

import logging

from allauth.account.utils import filter_users_by_email
from allauth.core.exceptions import ImmediateHttpResponse
from allauth.socialaccount.adapter import DefaultSocialAccountAdapter
from allauth.socialaccount.models import SocialAccount
from allauth.socialaccount.providers.base import AuthError, AuthProcess
from django.contrib import messages
from django.contrib.auth.models import Group
from django.shortcuts import redirect
from django.urls import reverse

logger = logging.getLogger(__name__)

AUTHENTIK_ORGANIZER_GROUP = "USEC Organizers"


def _refuse(request, message):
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


class AuthentikAdapter(DefaultSocialAccountAdapter):
    def populate_user(self, request, sociallogin, data):
        # Authentik has one name field and sends all of it as the given name.
        # Split it in Vietnamese order, where the family name comes first.
        if not data.get("last_name"):
            words = (data.get("name") or data.get("first_name") or "").split()
            data = {
                **data,
                "first_name": " ".join(words[1:] or words),
                "last_name": words[0] if len(words) > 1 else "",
            }
        return super().populate_user(request, sociallogin, data)

    def pre_social_login(self, request, sociallogin):
        process = sociallogin.state.get("process")
        if process == AuthProcess.CONNECT:
            # Being signed in here proves who owns the local account.
            self._check_connect(request, sociallogin)
            return
        if process != AuthProcess.LOGIN:
            _refuse(request, "Could not sign in with your USEC account. Try again.")
        user = sociallogin.user
        if sociallogin.is_existing:
            if not user.is_active:
                _refuse(request, "This account is disabled.")
            _sync_organizer(user, sociallogin)
        elif not user.email:
            _refuse(request, "Your USEC account has no email address.")
        elif filter_users_by_email(user.email):
            # Never link by email: it would hand over the existing account.
            _refuse(
                request,
                "An account here already uses your email address. Sign in with its "
                "password, then choose Connect USEC account.",
            )

    def _check_connect(self, request, sociallogin):
        if not request.user.is_authenticated:
            _refuse(request, "Sign in with your password first.")
        connected = SocialAccount.objects.filter(user=request.user)
        if connected.exclude(uid=sociallogin.account.uid).exists():
            _refuse(request, "This account is already connected to a USEC account.")

    def get_connect_redirect_url(self, request, socialaccount):
        return reverse("admin:index")

    def save_user(self, request, sociallogin, form=None):
        user = super().save_user(request, sociallogin, form)
        _sync_organizer(user, sociallogin)
        return user

    def on_authentication_error(
        self, request, provider, error=None, exception=None, extra_context=None
    ):
        if error == AuthError.CANCELLED:
            _refuse(request, "Sign-in was cancelled.")
        logger.warning("Authentik sign-in failed: %s", exception or error)
        _refuse(request, "Could not sign in with your USEC account. Try again.")
