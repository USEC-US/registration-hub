"""Submissions and payment proofs in the activity log."""

from unittest.mock import patch

from django.db import DatabaseError
from django.test import override_settings
from rest_framework.test import APITestCase

from activity.models import ActivityEvent
from registrations.models import PaymentAttempt, Registration

from . import test_guest_submission
from .images import payment_image

ORIGIN = {"REMOTE_ADDR": "203.0.113.9", "HTTP_CF_RAY": "a7203c421d48f995-HKG"}
CREDENTIAL = {"HTTP_X_REGISTRATION_ACCESS": "ab" * 32}


@override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
class RegistrationActivityTests(APITestCase):
    setUp = test_guest_submission.GuestSubmissionTests.setUp
    _create_registration = (
        test_guest_submission.GuestSubmissionTests._create_registration
    )
    payload = test_guest_submission.GuestSubmissionTests.payload
    post = test_guest_submission.GuestSubmissionTests.post

    def submit(self, **extra):
        return self.client.post(
            "/api/registrations/submit/", self.payload(), format="json", **extra
        )

    def events(self):
        return list(
            ActivityEvent.objects.order_by("pk").values_list(
                "kind", "user_id", "registration_id"
            )
        )

    def test_guest_submission_is_recorded(self):
        response = self.submit(**ORIGIN)

        self.assertEqual(
            self.events(), [("registration_submitted", None, response.data["id"])]
        )
        event = ActivityEvent.objects.get()
        self.assertEqual((event.ip, event.ray_id), ("203.0.113.9", "a7203c421d48f995"))

    def test_signed_in_submission_names_the_account(self):
        self.client.force_authenticate(self.owner)
        response = self.submit()

        self.assertEqual(
            self.events(),
            [("registration_submitted", self.owner.pk, response.data["id"])],
        )

    def test_submission_with_a_proof_records_both(self):
        response = self.post(proof=payment_image())

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            self.events(),
            [
                ("registration_submitted", None, response.data["id"]),
                ("payment_proof_uploaded", None, response.data["id"]),
            ],
        )

    def test_later_proof_from_a_guest_is_recorded(self):
        registration_id = self.submit(**CREDENTIAL).data["id"]
        response = self.client.post(
            f"/api/registrations/{registration_id}/payment-proof/",
            {"proof_file": payment_image()},
            format="multipart",
            **CREDENTIAL,
            **ORIGIN,
        )

        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(
            self.events()[1:], [("payment_proof_uploaded", None, registration_id)]
        )
        self.assertEqual(ActivityEvent.objects.latest("pk").ip, "203.0.113.9")

    def test_later_proof_from_an_account_is_recorded(self):
        self.client.force_authenticate(self.owner)
        response = self.client.post(
            f"/api/registrations/{self.registration.pk}/payment-attempts/",
            {"amount": "50000.00", "currency": "VND", "proof_file": payment_image()},
            format="multipart",
            **ORIGIN,
        )

        self.assertEqual(response.status_code, 201, response.data)
        self.assertEqual(
            self.events(),
            [("payment_proof_uploaded", self.owner.pk, self.registration.pk)],
        )
        self.assertEqual(ActivityEvent.objects.get().ip, "203.0.113.9")

    def test_replayed_submission_is_recorded_once(self):
        first = self.submit(**CREDENTIAL)
        second = self.submit(**CREDENTIAL)

        self.assertEqual((first.status_code, second.status_code), (201, 200))
        self.assertEqual(len(self.events()), 1)

    def test_rejected_submission_records_nothing(self):
        response = self.post({**self.payload(), "contact_phone_snapshot": ""})

        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.events(), [])

    def test_submission_fails_when_it_cannot_be_recorded(self):
        self.client.raise_request_exception = False
        before = Registration.objects.count()

        with patch("registrations.services.record_activity", side_effect=DatabaseError):
            self.assertEqual(self.submit().status_code, 500)

        self.assertEqual(Registration.objects.count(), before)

    def test_proof_upload_fails_when_it_cannot_be_recorded(self):
        self.client.raise_request_exception = False
        registration_id = self.submit(**CREDENTIAL).data["id"]

        with patch(
            "registrations.payment_attempts.record_activity", side_effect=DatabaseError
        ):
            response = self.client.post(
                f"/api/registrations/{registration_id}/payment-proof/",
                {"proof_file": payment_image()},
                format="multipart",
                **CREDENTIAL,
            )

        self.assertEqual(response.status_code, 500)
        self.assertFalse(PaymentAttempt.objects.exists())

    def test_contact_details_are_never_printed(self):
        with (
            self.assertLogs("activity", "INFO") as logs,
            self.captureOnCommitCallbacks(execute=True),
        ):
            self.submit(**CREDENTIAL)

        self.assertEqual(len(logs.output), 1)
        for private in ("0901234567", "fb/me", "0012345", "Example", "abab"):
            self.assertNotIn(private, logs.output[0])
