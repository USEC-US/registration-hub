import json
import logging
import os
import subprocess
import sys
import urllib.error
from unittest.mock import MagicMock, patch

from django.conf import settings
from django.db import OperationalError
from django.test import SimpleTestCase, TestCase

from config.alerts import REPEAT_AFTER_SECONDS, DiscordErrorHandler

WEBHOOK = "https://discord.example/api/webhooks/1/secret-token"


class InlineThread:
    """Runs the target at once, so tests need not wait for it."""

    def __init__(self, target, args, daemon):
        self.start = lambda: target(*args)


class DiscordErrorHandlerTests(TestCase):
    def setUp(self):
        self.client.raise_request_exception = False
        handler = DiscordErrorHandler(WEBHOOK, "https://hub.example")
        request_logger = logging.getLogger("django.request")
        request_logger.addHandler(handler)
        self.addCleanup(request_logger.removeHandler, handler)

        # Whole modules, so nothing outside config.alerts is affected.
        for name in ("threading", "time"):
            patcher = patch(f"config.alerts.{name}")
            setattr(self, name, patcher.start())
            self.addCleanup(patcher.stop)
        self.threading.Thread = InlineThread
        self.monotonic = self.time.monotonic
        patcher = patch("config.alerts.urllib.request.urlopen")
        self.urlopen = patcher.start()
        self.addCleanup(patcher.stop)
        self.monotonic.return_value = 0

    def break_a_page(self, slug="private-slug", error=RuntimeError):
        with patch(
            "tournaments.views.PublicTournamentViewSet.get_queryset",
            side_effect=error("player@example.com"),
        ):
            response = self.client.get(f"/api/tournaments/{slug}/?q=private-query")
        self.assertEqual(response.status_code, 500)

    def test_sends_the_route_and_error_type_without_player_data(self):
        self.break_a_page()

        request = self.urlopen.call_args.args[0]
        self.assertEqual(request.full_url, WEBHOOK)
        content = json.loads(request.data)["content"]
        self.assertIn("https://hub.example", content)
        self.assertIn("GET /api/", content)
        self.assertIn("RuntimeError", content)
        self.assertNotIn("private", content)
        self.assertNotIn("player@example.com", content)

    def test_repeats_the_same_error_only_after_a_while(self):
        self.break_a_page("one")
        self.break_a_page("two")
        self.assertEqual(self.urlopen.call_count, 1)

        self.break_a_page(error=ValueError)
        self.assertEqual(self.urlopen.call_count, 2)

        self.monotonic.return_value = REPEAT_AFTER_SECONDS
        self.break_a_page()
        self.assertEqual(self.urlopen.call_count, 3)

    def test_ignores_responses_that_are_not_unhandled_errors(self):
        self.client.get("/api/no-such-page/")
        with patch("config.health.connection.cursor", side_effect=OperationalError):
            self.client.get("/api/health/")
        self.urlopen.assert_not_called()

    def test_retries_a_failed_alert(self):
        for headers, delay in (
            ({"Retry-After": "7"}, 7),
            ({"Retry-After": "86400"}, 60),
            ({"Retry-After": "Sat, 26 Dec 2026 13:00:00 GMT"}, 5),
            (None, 5),
        ):
            with self.subTest(headers=headers):
                self.monotonic.return_value += REPEAT_AFTER_SECONDS
                self.urlopen.reset_mock()
                self.time.sleep.reset_mock()
                self.urlopen.side_effect = [
                    urllib.error.HTTPError(WEBHOOK, 429, "", headers, None),
                    MagicMock(),
                ]
                self.break_a_page()
                self.time.sleep.assert_called_once_with(delay)

                # It arrived in the end, so repeats stay muted.
                self.break_a_page()
                self.assertEqual(self.urlopen.call_count, 2)

    def test_an_alert_that_never_arrived_does_not_mute_the_next_one(self):
        self.urlopen.side_effect = TimeoutError
        self.break_a_page()
        self.assertEqual(self.urlopen.call_count, 3)

        self.urlopen.side_effect = None
        self.break_a_page()
        self.assertEqual(self.urlopen.call_count, 4)

    def test_a_failed_alert_does_not_log_the_webhook_url(self):
        for error in (
            urllib.error.HTTPError(WEBHOOK, 404, WEBHOOK, None, None),
            ValueError(WEBHOOK),
        ):
            self.monotonic.return_value += REPEAT_AFTER_SECONDS
            self.urlopen.side_effect = error
            with (
                self.subTest(error=type(error).__name__),
                self.assertLogs("config.alerts", "WARNING") as logs,
            ):
                self.break_a_page()
                self.assertNotIn("secret-token", "".join(logs.output))


class AlertSettingsTests(SimpleTestCase):
    def test_the_handler_is_installed_only_with_a_webhook(self):
        # Logging is set up once per process, so each case needs a fresh one.
        script = (
            "import django, logging; django.setup();"
            "print(len(logging.getLogger('django.request').handlers))"
        )
        for webhook, expected in (("", "0"), (WEBHOOK, "1")):
            with self.subTest(webhook=webhook):
                result = subprocess.run(
                    [sys.executable, "-c", script],
                    cwd=settings.BASE_DIR,
                    env={
                        **os.environ,
                        "DJANGO_SETTINGS_MODULE": "config.settings",
                        "DISCORD_ALERT_WEBHOOK": webhook,
                    },
                    capture_output=True,
                    text=True,
                    check=True,
                )
                self.assertEqual(result.stdout.strip(), expected)
