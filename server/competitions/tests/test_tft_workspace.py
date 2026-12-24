from collections import defaultdict

from django.contrib.auth.models import Group, Permission
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from accounts.tests.factories import create_account
from competitions.admin_workspace import workspace_url
from competitions.models import (
    ChangeSet,
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    Stage,
)
from competitions.tests import (
    test_tft_games,
    test_tft_handoffs,
    test_tft_lifecycle,
    test_tft_rotations,
)
from competitions.tft_commands import (
    tft_standings,
)


@override_settings(
    STORAGES={
        "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
        "staticfiles": {
            "BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"
        },
    }
)
class TftWorkspaceTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision
    _published = test_tft_games.TftGameTests._published
    _seats = test_tft_games.TftGameTests._seats
    _record = test_tft_games.TftGameTests._record
    _game = test_tft_games.TftGameTests._game
    _play = test_tft_rotations.TftRotationTests._play
    _generate = test_tft_rotations.TftRotationTests._generate
    _publish_rotation = test_tft_rotations.TftRotationTests._publish_rotation
    _through_rotation = test_tft_rotations.TftRotationTests._through_rotation
    _transition = test_tft_lifecycle.TftLifecycleTests._transition
    _withdraw_from = test_tft_lifecycle.TftLifecycleTests._withdraw_from
    _handoff_tft = test_tft_handoffs.TftHandoffTests._tft
    _stage_one = test_tft_handoffs.TftHandoffTests._stage_one
    _save_draw = test_tft_handoffs.TftHandoffTests._save_draw
    _publish = test_tft_handoffs.TftHandoffTests._publish
    _handoff_play = test_tft_handoffs.TftHandoffTests._play
    _record_open = test_tft_handoffs.TftHandoffTests._record_open
    _key = staticmethod(test_tft_handoffs.TftHandoffTests._key)
    _lobbies = test_tft_handoffs.TftHandoffTests._lobbies

    def _url(self, name, *args):
        return reverse(
            f"admin:competitions_tft_{name}", args=[self.competition.pk, *args]
        )

    def _workspace(self, stage=None, tab="bracket"):
        stage = stage or self.competition.stages.get(sequence=1)
        return self.client.get(
            workspace_url(self.competition.pk, tab, stage_id=stage.pk)
        )

    def _setup_url(self):
        return reverse(
            "admin:competitions_competition_configure_detail",
            args=[self.competition.pk],
        )

    def _data(self, **overrides):
        return {
            "expected_revision": self._revision(),
            "name": "Lobbies",
            "format": "TFT",
            "tft_game_count": 6,
            "tft_reseed_interval": "",
            "tft_placement_method": "SNAKE",
            "tft_points": "8, 7, 6, 5, 4, 3, 2, 1",
            "tft_advancement_mode": "",
            "tft_tiebreak_preset": "SIMPLE",
            "advancement_count": "",
        } | overrides

    def _open_reason(self, text="Scorer swapped two players."):
        return {"internal_reason": text}

    # Stage form

    def test_tft_is_offered_only_for_individual_divisions(self):
        self._competition(8)
        self.client.force_login(self.actor)
        response = self.client.get(self._setup_url())
        self.assertIn(
            "TFT", dict(response.context_data["form"].fields["format"].choices)
        )
        self.division.main_roster_size = 5
        self.division.save()
        response = self.client.get(self._setup_url())
        self.assertNotIn(
            "TFT", dict(response.context_data["form"].fields["format"].choices)
        )

    def test_stage_form_shows_defaults_and_saves_them(self):
        self._competition(8)
        self.client.force_login(self.actor)
        form = self.client.get(self._setup_url()).context_data["form"]
        self.assertEqual(form["tft_points"].value(), "8, 7, 6, 5, 4, 3, 2, 1")
        self.assertEqual(form["tft_placement_method"].value(), "SNAKE")
        self.assertEqual(form["tft_tiebreak_preset"].value(), "SIMPLE")
        response = self.client.post(self._setup_url(), self._data())
        self.assertEqual(
            response.status_code,
            302,
            response.context_data["form"].errors if response.status_code == 200 else "",
        )
        stage = self.competition.stages.get()
        self.assertEqual(stage.format, Stage.Format.TFT)
        self.assertEqual(stage.tft_points, [8, 7, 6, 5, 4, 3, 2, 1])
        self.assertEqual(stage.tft_game_count, 6)
        self.assertIsNone(stage.tft_reseed_interval)
        self.assertFalse(stage.tft_carry_points)
        # Editing shows what was saved.
        form = self.client.get(self._setup_url()).context_data["form"]
        self.assertEqual(form["tft_game_count"].value(), 6)
        self.assertEqual(form["tft_points"].value(), "8, 7, 6, 5, 4, 3, 2, 1")

    def test_stage_form_surfaces_rule_errors_without_saving(self):
        self._competition(8)
        self.client.force_login(self.actor)
        cases = {
            "Points must be eight whole numbers": {
                "tft_points": "1, 2, 3, 4, 5, 6, 7, 8"
            },
            "Enter eight whole numbers": {"tft_points": "8, seven, 6, 5, 4, 3, 2, 1"},
            "Per-lobby advancement cannot reseed": {
                "tft_advancement_mode": "PER_LOBBY",
                "advancement_count": 2,
                "tft_reseed_interval": 3,
            },
            "Reseed interval must be fewer": {"tft_reseed_interval": 6},
        }
        for message, overrides in cases.items():
            with self.subTest(message):
                response = self.client.post(self._setup_url(), self._data(**overrides))
                self.assertContains(response, message)
        self.assertFalse(self.competition.stages.exists())

    def test_unsplittable_player_count_is_flagged_before_seeding(self):
        self._competition(10)
        self._tft()
        self.client.force_login(self.actor)
        entrants_url = reverse(
            "admin:competitions_competition_entrants_detail",
            args=[self.competition.pk],
        )
        working = "6 to 8, 12 to 16, or 18 or more players"
        warning = "10 players cannot be split into lobbies of 6 to 8"
        for response in (
            self._workspace(tab="setup"),
            self.client.get(self._setup_url()),
        ):
            self.assertContains(response, warning)
            self.assertContains(response, working)
        self.assertContains(self.client.get(entrants_url), working)

    def test_working_player_count_has_no_warning(self):
        self._competition(12)
        self._tft()
        self.client.force_login(self.actor)
        self.assertNotContains(self._workspace(tab="setup"), "cannot be split")

    def test_stage_form_rejects_tft_for_team_division(self):
        self._competition(8)
        self.division.main_roster_size = 5
        self.division.save()
        self.client.force_login(self.actor)
        response = self.client.post(self._setup_url(), self._data())
        self.assertEqual(response.status_code, 200)
        self.assertFalse(self.competition.stages.exists())

    def test_advancement_cap_is_tft_wide_only_for_tft(self):
        from competitions.forms import CompetitionSetupForm

        def top(format_):
            form = CompetitionSetupForm(
                {"format": format_}, individual=True, is_final=False
            )
            return max(
                v for v, _ in form.fields["advancement_count"].choices if v != ""
            )

        self.assertEqual(top("TFT"), 1024)
        self.assertEqual(top("SINGLE_ELIMINATION"), 256)

    def test_carried_points_warning_on_workspace_and_form(self):
        self._competition(14)
        self._tft(points=[8, 7, 6, 5, 4, 3, 2, 1])
        self._tft(2, carry_points=True, points=[10, 8, 6, 5, 4, 3, 2, 1])
        self.client.force_login(self.actor)
        second = self.competition.stages.get(sequence=2)
        response = self.client.get(self._setup_url() + f"?stage={second.pk}")
        self.assertContains(response, "Carried points mix different points tables")
        response = self._workspace(second)
        self.assertContains(response, "Carried points mix different points tables")
        first = self.competition.stages.get(sequence=1)
        self.assertNotContains(
            self._workspace(first), "Carried points mix different points tables"
        )

    # Workspace

    def test_workspace_shows_rotation_one_lobbies_and_publish_gating(self):
        self._competition(14)
        self._tft(game_count=4, reseed_interval=2)
        self.client.force_login(self.actor)
        draw_url = reverse(
            "admin:competitions_competition_draw_detail", args=[self.competition.pk]
        )
        response = self.client.post(draw_url, {"expected_revision": self._revision()})
        self.assertEqual(
            response.status_code, 302, getattr(response, "context_data", "")
        )
        response = self._workspace()
        self.assertContains(response, "Rotation 1")
        self.assertContains(response, "Lobby 1")
        self.assertContains(response, "Lobby 2")
        self.assertContains(response, "Private preview")
        self.assertContains(response, "Publish saved draw")
        self.assertNotContains(response, "Generate next TFT rotation")
        self.assertNotContains(response, "Publish saved TFT rotation")
        self.assertNotContains(response, "Record game")
        publish_url = reverse(
            "admin:competitions_competition_publish_detail", args=[self.competition.pk]
        )
        self.client.post(publish_url, {"expected_revision": self._revision()})
        draw = self.competition.stages.get().draws.get(state="PUBLISHED")
        response = self._workspace()
        self.assertContains(response, "Record game")
        self.assertNotContains(response, "Generate next TFT rotation")
        self._play(draw, 1)
        self.assertNotContains(self._workspace(), "Generate next TFT rotation")
        self._play(draw, 2)
        response = self._workspace()
        self.assertContains(response, "Generate next TFT rotation")
        self.assertNotContains(response, "Publish saved TFT rotation")
        generate = self.client.post(
            self._url("rotation_generate", draw.stage_id),
            {"expected_revision": self._revision()},
        )
        self.assertEqual(generate.status_code, 302)
        response = self._workspace()
        self.assertContains(response, "Publish saved TFT rotation")
        self.assertContains(response, "Rotation 2")
        publish = self.client.post(
            self._url("rotation_publish", draw.stage_id),
            {"expected_revision": self._revision()},
        )
        self.assertEqual(publish.status_code, 302)
        self.assertEqual(
            draw.rotations.get(number=2).state, LobbyRotation.State.PUBLISHED
        )
        response = self._workspace()
        # The success banner repeats the title, so check the links themselves.
        self.assertNotContains(response, self._url("rotation_publish", draw.stage_id))
        self.assertNotContains(response, self._url("rotation_generate", draw.stage_id))

    def test_publish_without_draft_rotation_shows_error(self):
        draw = self._published(14, game_count=4, reseed_interval=2)
        self.client.force_login(self.actor)
        response = self.client.post(
            self._url("rotation_publish", draw.stage_id),
            {"expected_revision": self._revision()},
        )
        self.assertContains(response, "Generate a private re-seed")
        response = self.client.post(
            self._url("rotation_generate", draw.stage_id),
            {"expected_revision": self._revision()},
        )
        self.assertContains(response, "Record every game of the current rotation")

    def test_stale_draft_rotation_hides_publish(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        draft = self._generate(draw)
        self.client.force_login(self.actor)
        self.assertContains(self._workspace(), "Publish saved TFT rotation")
        LobbyRotation.objects.filter(pk=draft.pk).update(source_fingerprint="old")
        response = self._workspace()
        self.assertNotContains(response, "Publish saved TFT rotation")
        self.assertContains(response, "Standings changed since this rotation was drawn")
        self.assertContains(response, "Regenerate")

    def test_standings_tab_lists_ranked_players(self):
        draw = self._published(14, game_count=2)
        self._play(draw, 1)
        self.client.force_login(self.actor)
        response = self._workspace(tab="standings")
        top = tft_standings(draw)[0]
        name = draw.entries.get(pk=top.entry_id).entrant.display_name
        self.assertContains(response, name)
        self.assertContains(response, "Standings")

    # Game entry

    def test_game_form_previews_shifted_recorded_placement(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        self.client.force_login(self.actor)
        response = self.client.get(self._url("game_record", game.pk))
        seats = self._seats(game)
        self.assertEqual(len(seats), 7)
        form = response.context_data["form"]
        for seat in seats:
            self.assertIn(f"seat_{seat.pk}", form.fields)
        self.assertContains(response, "1 — recorded 2, 7 pts")
        self.assertContains(response, "7 — recorded 8, 1 pts")
        self.assertNotContains(response, "recorded 1,")

    def test_posting_game_form_records_placements(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        seats = self._seats(game)
        self.client.force_login(self.actor)
        data = {
            "expected_revision": self._revision(),
            **{f"seat_{s.pk}": i for i, s in enumerate(seats, 1)},
        }
        response = self.client.post(self._url("game_record", game.pk), data)
        self.assertEqual(
            response.status_code,
            302,
            response.context_data["form"].errors if response.status_code == 200 else "",
        )
        game.refresh_from_db()
        self.assertIsNotNone(game.recorded_at)
        self.assertEqual(
            dict(game.placements.values_list("seat_id", "in_game_placement")),
            {s.pk: i for i, s in enumerate(seats, 1)},
        )
        response = self._workspace()
        self.assertContains(response, "in-game 1, recorded 2, 7 pts")
        self.assertContains(response, "Correct game")

    def test_game_form_rejects_duplicates_and_command_errors(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        seats = self._seats(game)
        self.client.force_login(self.actor)
        data = {
            "expected_revision": self._revision(),
            **{f"seat_{s.pk}": i for i, s in enumerate(seats, 1)},
        }
        data[f"seat_{seats[1].pk}"] = 1
        response = self.client.post(self._url("game_record", game.pk), data)
        self.assertContains(response, "Place every seated player exactly once, 1 to 7.")
        self.assertFalse(GamePlacement.objects.exists())
        later = self._game(draw, 2)
        later_seats = self._seats(later)
        response = self.client.post(
            self._url("game_record", later.pk),
            {
                "expected_revision": self._revision(),
                **{f"seat_{s.pk}": i for i, s in enumerate(later_seats, 1)},
            },
        )
        self.assertContains(response, "Record the previous game in this lobby first.")
        self.assertFalse(GamePlacement.objects.exists())

    def test_game_belongs_to_competition(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        self.client.force_login(self.actor)
        wrong = reverse(
            "admin:competitions_tft_game_record",
            args=[self.competition.pk + 99, game.pk],
        )
        self.assertEqual(self.client.get(wrong).status_code, 404)

    # Corrections

    def _correct_data(self, game, order):
        return {
            "expected_revision": self._revision(),
            **{f"seat_{s.pk}": i for i, s in enumerate(order, 1)},
        }

    def test_correction_confirm_lists_impact_and_requires_reason(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        draft = self._generate(draw)
        game = self._game(draw, 1)
        recorded = [p.seat for p in game.placements.order_by("in_game_placement")]
        self.client.force_login(self.actor)
        url = self._url("game_correct", game.pk)
        form = self.client.get(url).context_data["form"]
        self.assertEqual(
            [form[f"seat_{s.pk}"].value() for s in recorded], [1, 2, 3, 4, 5, 6, 7, 8]
        )
        response = self.client.post(url, self._correct_data(game, recorded[::-1]))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Review this correction")
        self.assertContains(response, "Standings changes")
        self.assertContains(response, "Rotation 2")
        self.assertContains(response, "replaced")
        token = response.context_data["token"]
        self.assertEqual(
            [r["label"] for r in response.context_data["tft_impact"]["superseded"]],
            [f"{draw.stage.name} · Rotation 2, version 1"],
        )
        before = dict(game.placements.values_list("seat_id", "in_game_placement"))
        response = self.client.post(url, {"token": token, "internal_reason": "  "})
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "This field is required")
        self.assertContains(response, "Standings changes")
        self.assertEqual(
            dict(game.placements.values_list("seat_id", "in_game_placement")), before
        )
        response = self.client.post(
            url, {"token": token, "internal_reason": "Scorer swapped players."}
        )
        self.assertEqual(response.status_code, 302)
        self.assertNotEqual(
            dict(game.placements.values_list("seat_id", "in_game_placement")), before
        )
        change = ChangeSet.objects.get(kind="tft_game_corrected")
        self.assertEqual(change.internal_reason, "Scorer swapped players.")
        draft.refresh_from_db()
        self.assertEqual(draft.state, LobbyRotation.State.SUPERSEDED)

    def test_correction_with_unchanged_placements_is_refused(self):
        draw = self._published(14, game_count=2)
        self._play(draw, 1)
        game = self._game(draw, 1)
        recorded = [p.seat for p in game.placements.order_by("in_game_placement")]
        self.client.force_login(self.actor)
        response = self.client.post(
            self._url("game_correct", game.pk), self._correct_data(game, recorded)
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Nothing to correct.")

    def test_correction_of_unrecorded_game_shows_error(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        self.client.force_login(self.actor)
        response = self.client.get(self._url("game_correct", game.pk))
        self.assertEqual(response.status_code, 404)

    def test_correction_impact_lists_handoff_retirements(self):
        draw = self._stage_one(
            14, game_count=1, advancement_mode="OVERALL", advancement_count=8
        )
        self._handoff_play(draw, defaultdict(int))
        from competitions.handoff_commands import generate_next_stage_draw

        stage_two = self.competition.stages.get(sequence=2)
        generate_next_stage_draw(
            actor=self.actor, stage_id=stage_two.pk, expected_revision=self._revision()
        )
        successor = self._publish(2)
        self._handoff_play(successor, defaultdict(int))
        game = LobbyGame.objects.get(
            lobby__rotation__draw=draw, lobby__number=1, number=1
        )
        recorded = [p.seat for p in game.placements.order_by("in_game_placement")]
        self.client.force_login(self.actor)
        response = self.client.post(
            self._url("game_correct", game.pk),
            self._correct_data(game, recorded[::-1]),
        )
        self.assertContains(response, "Review this correction")
        self.assertContains(response, "Downstream draws leaving the active competition")
        self.assertContains(response, f"{stage_two.name} · Lobby 1 · Game 1")
        self.assertContains(response, "Qualification: changed")

    # Targeted move

    def test_move_button_only_on_the_short_lobby_with_a_candidate(self):
        draw = self._published(13, game_count=2)
        self.client.force_login(self.actor)
        lobby_one = self._game(draw, 1, lobby=1).lobby
        lobby_two = self._game(draw, 1, lobby=2).lobby
        # 7 + 6: nobody is short yet.
        self.assertNotContains(self._workspace(), self._url("move", lobby_two.pk))
        self._withdraw_from(draw, 2)
        response = self._workspace()
        self.assertContains(response, self._url("move", lobby_two.pk))
        self.assertNotContains(response, self._url("move", lobby_one.pk))
        self.assertContains(response, "Move a player here")

    def test_move_confirm_page_and_apply(self):
        draw = self._published(13, game_count=2)
        self._withdraw_from(draw, 2)
        lobby = self._game(draw, 1, lobby=2).lobby
        mover = self._seats(self._game(draw, 1))[-1]
        self.client.force_login(self.actor)
        url = self._url("move", lobby.pk)
        response = self.client.get(url)
        self.assertContains(response, mover.entry.entrant.display_name)
        self.assertContains(response, "from lobby 1 to lobby 2")
        self.assertEqual(
            list(response.context_data["form"].fields),
            ["expected_revision", "internal_reason"],
        )
        response = self.client.post(
            url,
            {"expected_revision": self._revision(), "internal_reason": "Fill lobby"},
        )
        self.assertEqual(response.status_code, 302)
        change = ChangeSet.objects.get(kind="tft_seat_moved")
        self.assertEqual(change.internal_reason, "Fill lobby")
        self.assertNotContains(self._workspace(), url)

    def test_move_without_candidate_redirects_with_message(self):
        draw = self._published(13, game_count=2)
        lobby = self._game(draw, 1, lobby=2).lobby
        self.client.force_login(self.actor)
        response = self.client.get(self._url("move", lobby.pk))
        self.assertEqual(response.status_code, 302)
        self.assertEqual(ChangeSet.objects.filter(kind="tft_seat_moved").count(), 0)

    # Waiting reason

    def test_blocked_reason_when_a_lobby_cannot_fill_its_cutoff(self):
        draw = self._stage_one(
            14, game_count=2, advancement_mode="PER_LOBBY", advancement_count=3
        )
        self._handoff_play(draw, defaultdict(int))
        second = self.competition.stages.get(sequence=2)
        self.client.force_login(self.actor)
        self.assertContains(self._workspace(second), "Ready for a saved random draw")
        for entrant_id in self._lobbies(draw)[0][:5]:
            CompetitionEntrant.objects.filter(pk=entrant_id).update(
                status=CompetitionEntrant.Status.WITHDRAWN
            )
        response = self._workspace(second)
        self.assertContains(response, "could not fill its cutoff")
        self.assertNotContains(response, "Ready for a saved random draw")
        self.assertNotContains(response, "Generate next stage draw")

    # Permissions

    def test_non_organizers_get_403_on_every_tft_view(self):
        draw = self._published(13, game_count=4, reseed_interval=2)
        self._play(draw, 1)
        game = self._game(draw, 1)
        lobby = game.lobby
        limited = create_account(
            email="limited@example.com", password="strong-password", is_staff=True
        )
        limited.user_permissions.add(
            Permission.objects.get(codename="view_competition")
        )
        urls = [
            self._url("rotation_generate", draw.stage_id),
            self._url("rotation_publish", draw.stage_id),
            self._url("game_record", self._game(draw, 2).pk),
            self._url("game_correct", game.pk),
            self._url("move", lobby.pk),
        ]
        self.client.force_login(limited)
        for url in urls:
            with self.subTest(url=url):
                self.assertEqual(self.client.get(url).status_code, 403)
                self.assertEqual(
                    self.client.post(
                        url, {"expected_revision": self._revision()}
                    ).status_code,
                    403,
                )
        self.assertFalse(ChangeSet.objects.filter(kind="tft_game_corrected").exists())
        csrf = Client(enforce_csrf_checks=True)
        csrf.force_login(self.actor)
        for url in urls:
            with self.subTest(url=url, csrf=True):
                self.assertEqual(
                    csrf.post(url, {"expected_revision": self._revision()}).status_code,
                    403,
                )

    def test_lobbies_and_standings_need_match_view_permission(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        self._generate(draw)
        viewer = create_account(
            email="viewer@example.com", password="strong-password", is_staff=True
        )
        viewer.user_permissions.add(Permission.objects.get(codename="view_competition"))
        viewer.groups.add(Group.objects.get_or_create(name="Organizers")[0])
        self.client.force_login(viewer)
        for tab in ("bracket", "standings"):
            response = self._workspace(tab=tab)
            self.assertEqual(response.status_code, 200)
            for text in ("Lobby 1", "Rotation 2", "TFT standings", "Private preview"):
                self.assertNotContains(response, text)
        viewer.user_permissions.add(Permission.objects.get(codename="view_match"))
        self.client.force_login(viewer)
        response = self._workspace()
        self.assertContains(response, "Lobby 1")
        self.assertContains(response, "Rotation 2")
        self.assertContains(self._workspace(tab="standings"), "TFT standings")
        for text in ("Record game", "Correct game", "Publish saved TFT rotation"):
            self.assertNotContains(response, text)

    def test_non_tft_stage_returns_404_on_rotation_views(self):
        self._competition(8)
        from competitions.tests.test_tft_plan import TftPlanTests

        stage = TftPlanTests._elimination(self, 1)
        self.client.force_login(self.actor)
        url = self._url("rotation_generate", stage.pk)
        self.assertEqual(self.client.get(url).status_code, 404)
