import hashlib
import json

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from django.http import FileResponse, Http404
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status, viewsets
from rest_framework.authentication import SessionAuthentication
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError as DRFValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.throttling import BaseThrottle, SimpleRateThrottle
from rest_framework.views import APIView

from activity.services import request_origin
from config.turnstile import require_turnstile

from .access import hash_credential, replay_registration, submission_digest
from .models import PaymentAttempt, Registration
from .payments import (
    LegacyPaymentSessionError,
    create_payment_intent,
    reserve_payment_reference,
)
from .permissions import IsRegistrationSubmitter
from .private_views import PrivateProofThrottle, PrivateResponseMixin
from .reservations import is_expired, lock_registration
from .serializers import (
    PaymentAttemptReceiptSerializer,
    PaymentAttemptSubmissionSerializer,
    PaymentCodeReadSerializer,
    PaymentInstructionsReadSerializer,
    PaymentReferenceReadSerializer,
    PaymentReferenceRequestSerializer,
    RegistrationReadSerializer,
    RegistrationSubmissionSerializer,
)
from .services import submit_payment_attempt, submit_registration


@extend_schema(exclude=True)
class PaymentProofView(PrivateResponseMixin, APIView):
    authentication_classes = [SessionAuthentication]
    permission_classes = [IsAuthenticated]

    def get(self, request, path):
        attempts = PaymentAttempt.objects.all()
        user = request.user
        organizer = user.is_active and (
            user.is_superuser
            or (
                user.is_staff
                and user.groups.filter(name="Organizers").exists()
                and user.has_perm("registrations.view_paymentattempt")
            )
        )
        if not organizer:
            attempts = attempts.filter(registration__submitted_by=user)
        attempt = get_object_or_404(attempts, proof_file=f"payment-proofs/{path}")
        try:
            proof = attempt.proof_file.open("rb")
        except FileNotFoundError as error:
            raise Http404 from error
        header = proof.read(12)
        proof.seek(0)
        if header.startswith(b"\xff\xd8\xff"):
            content_type = "image/jpeg"
        elif header.startswith(b"\x89PNG\r\n\x1a\n"):
            content_type = "image/png"
        elif header[:4] == b"RIFF" and header[8:12] == b"WEBP":
            content_type = "image/webp"
        else:
            content_type = None
        response = FileResponse(
            proof,
            as_attachment=content_type is None,
            content_type=content_type or "application/octet-stream",
        )
        response["Cache-Control"] = "private, no-store"
        response["X-Content-Type-Options"] = "nosniff"
        response["Content-Security-Policy"] = "default-src 'none'; sandbox"
        return response


class UserRegistrationSubmitThrottle(SimpleRateThrottle):
    scope = "registration-submit-user"
    rate = "30/hour"

    def get_cache_key(self, request, view):
        if not request.user or not request.user.is_authenticated:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": f"user:{request.user.pk}",
        }


class GuestRegistrationSubmitThrottle(SimpleRateThrottle):
    scope = "registration-submit-guest"
    rate = "600/hour"

    def get_cache_key(self, request, view):
        if request.user and request.user.is_authenticated:
            return None
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


def _as_drf_validation_error(error: DjangoValidationError) -> DRFValidationError:
    if hasattr(error, "error_dict"):
        return DRFValidationError(error.message_dict)
    return DRFValidationError(error.messages)


class RegistrationViewSet(PrivateResponseMixin, viewsets.ReadOnlyModelViewSet):
    permission_classes = [IsAuthenticated, IsRegistrationSubmitter]
    serializer_class = RegistrationReadSerializer
    queryset = Registration.objects.none()

    def get_queryset(self):
        return (
            Registration.objects.filter(
                submitted_by=self.request.user,
                tournament_game__tournament__is_published=True,
            )
            .select_related(
                "tournament_game__tournament", "tournament_game__game", "payment_intent"
            )
            .prefetch_related("members", "status_events", "payment_attempts")
        )

    @extend_schema(
        request=RegistrationSubmissionSerializer,
        responses={200: RegistrationReadSerializer, 201: RegistrationReadSerializer},
        parameters=[
            OpenApiParameter(
                name="X-Registration-Access",
                location=OpenApiParameter.HEADER,
                type=str,
                required=False,
                description="64 lowercase hexadecimal characters. Saved access and idempotency key.",
            )
        ],
    )
    @action(
        detail=False,
        methods=["post"],
        url_path="submit",
        permission_classes=[AllowAny],
        throttle_classes=[
            UserRegistrationSubmitThrottle,
            GuestRegistrationSubmitThrottle,
        ],
    )
    def submit(self, request):
        payload = request.data
        proof_file = None
        reference = ""
        if request.content_type.startswith("multipart/"):
            unknown = set(request.data) - {"payload", "proof_file", "reference"}
            if unknown:
                raise DRFValidationError(
                    {field: "This field is not allowed." for field in unknown}
                )
            try:
                payload = json.loads(request.data.get("payload", ""))
            except (TypeError, ValueError) as error:
                raise DRFValidationError(
                    {"payload": "Provide valid registration JSON."}
                ) from error
            proof_file = request.FILES.get("proof_file")
            reference = request.data.get("reference", "")
            if not isinstance(reference, str) or len(reference) > 128:
                raise DRFValidationError(
                    {"reference": "Maximum length is 128 characters."}
                )
        if not settings.IN_APP_PAYMENTS_ENABLED and (
            proof_file is not None or reference.strip()
        ):
            raise DRFValidationError({"proof_file": "In-app payments are disabled."})
        token = payload.get("turnstile_token", "") if hasattr(payload, "get") else ""
        require_turnstile(
            request,
            token=token if isinstance(token, str) else "",
            expected_action="registration-submit",
        )
        actor = request.user if request.user.is_authenticated else None
        credential = request.headers.get("X-Registration-Access")
        digest = None
        if credential is not None:
            try:
                credential_hash = hash_credential(credential)
            except DjangoValidationError as error:
                raise _as_drf_validation_error(error) from error
            if not isinstance(payload, dict):
                raise DRFValidationError({"payload": "Provide a registration object."})
            digest_payload = dict(payload)
            if proof_file is not None:
                file_hash = hashlib.sha256()
                for chunk in proof_file.chunks():
                    file_hash.update(chunk)
                proof_file.seek(0)
                digest_payload["initial_proof_digest"] = file_hash.hexdigest()
            digest_payload["initial_reference"] = reference.strip()
            try:
                digest = submission_digest(digest_payload)
            except (TypeError, ValueError, AttributeError) as error:
                raise DRFValidationError(
                    {"payload": "Provide valid registration data."}
                ) from error
            replay = replay_registration(
                credential_hash=credential_hash,
                request_digest=digest,
                submitted_by=actor,
                tournament_game_id=payload.get("tournament_game"),
            )
            if replay is not None:
                return Response(
                    RegistrationReadSerializer(
                        replay, context=self.get_serializer_context()
                    ).data
                )
        serializer = RegistrationSubmissionSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        try:
            registration = submit_registration(
                submitted_by=actor,
                access_credential=credential,
                request_digest=digest,
                proof_file=proof_file,
                reference=reference,
                client_address=BaseThrottle().get_ident(request),
                origin=request_origin(request),
                **{
                    key: value
                    for key, value in serializer.validated_data.items()
                    if key
                    not in {
                        "tournament_game",
                        "team_name",
                        "members",
                        "turnstile_token",
                    }
                },
                tournament_game_id=serializer.validated_data["tournament_game"].pk,
                team_name=serializer.validated_data["team_name"],
                members=serializer.to_member_inputs(),
            )
        except DjangoValidationError as error:
            raise _as_drf_validation_error(error) from error
        return Response(
            RegistrationReadSerializer(
                registration, context=self.get_serializer_context()
            ).data,
            status=status.HTTP_200_OK
            if getattr(registration, "_submission_replayed", False)
            else status.HTTP_201_CREATED,
        )

    @extend_schema(request=None, responses=PaymentCodeReadSerializer)
    @action(detail=True, methods=["post"], url_path="payment-reference")
    def payment_reference(self, request, pk=None):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            raise Http404("In-app payments are disabled.")
        registration = self.get_object()
        with transaction.atomic():
            registration = lock_registration(registration.pk)
            if is_expired(registration, now=timezone.now()) or (
                registration.payment_due_at is not None
                and registration.status not in Registration.active_statuses()
            ):
                raise _as_drf_validation_error(
                    DjangoValidationError(
                        "This payment reservation is no longer active."
                    )
                )
            try:
                intent = registration.payment_intent
            except Registration.payment_intent.RelatedObjectDoesNotExist:
                try:
                    intent = create_payment_intent(
                        tournament_game=registration.tournament_game,
                        registration=registration,
                    )
                except DjangoValidationError as error:
                    raise _as_drf_validation_error(error) from error
        return Response({"reference": intent.reference})

    @extend_schema(request=None, responses=PaymentInstructionsReadSerializer)
    @action(detail=True, methods=["post"], url_path="payment-instructions")
    def payment_instructions(self, request, pk=None):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            raise Http404("In-app payments are disabled.")
        registration = self.get_object()
        with transaction.atomic():
            registration = lock_registration(registration.pk)
            if is_expired(registration, now=timezone.now()) or (
                registration.payment_due_at is not None
                and registration.status not in Registration.active_statuses()
            ):
                raise _as_drf_validation_error(
                    DjangoValidationError(
                        "This payment reservation is no longer active."
                    )
                )
            try:
                intent = registration.payment_intent
            except Registration.payment_intent.RelatedObjectDoesNotExist:
                try:
                    intent = create_payment_intent(
                        tournament_game=registration.tournament_game,
                        registration=registration,
                    )
                except DjangoValidationError as error:
                    raise _as_drf_validation_error(error) from error
        response = Response(PaymentInstructionsReadSerializer(intent).data)
        response["Cache-Control"] = "private, no-store"
        return response

    @action(
        detail=True,
        methods=["post"],
        url_path="payment-attempts",
        throttle_classes=[PrivateProofThrottle],
    )
    def payment_attempts(self, request, pk=None):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            raise Http404("In-app payments are disabled.")
        registration = self.get_object()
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
        serializer = PaymentAttemptSubmissionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        serializer.validated_data.pop("turnstile_token", None)
        try:
            payment_attempt = submit_payment_attempt(
                actor=request.user,
                registration_id=registration.pk,
                origin=request_origin(request),
                **serializer.validated_data,
            )
        except DjangoValidationError as error:
            raise _as_drf_validation_error(error) from error
        return Response(
            PaymentAttemptReceiptSerializer(payment_attempt).data,
            status=status.HTTP_201_CREATED,
        )


class PaymentReferenceThrottle(SimpleRateThrottle):
    rate = "300/hour"
    scope = "payment-reference"

    def get_cache_key(self, request, view):
        return self.cache_format % {
            "scope": self.scope,
            "ident": self.get_ident(request),
        }


class PaymentReferenceView(PrivateResponseMixin, APIView):
    permission_classes = [AllowAny]
    throttle_classes = [PaymentReferenceThrottle]

    @extend_schema(
        request=PaymentReferenceRequestSerializer,
        responses=PaymentReferenceReadSerializer,
    )
    def post(self, request):
        if not settings.IN_APP_PAYMENTS_ENABLED:
            raise Http404("In-app payments are disabled.")
        serializer = PaymentReferenceRequestSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            intent = reserve_payment_reference(
                tournament_game_id=serializer.validated_data["tournament_game"].pk,
                token=serializer.validated_data.get("token"),
            )
        except LegacyPaymentSessionError as error:
            return Response(
                {**error.message_dict, "code": "legacy_payment_session"},
                status=status.HTTP_400_BAD_REQUEST,
                headers={"Cache-Control": "private, no-store"},
            )
        except DjangoValidationError as error:
            raise _as_drf_validation_error(error) from error
        response = Response(PaymentReferenceReadSerializer(intent).data)
        response["Cache-Control"] = "private, no-store"
        return response
