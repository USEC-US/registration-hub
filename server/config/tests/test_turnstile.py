from unittest.mock import patch

from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings

from config import turnstile
from config.turnstile import verify_turnstile_token


class _Response:
    def __init__(self, payload):
        self.payload = payload

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        return False

    def read(self):
        return self.payload


class TurnstileVerificationTests(TestCase):
    @override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
    def test_debug_without_secret_emits_developer_warning(self):
        with (
            patch.object(turnstile, "_debug_bypass_warning_emitted", False),
            self.assertLogs("config.turnstile", level="WARNING") as captured,
        ):
            result = verify_turnstile_token("", expected_action="registration-submit")

        self.assertTrue(result.success)
        self.assertEqual(len(captured.records), 1)
        self.assertIn("Turnstile secret is missing", captured.records[0].getMessage())
        self.assertIn("local development", captured.records[0].getMessage())

    @override_settings(DEBUG=True, TURNSTILE_SECRET_KEY="")
    def test_debug_without_secret_bypasses_verification(self):
        result = verify_turnstile_token(
            "",
            expected_action="registration-submit",
            remote_ip="127.0.0.1",
        )

        self.assertTrue(result.success)
        self.assertTrue(result.bypassed)
        self.assertEqual(result.error_codes, ("missing-secret-debug-bypass",))

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="")
    def test_production_without_secret_rejects(self):
        result = verify_turnstile_token(
            "token",
            expected_action="registration-submit",
            remote_ip="203.0.113.10",
        )

        self.assertFalse(result.success)
        self.assertFalse(result.bypassed)
        self.assertEqual(result.error_codes, ("missing-secret",))

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_siteverify_success_accepts_matching_action(self):
        with patch("config.turnstile.urllib.request.urlopen") as urlopen:
            urlopen.return_value = _Response(
                b'{"success": true, "action": "registration-submit"}'
            )

            result = verify_turnstile_token(
                "token", expected_action="registration-submit"
            )

        self.assertTrue(result.success)
        self.assertFalse(result.bypassed)

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_siteverify_timeout_or_duplicate_rejects_with_retry_code(self):
        with patch("config.turnstile.urllib.request.urlopen") as urlopen:
            urlopen.return_value = _Response(
                b'{"success": false, "error-codes": ["timeout-or-duplicate"]}'
            )

            result = verify_turnstile_token(
                "token", expected_action="registration-submit"
            )

        self.assertFalse(result.success)
        self.assertEqual(result.error_codes, ("timeout-or-duplicate",))

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_siteverify_action_mismatch_rejects(self):
        with patch("config.turnstile.urllib.request.urlopen") as urlopen:
            urlopen.return_value = _Response(
                b'{"success": true, "action": "payment-proof-submit"}'
            )

            result = verify_turnstile_token(
                "token", expected_action="registration-submit"
            )

        self.assertFalse(result.success)
        self.assertEqual(result.error_codes, ("action-mismatch",))

    @override_settings(DEBUG=False, TURNSTILE_SECRET_KEY="secret")
    def test_siteverify_success_without_an_action_rejects(self):
        with patch("config.turnstile.urllib.request.urlopen") as urlopen:
            urlopen.return_value = _Response(b'{"success": true}')

            result = verify_turnstile_token(
                "token", expected_action="registration-submit"
            )

        self.assertFalse(result.success)
        self.assertEqual(result.error_codes, ("action-mismatch",))


class TurnstileConnectionTests(TransactionTestCase):
    @override_settings(TURNSTILE_SECRET_KEY="secret")
    def test_waiting_for_cloudflare_holds_no_database_connection(self):
        connection.ensure_connection()
        held = []

        def slow_cloudflare(*args, **kwargs):
            held.append(connection.connection)
            raise OSError

        with patch("config.turnstile.urllib.request.urlopen", slow_cloudflare):
            verify_turnstile_token("token", expected_action="registration-submit")
        self.assertEqual(held, [None])
