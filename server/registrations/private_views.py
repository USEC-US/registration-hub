"""Saved guest access and owner session routes. Credentials never authorize listing."""

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import Http404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.throttling import SimpleRateThrottle
from rest_framework.views import APIView

from activity.services import request_origin
from config.http import PrivateResponseMixin
from config.turnstile import require_turnstile

from .access import resolve_registration_access
from .payment_sessions import build_payment_session
from .permissions import resolve_private_registration
from .serializers import (
    PrivatePaymentProofSerializer,
    RegistrationPaymentSessionSerializer,
)
from .services import submit_payment_attempt


class PrivateRegistrationThrottle(SimpleRateThrottle):
    scope = "private-registration"
    rate = "1200/hour"

    def get_cache_key(self, request, view):
        ident = (
            f"user:{request.user.pk}"
            if request.user and request.user.is_authenticated
            else self.get_ident(request)
        )
        return self.cache_format % {
            "scope": self.scope,
            "ident": ident,
        }


class PrivateProofThrottle(PrivateRegistrationThrottle):
    scope = "private-payment-proof"
    rate = "300/hour"


@extend_schema(
    parameters=[
        OpenApiParameter(
            name="X-Registration-Access",
            location=OpenApiParameter.HEADER,
            type=str,
            description="Exactly 64 lowercase hexadecimal characters. Required for resume or guest access; scoped owner routes also accept the owner's session.",
        )
    ]
)
class PrivateRegistrationView(PrivateResponseMixin, APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PrivateRegistrationThrottle]

    def handle_exception(self, exc):
        if isinstance(exc, DjangoValidationError):
            exc = ValidationError(
                exc.message_dict if hasattr(exc, "message_dict") else exc.messages
            )
        return super().handle_exception(exc)


class RegistrationResumeView(PrivateRegistrationView):
    @extend_schema(request=None, responses=RegistrationPaymentSessionSerializer)
    def post(self, request):
        try:
            access = resolve_registration_access(
                request.headers.get("X-Registration-Access")
            )
        except DjangoValidationError as error:
            raise Http404("Saved registration not found.") from error
        registration = access.registration
        if (
            registration.submitted_by_id is not None
            and not registration.submitted_by.is_active
        ):
            raise Http404("Saved registration not found.")
        return Response(build_payment_session(registration))


class RegistrationPaymentSessionView(PrivateRegistrationView):
    @extend_schema(request=None, responses=RegistrationPaymentSessionSerializer)
    def post(self, request, pk):
        registration, _ = resolve_private_registration(request, pk)
        return Response(build_payment_session(registration))


class RegistrationPaymentProofView(PrivateRegistrationView):
    throttle_classes = [PrivateProofThrottle]

    @extend_schema(
        request=PrivatePaymentProofSerializer,
        responses=RegistrationPaymentSessionSerializer,
    )
    def post(self, request, pk):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            raise Http404("In-app payments are disabled.")
        registration, access = resolve_private_registration(request, pk)
        token = (
            request.data.get("turnstile_token", "")
            if hasattr(request.data, "get")
            else ""
        )
        require_turnstile(
            request,
            token=token if isinstance(token, str) else "",
            expected_action="payment-proof-submit",
        )
        serializer = PrivatePaymentProofSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.validated_data.pop("turnstile_token", None)
        submit_payment_attempt(
            actor=request.user,
            registration_id=registration.pk,
            registration_access=access,
            amount=registration.fee_amount_snapshot,
            currency=registration.fee_currency_snapshot,
            origin=request_origin(request),
            **serializer.validated_data,
        )
        registration.refresh_from_db()
        return Response(build_payment_session(registration))
