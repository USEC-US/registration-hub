from django.urls import include, path

from .views import (
    CurrentUserView,
    InstitutionSearchView,
    authentik_login,
    csrf_cookie,
    website_logout,
)

urlpatterns = [
    path("institutions/", InstitutionSearchView.as_view(), name="institution-search"),
    path("auth/csrf/", csrf_cookie, name="csrf-cookie"),
    path("auth/session/logout/", website_logout, name="website-logout"),
    path("auth/oidc/<str:provider_id>/login/", authentik_login),
    path(
        "auth/",
        include("allauth.socialaccount.providers.openid_connect.urls"),
    ),
    path("account/me/", CurrentUserView.as_view(), name="account-me"),
]
