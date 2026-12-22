from pathlib import Path
from tempfile import TemporaryDirectory

from django.test import SimpleTestCase, override_settings


@override_settings(DEBUG=False)
class TournamentMediaTests(SimpleTestCase):
    def setUp(self):
        media = TemporaryDirectory()
        self.addCleanup(media.cleanup)
        for name in ("tournaments/covers/cover.png", "payment-proofs/proof.png"):
            path = Path(media.name, name)
            path.parent.mkdir(parents=True)
            path.write_bytes(name.encode())
        settings = override_settings(MEDIA_ROOT=media.name)
        settings.enable()
        self.addCleanup(settings.disable)

    def test_cover_images_are_served_without_debug(self):
        response = self.client.get("/media/tournaments/covers/cover.png")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "image/png")
        self.assertEqual(response.getvalue(), b"tournaments/covers/cover.png")

    def test_nothing_outside_tournaments_is_reachable(self):
        for path in (
            "/media/tournaments/../payment-proofs/proof.png",
            "/media/tournaments/%2e%2e/payment-proofs/proof.png",
            "/media/tournaments//payment-proofs/proof.png",
            "/media/other/../payment-proofs/proof.png",
            "/media/tournaments/covers/",
        ):
            with self.subTest(path=path):
                self.assertIn(self.client.get(path).status_code, (400, 404))
