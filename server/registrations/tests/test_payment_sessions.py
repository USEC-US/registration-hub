from datetime import timedelta
from decimal import Decimal

from django.test import override_settings
from django.utils import timezone
from rest_framework.test import APITestCase

from accounts.tests.factories import create_account
from registrations.models import PaymentAttempt, PaymentSettings, Registration
from registrations.services import (
    reject_registration,
    start_review,
    withdraw_registration,
)

from . import test_guest_submission
from .images import payment_image


@override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
class PaymentSessionTests(APITestCase):
    setUp = test_guest_submission.GuestSubmissionTests.setUp
    _create_registration = (
        test_guest_submission.GuestSubmissionTests._create_registration
    )
    payload = test_guest_submission.GuestSubmissionTests.payload
    secret = "ab" * 32

    def create_saved(self):
        response = self.client.post(
            "/api/registrations/submit/",
            self.payload(),
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(response.status_code, 201, response.data)
        return Registration.objects.get(pk=response.data["id"])

    def session(self, registration, **headers):
        return self.client.post(
            f"/api/registrations/{registration.pk}/payment-session/",
            {},
            format="json",
            **headers,
        )

    def private_session(self, registration):
        return self.session(registration, HTTP_X_REGISTRATION_ACCESS=self.secret)

    def test_private_session_has_current_tournament_slug_for_retry(self):
        registration = self.create_saved()
        self.assertEqual(
            self.private_session(registration).data["tournament_slug"],
            self.tournament_game.tournament.slug,
        )

    def test_only_private_session_exposes_saved_identity(self):
        registration = self.create_saved()
        response = self.private_session(registration)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertIsNone(response.data["saved_submission"])
        self.assertEqual(response.data["institution_labels"], {})
        self.assertNotIn("first_name_snapshot", str(response.data["registration"]))
        self.assertNotIn("contact_phone_snapshot", response.data["registration"])
        instructions = response.data["instructions"]
        self.assertTrue(instructions["qr_payload"])
        self.assertTrue(
            instructions["qr_png_data_url"].startswith("data:image/png;base64,")
        )
        original = dict(instructions)
        settings = PaymentSettings.objects.get()
        settings.account_number = "999999"
        settings.save()
        self.assertEqual(
            self.private_session(registration).data["instructions"], original
        )

        # Saved submission PII is only returned when retry is applicable (expired/rejected).
        registration.payment_due_at = timezone.now() - timedelta(seconds=1)
        registration.save(update_fields=("payment_due_at",))
        expired_response = self.private_session(registration)
        self.assertEqual(expired_response.status_code, 200, expired_response.data)
        self.assertEqual(
            expired_response.data["saved_submission"]["members"][0][
                "first_name_snapshot"
            ],
            "Player",
        )
        self.assertEqual(
            expired_response.data["institution_labels"], {"1": "New school"}
        )
        self.assertNotIn(
            "payment_intent_token", expired_response.data["saved_submission"]
        )

    def test_known_guest_id_without_credential_is_not_authority(self):
        registration = self.create_saved()
        for headers in (
            {},
            {"HTTP_X_REGISTRATION_ACCESS": "cd" * 32},
            {"HTTP_X_REGISTRATION_ACCESS": "USEC123"},
        ):
            response = self.session(registration, **headers)
            self.assertEqual(response.status_code, 404)
            self.assertEqual(response["Cache-Control"], "private, no-store")
        response = self.session(
            self.registration, HTTP_X_REGISTRATION_ACCESS=self.secret
        )
        self.assertEqual(response.status_code, 404)
        self.client.force_authenticate(user=self.owner)
        self.assertEqual(self.session(self.registration).status_code, 200)
        self.assertEqual(
            self.session(
                self.registration, HTTP_X_REGISTRATION_ACCESS=self.secret
            ).status_code,
            404,
        )
        self.assertEqual(self.session(registration).status_code, 404)

    def test_access_survives_unpublish_but_new_proof_is_blocked(self):
        registration = self.create_saved()
        tournament = self.tournament_game.tournament
        tournament.is_published = False
        tournament.save()
        response = self.private_session(registration)
        self.assertEqual(response.status_code, 200)
        self.assertFalse(response.data["can_upload_proof"])
        self.assertIsNone(response.data["instructions"]["qr_payload"])
        proof = self.client.post(
            f"/api/registrations/{registration.pk}/payment-proof/",
            {"proof_file": payment_image()},
            format="multipart",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(proof.status_code, 400)
        self.assertEqual(proof["Cache-Control"], "private, no-store")

    def test_proof_is_derived_from_saved_amount_and_is_not_downloadable_by_guest(self):
        registration = self.create_saved()
        response = self.client.post(
            f"/api/registrations/{registration.pk}/payment-proof/",
            {"proof_file": payment_image(), "reference": "BANK"},
            format="multipart",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(response.data["payment_state"], "PENDING")
        self.assertFalse(response.data["can_upload_proof"])
        self.assertIsNone(response.data["instructions"]["qr_payload"])
        attempt = registration.payment_attempts.get()
        self.assertEqual(attempt.amount, registration.fee_amount_snapshot)
        self.assertNotIn("proof_file", str(response.data))
        download = self.client.get(
            attempt.proof_file.url, HTTP_X_REGISTRATION_ACCESS=self.secret
        )
        self.assertIn(download.status_code, (401, 403))
        second = self.client.post(
            f"/api/registrations/{registration.pk}/payment-proof/",
            {"proof_file": payment_image()},
            format="multipart",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(second.status_code, 400)
        self.assertEqual(registration.payment_attempts.count(), 1)

    def test_expired_rejected_verified_and_free_states_have_no_actionable_qr(self):
        registration = self.create_saved()
        registration.payment_due_at = timezone.now() - timedelta(seconds=1)
        registration.save()
        response = self.private_session(registration)
        self.assertTrue(response.data["expired"])
        self.assertTrue(response.data["can_retry_registration"])
        self.assertFalse(response.data["can_upload_proof"])
        self.assertIsNone(response.data["instructions"]["qr_payload"])
        registration.status = Registration.Status.REJECTED
        registration.save()
        self.assertFalse(self.private_session(registration).data["can_upload_proof"])
        registration.status = Registration.Status.SUBMITTED
        registration.save()
        PaymentAttempt.objects.create(
            registration=registration,
            amount=registration.fee_amount_snapshot,
            currency="VND",
            status="VERIFIED",
            method="MANUAL_PROOF",
        )
        response = self.private_session(registration)
        self.assertFalse(response.data["expired"])
        self.assertEqual(response.data["payment_state"], "VERIFIED")
        self.assertIsNone(response.data["instructions"]["qr_payload"])
        registration.fee_amount_snapshot = Decimal(0)
        registration.save()
        response = self.private_session(registration)
        self.assertEqual(response.data["payment_state"], "NOT_REQUIRED")
        self.assertIsNone(response.data["instructions"])

    def test_rejected_proof_note_and_legacy_session(self):
        registration = self.create_saved()
        PaymentAttempt.objects.create(
            registration=registration,
            amount=registration.fee_amount_snapshot,
            currency="VND",
            status="REJECTED",
            method="MANUAL_PROOF",
            review_note="Wrong receipt",
            reviewed_at=timezone.now(),
        )
        response = self.private_session(registration)
        self.assertEqual(response.data["replacement_note"], "Wrong receipt")
        self.assertTrue(response.data["can_upload_proof"])
        self.client.force_authenticate(user=self.owner)
        response = self.session(self.registration)
        self.assertIsNone(response.data["payment_due_at"])
        self.assertIsNone(response.data["instructions"])
        self.assertTrue(response.data["can_upload_proof"])

    def test_player_sees_only_rejection_reasons_written_for_them(self):
        registration = self.create_saved()
        registration.status = Registration.Status.UNDER_REVIEW
        registration.save()
        actor = create_account(
            email="reviewer@example.com",
            password="strong-password",
            is_staff=True,
            is_superuser=True,
        )
        reject_registration(
            actor=actor, registration_id=registration.pk, note="Missing student ID"
        )
        data = self.private_session(registration).data["registration"]
        self.assertEqual(data["decision_reason"], "Missing student ID")

        # Reasons saved before players could see them were written for staff only.
        registration.status_events.update(note_visible_to_player=False)
        data = self.private_session(registration).data["registration"]
        self.assertEqual(data["decision_reason"], "")

    def test_withdrawn_entry_shows_the_reason_and_takes_no_payment(self):
        registration = self.create_saved()
        registration.status = Registration.Status.APPROVED
        registration.save()
        actor = create_account(
            email="reviewer@example.com",
            password="strong-password",
            is_staff=True,
            is_superuser=True,
        )
        withdraw_registration(
            actor=actor, registration_id=registration.pk, note="Team dropped out"
        )

        data = self.private_session(registration).data
        self.assertEqual(data["registration"]["status"], "WITHDRAWN")
        self.assertEqual(data["registration"]["decision_reason"], "Team dropped out")
        self.assertFalse(data["can_upload_proof"])
        self.assertIsNone(data["instructions"]["qr_payload"])
        self.assertEqual(
            data["saved_submission"]["contact_phone_snapshot"], "0901234567"
        )
        proof = self.client.post(
            f"/api/registrations/{registration.pk}/payment-proof/",
            {"proof_file": payment_image()},
            format="multipart",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(proof.status_code, 400)
        self.client.force_authenticate(user=self.owner)
        Registration.objects.filter(pk=registration.pk).update(submitted_by=self.owner)
        for name in ("payment-reference", "payment-instructions"):
            response = self.client.post(
                f"/api/registrations/{registration.pk}/{name}/", {}, format="json"
            )
            self.assertEqual(response.status_code, 400, name)

    def test_staff_notes_on_other_decisions_stay_private(self):
        registration = self.create_saved()
        actor = create_account(
            email="reviewer@example.com",
            password="strong-password",
            is_staff=True,
            is_superuser=True,
        )
        start_review(
            actor=actor, registration_id=registration.pk, note="Looks suspicious"
        )
        response = self.private_session(registration)
        self.assertEqual(response.data["registration"]["decision_reason"], "")
        self.assertNotIn("Looks suspicious", str(response.data))

    def test_public_division_has_payment_availability_and_hold(self):
        from tournaments.serializers import PublicTournamentGameSerializer

        data = PublicTournamentGameSerializer(self.tournament_game).data
        self.assertTrue(data["payment_available"])
        self.assertEqual(data["payment_hold_minutes"], 60)
        PaymentSettings.objects.update(enabled=False)
        self.assertFalse(
            PublicTournamentGameSerializer(self.tournament_game).data[
                "payment_available"
            ]
        )
        self.tournament_game.fee_amount = 0
        self.assertTrue(
            PublicTournamentGameSerializer(self.tournament_game).data[
                "payment_available"
            ]
        )

    def test_private_endpoints_are_throttled_and_cors_allows_header(self):
        from django.conf import settings
        from django.core.cache import cache

        from registrations.private_views import PrivateRegistrationThrottle

        cache.clear()
        self.addCleanup(cache.clear)
        self.assertIn("x-registration-access", settings.CORS_ALLOW_HEADERS)
        from unittest.mock import patch

        with patch.object(PrivateRegistrationThrottle, "rate", "1/hour"):
            self.client.post(
                "/api/registrations/resume/", {}, HTTP_X_REGISTRATION_ACCESS=self.secret
            )
            response = self.client.post(
                "/api/registrations/resume/", {}, HTTP_X_REGISTRATION_ACCESS=self.secret
            )
        self.assertEqual(response.status_code, 429)
        self.assertIn("no-store", response["Cache-Control"])

    def test_raw_boolean_and_anonymous_user_cannot_authorize_service_upload(self):
        from django.contrib.auth.models import AnonymousUser
        from django.core.exceptions import PermissionDenied

        from registrations.services import submit_payment_attempt

        registration = self.create_saved()
        for access in (None, True):
            with self.assertRaises(PermissionDenied):
                submit_payment_attempt(
                    actor=AnonymousUser(),
                    registration_id=registration.pk,
                    amount=registration.fee_amount_snapshot,
                    currency="VND",
                    proof_file=payment_image(),
                    registration_access=access,
                )
        self.assertFalse(registration.payment_attempts.exists())

    def test_proof_authentication_errors_are_private(self):
        response = self.client.get("/media/payment-proofs/unknown.png")
        self.assertIn(response.status_code, (401, 403))
        self.assertIn("no-store", response.get("Cache-Control", ""))

    def test_inactive_owner_blocks_saved_credential_resume_and_session(self):
        self.client.force_authenticate(user=self.owner)
        created = self.client.post(
            "/api/registrations/submit/",
            self.payload(),
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(created.status_code, 201, created.data)
        reg = Registration.objects.get(pk=created.data["id"])
        self.client.force_authenticate(user=None)

        self.owner.is_active = False
        self.owner.save(update_fields=("is_active",))

        self.assertEqual(self.private_session(reg).status_code, 404)
        resume = self.client.post(
            "/api/registrations/resume/",
            {},
            format="json",
            HTTP_X_REGISTRATION_ACCESS=self.secret,
        )
        self.assertEqual(resume.status_code, 404)

    def test_spoofed_xff_does_not_bypass_private_throttle(self):
        from unittest.mock import patch

        from django.core.cache import cache

        from registrations.private_views import PrivateRegistrationThrottle

        cache.clear()
        self.addCleanup(cache.clear)
        with patch.object(PrivateRegistrationThrottle, "rate", "1/hour"):
            first = self.client.post(
                "/api/registrations/resume/",
                {},
                HTTP_X_REGISTRATION_ACCESS=self.secret,
                HTTP_X_FORWARDED_FOR="198.51.100.1",
            )
            second = self.client.post(
                "/api/registrations/resume/",
                {},
                HTTP_X_REGISTRATION_ACCESS=self.secret,
                HTTP_X_FORWARDED_FOR="198.51.100.2",
            )
        self.assertEqual(first.status_code, 404)
        self.assertEqual(second.status_code, 429)

    def test_payment_proof_download_sets_sandbox_csp(self):
        self.client.force_authenticate(user=self.owner)
        created = self.client.post(
            "/api/registrations/submit/",
            self.payload(),
            format="json",
        )
        reg = Registration.objects.get(pk=created.data["id"])
        upload = self.client.post(
            f"/api/registrations/{reg.pk}/payment-proof/",
            {"proof_file": payment_image()},
            format="multipart",
        )
        self.assertEqual(upload.status_code, 200, upload.data)
        attempt = reg.payment_attempts.get()
        download = self.client.get(attempt.proof_file.url)
        self.assertEqual(download.status_code, 200)
        self.assertEqual(
            download["Content-Security-Policy"], "default-src 'none'; sandbox"
        )

    def test_signed_in_submit_throttles_per_user_not_shared_ip(self):
        from unittest.mock import patch

        from accounts.tests.factories import create_account
        from registrations.views import UserRegistrationSubmitThrottle

        other_user = create_account(
            email="other-campus@example.com", password="strong-password-123"
        )
        with patch.object(UserRegistrationSubmitThrottle, "rate", "1/hour"):
            self.client.force_authenticate(user=self.owner)
            first = self.client.post(
                "/api/registrations/submit/", self.payload(), format="json"
            )
            second = self.client.post(
                "/api/registrations/submit/",
                self.payload(),
                format="json",
            )
            self.client.force_authenticate(user=other_user)
            other = self.client.post(
                "/api/registrations/submit/",
                {
                    **self.payload(),
                    "members": [
                        {
                            "first_name_snapshot": "Other",
                            "last_name_snapshot": "Player",
                            "date_of_birth_snapshot": "2005-02-02",
                            "student_id_snapshot": "SV999",
                            "gamer_tag_snapshot": "other-player",
                            "institution_label": "Campus School",
                            "is_captain": True,
                            "roster_role": "main",
                            "display_order": 1,
                        }
                    ],
                },
                format="json",
            )
        self.assertEqual(first.status_code, 201, first.data)
        self.assertEqual(second.status_code, 429)
        self.assertEqual(other.status_code, 201, other.data)

    def test_signed_in_private_endpoints_throttle_per_user_not_shared_ip(self):
        from unittest.mock import patch

        from django.core.cache import cache

        from registrations.private_views import (
            PrivateProofThrottle,
            PrivateRegistrationThrottle,
        )

        cache.clear()
        self.addCleanup(cache.clear)
        guest_reg = self.create_saved()
        other_reg = self._create_registration(self.other_user)

        with patch.object(PrivateRegistrationThrottle, "rate", "1/hour"):
            self.client.force_authenticate(user=self.owner)
            self.assertEqual(self.session(self.registration).status_code, 200)
            self.assertEqual(self.session(self.registration).status_code, 429)

            self.client.force_authenticate(user=self.other_user)
            self.assertEqual(self.session(other_reg).status_code, 200)

            self.client.force_authenticate(user=None)
            self.assertEqual(self.private_session(guest_reg).status_code, 200)

        cache.clear()
        with patch.object(PrivateProofThrottle, "rate", "1/hour"):
            self.client.force_authenticate(user=self.owner)
            self.assertEqual(
                self.client.post(
                    f"/api/registrations/{self.registration.pk}/payment-proof/",
                    {"proof_file": payment_image()},
                    format="multipart",
                ).status_code,
                200,
            )
            self.assertEqual(
                self.client.post(
                    f"/api/registrations/{self.registration.pk}/payment-proof/",
                    {"proof_file": payment_image()},
                    format="multipart",
                ).status_code,
                429,
            )

            self.client.force_authenticate(user=self.other_user)
            self.assertEqual(
                self.client.post(
                    f"/api/registrations/{other_reg.pk}/payment-proof/",
                    {"proof_file": payment_image()},
                    format="multipart",
                ).status_code,
                200,
            )

            self.client.force_authenticate(user=None)
            self.assertEqual(
                self.client.post(
                    f"/api/registrations/{guest_reg.pk}/payment-proof/",
                    {"proof_file": payment_image()},
                    format="multipart",
                    HTTP_X_REGISTRATION_ACCESS=self.secret,
                ).status_code,
                200,
            )
