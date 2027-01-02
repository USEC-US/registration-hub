from datetime import timedelta
from decimal import Decimal
from unittest.mock import patch

from django.test import override_settings
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase

from accounts.tests.factories import create_account
from competitions.models import Competition, Stage
from registrations.models import Registration
from tournaments.models import Game, Tournament, TournamentGame


@override_settings(ROOT_URLCONF="config.urls")
class PublicTournamentApiTests(APITestCase):
    def setUp(self):
        self.game = Game.objects.create(name="Valorant", slug="valorant")
        self.published = Tournament.objects.create(
            name="USEC Summer 2026",
            slug="usec-summer-2026",
            description="Summer tournament",
            location="HCMUS",
            is_published=True,
        )
        self.unpublished = Tournament.objects.create(
            name="Draft Event",
            slug="draft-event",
            is_published=False,
        )
        self.tournament_game = TournamentGame.objects.create(
            tournament=self.published,
            game=self.game,
            main_roster_size=5,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(hours=1),
            registration_closes_at=timezone.now() + timedelta(days=2),
            registration_capacity=1,
            fee_amount=Decimal("50000.00"),
            fee_currency="VND",
        )

    def test_list_returns_only_published_tournaments(self):
        response = self.client.get("/api/tournaments/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        slugs = {item["slug"] for item in response.data}
        self.assertEqual(slugs, {"usec-summer-2026"})

    def test_list_serializes_cover_image_and_featured_first_ordering(self):
        self.published.cover_image.name = "tournaments/covers/usec-summer.jpg"
        self.published.is_featured = True
        self.published.save(update_fields=("cover_image", "is_featured"))
        Tournament.objects.create(
            name="Campus Clash",
            slug="campus-clash",
            is_published=True,
        )

        response = self.client.get("/api/tournaments/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(
            [item["slug"] for item in response.data],
            [
                "usec-summer-2026",
                "campus-clash",
            ],
        )
        self.assertTrue(response.data[0]["is_featured"])
        self.assertTrue(
            response.data[0]["cover_image"].endswith(
                "/media/tournaments/covers/usec-summer.jpg"
            )
        )
        self.assertIsNone(response.data[1]["cover_image"])
        self.assertFalse(response.data[1]["is_featured"])

    def test_list_puts_finished_tournaments_last_and_latest_first(self):
        now = timezone.now()
        for slug, days, featured in (
            ("old", -300, True),
            ("older", -400, True),
            ("recent", -3, False),
            ("coming", 30, False),
            ("coming-featured", 60, True),
        ):
            Tournament.objects.create(
                name=slug,
                slug=slug,
                is_published=True,
                is_featured=featured,
                starts_at=now + timedelta(days=days - 1),
                ends_at=now + timedelta(days=days),
            )

        response = self.client.get("/api/tournaments/")

        self.assertEqual(
            [item["slug"] for item in response.data],
            [
                "coming-featured",
                "coming",
                "usec-summer-2026",
                "recent",
                "old",
                "older",
            ],
        )

    def test_division_reports_whether_its_bracket_is_published(self):
        def published():
            response = self.client.get("/api/tournaments/usec-summer-2026/")
            return response.data["tournament_games"][0]["bracket_published"]

        self.assertFalse(published())
        stage = Stage.objects.create(
            competition=Competition.objects.create(
                tournament_game=self.tournament_game
            ),
            sequence=1,
            name="Playoffs",
            format=Stage.Format.SINGLE_ELIMINATION,
            default_series_length=1,
        )
        self.assertFalse(published())
        stage.published_at = timezone.now()
        stage.save(update_fields=("published_at",))
        self.assertTrue(published())

    def test_detail_returns_published_tournament_games(self):
        response = self.client.get("/api/tournaments/usec-summer-2026/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(response.data["slug"], "usec-summer-2026")
        self.assertEqual(response.data["tournament_games"][0]["game_name"], "Valorant")
        self.assertEqual(response.data["tournament_games"][0]["main_roster_size"], 5)
        self.assertEqual(response.data["tournament_games"][0]["fee_currency"], "VND")
        self.assertEqual(
            response.data["tournament_games"][0]["registration_state"], "open"
        )
        self.assertTrue(response.data["tournament_games"][0]["is_registration_open"])

    def test_description_html_is_sanitized_but_keeps_formatting(self):
        self.published.description = (
            '<div>Join <strong>now</strong><script>alert("x")</script></div>'
            '<div>Line two <del>old fee</del><img src="x" onerror="alert(1)">'
            '<a href="javascript:alert(1)">bad</a> '
            '<a href="https://example.com/rules">rules</a></div>'
        )
        self.published.save(update_fields=("description",))

        for url in ("/api/tournaments/", "/api/tournaments/usec-summer-2026/"):
            with self.subTest(url=url):
                response = self.client.get(url)
                data = (
                    response.data[0]
                    if isinstance(response.data, list)
                    else response.data
                )
                description = data["description"]

                self.assertIn("<div>", description)
                self.assertIn("<del>old fee</del>", description)
                self.assertIn("<strong>now</strong>", description)
                self.assertIn('href="https://example.com/rules"', description)
                self.assertNotIn("<script", description)
                self.assertNotIn("<img", description)
                self.assertNotIn("alert", description)
                self.assertNotIn("onerror", description)
                self.assertNotIn("javascript:", description)

    def test_unpublished_detail_returns_404(self):
        response = self.client.get("/api/tournaments/draft-event/")

        self.assertEqual(response.status_code, status.HTTP_404_NOT_FOUND)

    def test_detail_uses_one_availability_time_at_closing_boundary(self):
        closing_boundary = timezone.now()
        self.tournament_game.registration_closes_at = closing_boundary
        self.tournament_game.save(update_fields=("registration_closes_at",))

        with patch(
            "tournaments.serializers.timezone.now",
            side_effect=(
                closing_boundary - timedelta(microseconds=1),
                closing_boundary,
            ),
        ) as mocked_now:
            response = self.client.get("/api/tournaments/usec-summer-2026/")

        game_data = response.data["tournament_games"][0]
        self.assertEqual(mocked_now.call_count, 1)
        self.assertEqual(game_data["registration_state"], "open")
        self.assertTrue(game_data["is_registration_open"])

    @override_settings(IN_APP_PAYMENTS_ENABLED=True)
    def test_detail_query_count_does_not_grow_with_tournament_games(self):
        from registrations.tests.payment_settings import configure_test_payments

        configure_test_payments()
        second_game = Game.objects.create(name="League of Legends", slug="lol")
        TournamentGame.objects.create(
            tournament=self.published,
            game=second_game,
            main_roster_size=5,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(hours=1),
            registration_closes_at=timezone.now() + timedelta(days=2),
            registration_capacity=1,
            fee_amount=Decimal("50000.00"),
            fee_currency="VND",
        )

        # Tournament, all divisions, and one shared site-settings lookup.
        with self.assertNumQueries(3):
            response = self.client.get("/api/tournaments/usec-summer-2026/")

        self.assertEqual(response.status_code, status.HTTP_200_OK)
        self.assertEqual(len(response.data["tournament_games"]), 2)

    def test_full_game_reports_full_state(self):
        user = create_account(
            email="player@example.com",
            password="strong-password",
            first_name="Player",
            last_name="User",
        )
        Registration.objects.create(
            tournament_game=self.tournament_game,
            submitted_by=user,
            team_name="Full Team",
            status=Registration.Status.SUBMITTED,
            fee_amount_snapshot=Decimal("50000.00"),
            fee_currency_snapshot="VND",
        )

        response = self.client.get("/api/tournaments/usec-summer-2026/")

        self.assertEqual(
            response.data["tournament_games"][0]["registration_state"],
            "full",
        )
        self.assertFalse(response.data["tournament_games"][0]["is_registration_open"])
