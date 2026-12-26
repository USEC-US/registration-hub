from unittest.mock import patch

from django.db import OperationalError
from django.test import TestCase


class HealthTests(TestCase):
    def test_ok_when_the_database_answers(self):
        response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("no-store", response.headers["Cache-Control"])

    def test_unavailable_when_the_database_does_not(self):
        with patch(
            "config.health.connection.cursor",
            side_effect=OperationalError("could not connect to db-host"),
        ):
            response = self.client.get("/api/health/")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn(b"db-host", response.content)
