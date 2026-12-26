import unicodedata

from allauth.account.authentication import get_authentication_records
from allauth.account.utils import get_next_redirect_url
from allauth.socialaccount.adapter import get_adapter
from allauth.socialaccount.providers.openid_connect.views import login as oidc_login
from allauth.socialaccount.providers.openid_connect.views import logout as oidc_logout
from django.conf import settings
from django.contrib import admin
from django.contrib.auth import logout
from django.db.models import Q, TextField
from django.db.models.functions import Cast
from django.http import HttpResponse
from django.shortcuts import redirect
from django.views.decorators.csrf import ensure_csrf_cookie
from django.views.decorators.http import require_POST
from requests import RequestException
from rest_framework import generics
from rest_framework.exceptions import NotAuthenticated
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle

from config.http import PrivateResponseMixin

from .authentication import SESSION_USER_HEADER
from .models import Institution
from .serializers import CurrentUserSerializer, InstitutionSerializer


def authentik_login(request, provider_id):
    try:
        return oidc_login(request, provider_id)
    except RequestException as error:
        # allauth handles this in the callback but not here, where it would be a 500.
        state = {
            key: request.POST.get(key) or request.GET.get(key)
            for key in ("next", "process")
        }
        get_adapter().on_authentication_error(
            request, None, exception=error, extra_context={"state": state}
        )
        raise


@ensure_csrf_cookie
def csrf_cookie(request):
    """Give the website the token it needs to start signing in."""
    return HttpResponse(status=204)


def _authentik_logout(request):
    """Continue to Authentik, whose own session could sign the next person in."""
    for record in get_authentication_records(request, request.user):
        if record["method"] == "socialaccount":
            try:
                return oidc_logout(request, record["provider"])
            except RequestException:
                # Authentik is down. The caller still ends the session here.
                return None
    return None


@require_POST
def website_logout(request):
    next_url = get_next_redirect_url(request) or settings.WEBSITE_URL
    response = _authentik_logout(request)
    if response is None:
        logout(request)
        response = redirect(next_url)
    return response


def admin_logout(request):
    if request.method == "POST" and (response := _authentik_logout(request)):
        return response
    return admin.site.logout(request)


class InstitutionSearchThrottle(SimpleRateThrottle):
    scope = "institution-search"
    rate = "120/minute"

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


class InstitutionSearchView(generics.ListAPIView):
    serializer_class = InstitutionSerializer
    permission_classes = [AllowAny]
    throttle_classes = [InstitutionSearchThrottle]

    def get_queryset(self):
        query = unicodedata.normalize(
            "NFC", self.request.query_params.get("q", "").strip()
        )
        return (
            Institution.objects.filter(review_status=Institution.ReviewStatus.VERIFIED)
            .alias(
                alias_text=Cast("aliases", TextField()),
                domain_text=Cast("domains", TextField()),
            )
            .filter(
                Q(label__unaccent__icontains=query)
                | Q(code__icontains=query)
                | Q(short_name__unaccent__icontains=query)
                | Q(english_name__icontains=query)
                | Q(location__unaccent__icontains=query)
                | Q(alias_text__unaccent__icontains=query)
                | Q(domain_text__icontains=query)
            )
            .order_by("label")[:20]
        )


class CurrentUserView(PrivateResponseMixin, generics.RetrieveUpdateAPIView):
    serializer_class = CurrentUserSerializer
    permission_classes = [IsAuthenticated]

    def get_object(self):
        return self.request.user

    def handle_exception(self, exc):
        # "Nobody" is a normal answer to "who is signed in?". As a 401 on every page
        # load, it would make SWAG's fail2ban ban signed-out visitors.
        if (
            isinstance(exc, NotAuthenticated)
            and self.request.method == "GET"
            and self.request.headers.get(SESSION_USER_HEADER) == "any"
        ):
            return Response(status=204)
        return super().handle_exception(exc)
