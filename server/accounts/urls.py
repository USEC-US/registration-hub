from django.urls import include, path

from .views import (
    AccountLogoutView,
    AccountRegistrationView,
    CurrentUserView,
    InstitutionSearchView,
    PrivateTokenRefreshView,
    TurnstileProtectedTokenObtainPairView,
    authentik_login,
    csrf_cookie,
    website_logout,
)

urlpatterns = [
    path("institutions/", InstitutionSearchView.as_view(), name="institution-search"),
    path("auth/register/", AccountRegistrationView.as_view(), name="account-register"),
    path(
        "auth/token/",
        TurnstileProtectedTokenObtainPairView.as_view(),
        name="token-obtain-pair",
    ),
    path(
        "auth/token/refresh/", PrivateTokenRefreshView.as_view(), name="token-refresh"
    ),
    path("auth/logout/", AccountLogoutView.as_view(), name="account-logout"),
    path("auth/csrf/", csrf_cookie, name="csrf-cookie"),
    path("auth/session/logout/", website_logout, name="website-logout"),
    path("auth/oidc/<str:provider_id>/login/", authentik_login),
    path(
        "auth/",
        include("allauth.socialaccount.providers.openid_connect.urls"),
    ),
    path("account/me/", CurrentUserView.as_view(), name="account-me"),
]
