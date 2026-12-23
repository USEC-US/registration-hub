from django.test import TestCase, override_settings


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

    @override_settings(CORS_ALLOWED_ORIGINS=["https://web.example"])
    def test_the_website_can_read_the_rejection(self):
        response = self.client.get(
            "/api/tournaments/%00/", headers={"origin": "https://web.example"}
        )
        self.assertEqual(
            response.headers.get("Access-Control-Allow-Origin"), "https://web.example"
        )
