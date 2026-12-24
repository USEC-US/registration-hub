from datetime import timedelta

from django.contrib import admin
from django.contrib.admin.sites import AdminSite
from django.contrib.auth.models import Group, Permission
from django.test import RequestFactory, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from accounts.tests.factories import create_account
from registrations.models import Registration
from tournaments.admin import GameAdmin, TournamentAdmin, TournamentGameInline
from tournaments.models import Game, Tournament, TournamentGame


class TournamentAdminAccessTests(TestCase):
    def test_direct_catalog_permissions_do_not_bypass_organizer_membership(self):
        staff_user = create_account(
            email="catalog-staff@example.com",
            password="strong-password",
            first_name="Catalog",
            last_name="Staff",
            is_staff=True,
        )
        staff_user.user_permissions.add(
            Permission.objects.get(
                content_type__app_label="tournaments", codename="view_game"
            ),
            Permission.objects.get(
                content_type__app_label="tournaments", codename="change_game"
            ),
        )
        game = Game.objects.create(name="Chess", slug="chess")
        request = RequestFactory().get("/admin/tournaments/game/")
        request.user = staff_user
        model_admin = GameAdmin(Game, AdminSite())

        self.assertFalse(model_admin.has_module_permission(request))
        self.assertFalse(model_admin.has_view_permission(request, game))
        self.assertFalse(model_admin.has_change_permission(request, game))

    def test_tournament_admin_exposes_tournament_game_inline(self):
        model_admin = TournamentAdmin(Tournament, AdminSite())
        inline = TournamentGameInline(Tournament, AdminSite())

        self.assertIn(TournamentGameInline, model_admin.inlines)
        self.assertIs(inline.model, TournamentGame)
        self.assertEqual(
            inline.fields,
            (
                "game",
                "main_roster_size",
                "substitute_limit",
                "registration_opens_at",
                "registration_closes_at",
                "registration_capacity",
                "fee_amount",
                "fee_currency",
            ),
        )


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class OrganizerNavigationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.organizer = create_account(is_staff=True)
        group = Group.objects.create(name="Organizers")
        group.permissions.add(
            *Permission.objects.filter(
                codename__in=(
                    "view_tournament",
                    "view_tournamentgame",
                    "view_registration",
                )
            )
        )
        cls.organizer.groups.add(group)
        cls.tournament = Tournament.objects.create(name="Summer", slug="summer")
        cls.empty = Tournament.objects.create(name="Empty", slug="empty")
        cls.divisions = []
        for index in range(4):
            cls.divisions.append(
                TournamentGame.objects.create(
                    tournament=cls.tournament if index < 2 else cls.empty,
                    game=Game.objects.create(
                        name=f"Game {index}", slug=f"game-{index}"
                    ),
                    main_roster_size=1,
                    registration_opens_at=timezone.now(),
                    registration_closes_at=timezone.now() + timedelta(days=1),
                    fee_amount=0,
                )
            )
        cls.registrations = [
            Registration.objects.create(
                tournament_game=cls.divisions[index % 2],
                status=status,
                fee_amount_snapshot=0,
                fee_currency_snapshot="VND",
            )
            for index, status in enumerate(Registration.Status.values)
        ]
        Registration.objects.create(
            tournament_game=cls.divisions[3],
            status=Registration.Status.SUBMITTED,
            fee_amount_snapshot=0,
            fee_currency_snapshot="VND",
        )
        cls.no_divisions = Tournament.objects.create(name="New", slug="new")

    def setUp(self):
        self.client.force_login(self.organizer)

    def test_counts_and_links_on_lists_and_detail_pages(self):
        tournament_admin = admin.site.get_model_admin(Tournament)
        division_admin = admin.site.get_model_admin(TournamentGame)
        request = RequestFactory().get("/admin/")
        request.user = self.organizer
        tournament = tournament_admin.get_queryset(request).get(pk=self.tournament.pk)
        division = division_admin.get_queryset(request).get(pk=self.divisions[0].pk)
        cases = (
            (
                Tournament,
                tournament,
                "division_count",
                2,
                "admin:tournaments_tournamentgame_changelist",
                {"tournament__id__exact": tournament.pk},
                {item.pk for item in self.divisions[:2]},
            ),
            (
                Tournament,
                tournament,
                "registration_count",
                6,
                "admin:registrations_registration_changelist",
                {"tournament_game__tournament__id__exact": tournament.pk},
                {item.pk for item in self.registrations},
            ),
            (
                TournamentGame,
                division,
                "registration_count",
                3,
                "admin:registrations_registration_changelist",
                {"tournament_game__id__exact": division.pk},
                {item.pk for item in self.registrations[::2]},
            ),
        )
        for model, obj, field, count, target, query, expected in cases:
            with self.subTest(model=model, field=field):
                model_admin = admin.site.get_model_admin(model)
                url = reverse(target, query=query)
                with self.assertNumQueries(0):
                    link = getattr(model_admin, field)(obj)
                self.assertHTMLEqual(link, f'<a href="{url}">{count}</a>')
                for page in (
                    reverse(f"admin:tournaments_{model._meta.model_name}_changelist"),
                    reverse(
                        f"admin:tournaments_{model._meta.model_name}_change",
                        args=[obj.pk],
                    ),
                ):
                    self.assertContains(self.client.get(page), link, html=True)
                response = self.client.get(url)
                self.assertEqual(response.status_code, 200)
                self.assertSetEqual(
                    {item.pk for item in response.context["cl"].result_list}, expected
                )

    def test_empty_and_unsaved_objects(self):
        request = RequestFactory().get("/admin/")
        request.user = self.organizer
        for model, pk, fields in (
            (
                Tournament,
                self.no_divisions.pk,
                ("division_count", "registration_count"),
            ),
            (TournamentGame, self.divisions[2].pk, ("registration_count",)),
        ):
            model_admin = admin.site.get_model_admin(model)
            obj = model_admin.get_queryset(request).get(pk=pk)
            for field in fields:
                with self.subTest(model=model, field=field), self.assertNumQueries(0):
                    self.assertIn(">0</a>", getattr(model_admin, field)(obj))
                    self.assertEqual(getattr(model_admin, field)(model()), "—")

    def test_filtered_registration_links_keep_permission_gates(self):
        url = reverse(
            "admin:registrations_registration_changelist",
            query={"tournament_game__id__exact": self.divisions[0].pk},
        )
        # Organizer membership alone is insufficient to read registrations.
        self.organizer.groups.get().permissions.remove(
            Permission.objects.get(codename="view_registration")
        )
        self.assertEqual(self.client.get(url).status_code, 403)
        # Direct model permission alone is also insufficient without membership.
        self.organizer.groups.clear()
        self.organizer.user_permissions.add(
            Permission.objects.get(codename="view_registration")
        )
        self.assertEqual(self.client.get(url).status_code, 403)

    def test_tournament_admin_form_sanitizes_cover_image_uploads(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        from tournaments.admin import TournamentAdminForm

        buf = BytesIO()
        Image.new("RGB", (32, 32), color=(20, 40, 60)).save(buf, format="PNG")
        valid_upload = SimpleUploadedFile(
            "my-cover.png",
            buf.getvalue() + b"TRAILING-POLYGLOT",
            content_type="image/png",
        )
        form = TournamentAdminForm(
            data={
                "name": "Winter",
                "slug": "winter",
                "transfer_content_template": self.tournament.transfer_content_template,
                "transfer_content_limit": self.tournament.transfer_content_limit,
            },
            files={"cover_image": valid_upload},
        )
        self.assertTrue(form.is_valid(), form.errors)
        cleaned = form.cleaned_data["cover_image"]
        self.assertNotEqual(cleaned.name, "my-cover.png")
        self.assertTrue(cleaned.name.endswith(".png"))
        self.assertNotIn(b"TRAILING-POLYGLOT", cleaned.read())

        svg_upload = SimpleUploadedFile(
            "bad.svg", b"<svg onload=alert(1)></svg>", content_type="image/svg+xml"
        )
        bad_form = TournamentAdminForm(
            data={
                "name": "Winter 2",
                "slug": "winter-2",
                "transfer_content_template": self.tournament.transfer_content_template,
                "transfer_content_limit": self.tournament.transfer_content_limit,
            },
            files={"cover_image": svg_upload},
        )
        self.assertFalse(bad_form.is_valid())
        self.assertIn("cover_image", bad_form.errors)

    def test_tournament_admin_form_accepts_mpo_camera_jpeg_as_single_frame_jpg(self):
        from io import BytesIO

        from django.core.files.uploadedfile import SimpleUploadedFile
        from PIL import Image

        from tournaments.admin import TournamentAdminForm

        mpo_buf = BytesIO()
        frame1 = Image.new("RGB", (24, 24), color=(10, 20, 30))
        frame2 = Image.new("RGB", (24, 24), color=(200, 100, 50))
        frame1.save(mpo_buf, format="MPO", save_all=True, append_images=[frame2])
        mpo_buf.seek(0)
        with Image.open(mpo_buf) as probe:
            self.assertEqual(probe.format, "MPO")
        mpo_upload = SimpleUploadedFile(
            "camera-photo.jpg", mpo_buf.getvalue(), content_type="image/jpeg"
        )
        form = TournamentAdminForm(
            data={
                "name": "MPO Event",
                "slug": "mpo-event",
                "transfer_content_template": self.tournament.transfer_content_template,
                "transfer_content_limit": self.tournament.transfer_content_limit,
            },
            files={"cover_image": mpo_upload},
        )
        self.assertTrue(form.is_valid(), form.errors)
        cleaned = form.cleaned_data["cover_image"]
        self.assertTrue(cleaned.name.endswith(".jpg"))
        with Image.open(BytesIO(cleaned.read())) as result:
            self.assertEqual(result.format, "JPEG")
            self.assertFalse(getattr(result, "is_animated", False))


class PaidDivisionAdminTests(TestCase):
    def setUp(self):
        self.client.force_login(
            create_account(
                email="root@example.com",
                password="strong-password",
                first_name="Root",
                last_name="User",
                is_staff=True,
                is_superuser=True,
            )
        )
        self.game = Game.objects.create(name="Chess", slug="chess")

    def add_tournament(self, *, roster=1, fee="50000", **tournament):
        prefix = "tournament_games"
        return self.client.post(
            reverse("admin:tournaments_tournament_add"),
            {
                "name": "Cup",
                "slug": "cup",
                "transfer_content_template": "{participant}",
                "transfer_content_limit": 100,
                f"{prefix}-TOTAL_FORMS": 1,
                f"{prefix}-INITIAL_FORMS": 0,
                f"{prefix}-0-game": self.game.pk,
                f"{prefix}-0-main_roster_size": roster,
                f"{prefix}-0-substitute_limit": 0,
                f"{prefix}-0-registration_opens_at_0": "2027-01-01",
                f"{prefix}-0-registration_opens_at_1": "08:00",
                f"{prefix}-0-registration_closes_at_0": "2027-02-01",
                f"{prefix}-0-registration_closes_at_1": "08:00",
                f"{prefix}-0-fee_amount": fee,
                f"{prefix}-0-fee_currency": "VND",
                **tournament,
            },
        )

    def test_long_tournament_name_is_fine_with_the_default_text(self):
        self.assertEqual(self.add_tournament(name="N" * 160).status_code, 302)

    def test_transfer_text_that_could_exceed_the_limit_is_refused(self):
        template = "{participant} {tournament_name}"
        # 14 reference + 64 in-game name or 5 team tag + 2 spaces leaves 20 or 79.
        for roster, name_length, saved in ((1, 20, True), (1, 21, False)):
            with self.subTest(roster=roster, name_length=name_length):
                response = self.add_tournament(
                    roster=roster,
                    name="N" * name_length,
                    transfer_content_template=template,
                )
                self.assertEqual(response.status_code, 302 if saved else 200)
                self.assertEqual(Tournament.objects.exists(), saved)
                if not saved:
                    self.assertContains(response, "can reach 101 characters")
                Tournament.objects.all().delete()
        for name_length, saved in ((79, True), (80, False)):
            with self.subTest(name_length=name_length):
                self.add_tournament(
                    roster=5,
                    name="N" * name_length,
                    transfer_content_template=template,
                )
                self.assertEqual(Tournament.objects.exists(), saved)
                Tournament.objects.all().delete()
        self.add_tournament(fee="0", name="N" * 160, transfer_content_template=template)
        self.assertTrue(Tournament.objects.exists())

    def test_editing_one_division_checks_the_transfer_text(self):
        tournament = Tournament.objects.create(
            name="N" * 60,
            slug="cup",
            transfer_content_template="{participant} {tournament_name}",
        )
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=self.game,
            main_roster_size=5,
            registration_opens_at=timezone.now(),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount=50000,
        )
        response = self.client.post(
            reverse("admin:tournaments_tournamentgame_change", args=[division.pk]),
            {
                "tournament": tournament.pk,
                "game": self.game.pk,
                "main_roster_size": 1,
                "substitute_limit": 0,
                "registration_opens_at_0": "2027-01-01",
                "registration_opens_at_1": "08:00",
                "registration_closes_at_0": "2027-02-01",
                "registration_closes_at_1": "08:00",
                "fee_amount": "50000",
                "fee_currency": "VND",
            },
        )
        self.assertContains(response, "can reach 140 characters")

    def test_date_mistakes_are_explained(self):
        response = self.add_tournament(
            starts_at_0="2027-03-02",
            starts_at_1="08:00",
            ends_at_0="2027-03-01",
            ends_at_1="08:00",
            **{
                "tournament_games-0-registration_closes_at_0": "2026-12-01",
            },
        )
        self.assertContains(response, "The tournament must start before it ends.")
        self.assertContains(response, "Registration must open before it closes.")
        self.assertNotContains(response, "Constraint")

    def test_capacity_cannot_drop_below_the_current_entries(self):
        tournament = Tournament.objects.create(name="Cup", slug="cup")
        division = TournamentGame.objects.create(
            tournament=tournament,
            game=self.game,
            main_roster_size=1,
            registration_capacity=8,
            registration_opens_at=timezone.now(),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount=0,
        )
        for status in ("SUBMITTED", "APPROVED", "REJECTED"):
            Registration.objects.create(
                tournament_game=division,
                status=status,
                fee_amount_snapshot=0,
                fee_currency_snapshot="VND",
            )

        def save(capacity):
            return self.client.post(
                reverse("admin:tournaments_tournamentgame_change", args=[division.pk]),
                {
                    "tournament": tournament.pk,
                    "game": self.game.pk,
                    "main_roster_size": 1,
                    "substitute_limit": 0,
                    "registration_opens_at_0": "2027-01-01",
                    "registration_opens_at_1": "08:00",
                    "registration_closes_at_0": "2027-02-01",
                    "registration_closes_at_1": "08:00",
                    "registration_capacity": capacity,
                    "fee_amount": "0",
                    "fee_currency": "VND",
                },
            )

        self.assertContains(save(1), "2 entries already hold a slot")
        self.assertEqual(save(2).status_code, 302)

    def test_fractional_fee_is_refused(self):
        response = self.add_tournament(fee="50000.55")
        self.assertContains(response, "Enter a whole number, without decimals.")
        self.assertFalse(Tournament.objects.exists())

    def test_login_page_without_next_lands_on_the_admin(self):
        self.client.logout()
        response = self.client.post(
            reverse("admin:login"),
            {"username": "root@example.com", "password": "strong-password"},
        )
        self.assertRedirects(response, "/admin/")
