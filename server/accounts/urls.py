from django.urls import path

from .views import (
    AccountLogoutView,
    AccountRegistrationView,
    CurrentUserView,
    InstitutionSearchView,
    PrivateTokenRefreshView,
    TurnstileProtectedTokenObtainPairView,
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
    path("account/me/", CurrentUserView.as_view(), name="account-me"),
]
