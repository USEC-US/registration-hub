import os
import subprocess
import sys

from django.conf import settings
from django.test import SimpleTestCase

# Logging is set up once per process, so each case needs a fresh one.
SCRIPT = """
import logging
import django
django.setup()
logging.getLogger("django.request").info("info-line")
logging.getLogger("activity").info("activity-line")
try:
    raise RuntimeError("boom")
except RuntimeError:
    logging.getLogger("django.request").exception("request failed")
"""


class LoggingTests(SimpleTestCase):
    def run_logging(self, *, debug="False", level="INFO"):
        return subprocess.run(
            [sys.executable, "-c", SCRIPT],
            cwd=settings.BASE_DIR,
            env={
                **os.environ,
                "DJANGO_SETTINGS_MODULE": "config.settings",
                "DEBUG": debug,
                "SECRET_KEY": "test-secret-key-for-logging-check-only",
                "LOG_LEVEL": level,
            },
            capture_output=True,
            text=True,
            check=True,
        ).stderr

    def test_errors_are_printed_once_with_their_traceback(self):
        for debug in ("False", "True"):
            with self.subTest(debug=debug):
                self.assertEqual(
                    self.run_logging(debug=debug).count("RuntimeError: boom"), 1
                )

    def test_log_level_is_configurable(self):
        for level, shown in (("", True), ("info", True), ("WARNING", False)):
            with self.subTest(level=level):
                self.assertEqual("info-line" in self.run_logging(level=level), shown)

    def test_activity_is_printed_at_every_log_level(self):
        for level in ("INFO", "ERROR"):
            with self.subTest(level=level):
                self.assertEqual(
                    self.run_logging(level=level).count("activity-line"), 1
                )
