"""Unfold sidebar: organizer jobs first, rarely touched records out of the way."""

from collections.abc import Callable

from django.contrib import admin
from django.contrib.auth.models import Group
from django.http import HttpRequest
from django.urls import reverse
from django.utils.http import urlencode

from accounts.models import Institution, User
from activity.models import ActivityEvent
from competitions.models import Competition
from registrations.models import (
    Bank,
    PaymentAttempt,
    PaymentIntent,
    PaymentSettings,
    Registration,
)
from tournaments.models import Game, Tournament

REGISTRATIONS_TO_REVIEW_QUERY = {"review": "waiting"}


def can_view(model) -> Callable[[HttpRequest], bool]:
    def check(request: HttpRequest) -> bool:
        model_admin = admin.site.get_model_admin(model)
        return model_admin.has_module_permission(
            request
        ) and model_admin.has_view_permission(request)

    return check


def is_superuser(request: HttpRequest) -> bool:
    return request.user.is_active and request.user.is_superuser


def registrations_badge(request: HttpRequest) -> int | None:
    count = Registration.objects.filter(
        status__in=Registration.review_statuses()
    ).count()
    return count or None


def _changelist(model, query: dict | None = None) -> str:
    url = reverse(f"admin:{model._meta.app_label}_{model._meta.model_name}_changelist")
    return f"{url}?{urlencode(query)}" if query else url


def _item(title: str, icon: str, model, *, query=None, permission=None, **extra):
    return {
        "title": title,
        "icon": icon,
        "link": _changelist(model, query),
        "permission": permission or can_view(model),
        **extra,
    }


def sidebar_navigation(request: HttpRequest) -> list[dict]:
    return [
        {
            "title": "Events",
            "items": [
                _item("Tournaments", "emoji_events", Tournament),
                _item(
                    "Registrations",
                    "how_to_reg",
                    Registration,
                    query=REGISTRATIONS_TO_REVIEW_QUERY,
                    badge="config.admin_navigation.registrations_badge",
                ),
                _item("Competitions", "account_tree", Competition),
            ],
        },
        {
            "title": "Settings",
            "items": [
                _item("Payments", "payments", PaymentSettings),
                _item("Games", "sports_esports", Game),
                _item("Banks", "account_balance", Bank),
            ],
        },
        {
            "title": "Records",
            "collapsible": True,
            "items": [
                _item("Payment attempts", "receipt_long", PaymentAttempt),
                _item("Payment intents", "request_quote", PaymentIntent),
                _item("Institutions", "school", Institution),
            ],
        },
        {
            "title": "Access",
            "collapsible": True,
            "items": [
                _item("Users", "person", User, permission=is_superuser),
                _item("Groups", "group", Group, permission=is_superuser),
                _item(
                    "Activity log", "history", ActivityEvent, permission=is_superuser
                ),
            ],
        },
    ]
