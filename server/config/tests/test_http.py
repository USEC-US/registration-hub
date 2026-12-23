from django.test import TestCase


class RejectNulBytesTests(TestCase):
    def test_nul_bytes_are_a_client_error(self):
        for url in (
            "/api/tournaments/%00/",
            "/api/institutions/?q=%00",
            "/media/tournaments/%00",
        ):
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 400)
        self.assertEqual(self.client.get("/api/institutions/?q=%2500").status_code, 200)
