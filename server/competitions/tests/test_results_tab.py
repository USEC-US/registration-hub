from django.contrib.auth.models import Permission
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from competitions.admin_results import (
    match_rows,
    ready_game_ids,
    recorded_rows,
    results_context,
    tft_blocks,
)
from competitions.admin_workspace import tft_workspace, workspace_url
from competitions.commands import finalize_match
from competitions.models import Competition, Match
from competitions.tests import (
    test_commands,
    test_round_robin_commands,
    test_tft_games,
    test_workspace,
)


def _finish(match, actor, competition):
    competition.refresh_from_db()
    return finalize_match(
        actor=actor,
        match_id=match.pk,
        expected_revision=competition.revision,
        outcome=Match.Outcome.PLAYED,
        side_one_score=2,
        side_two_score=0,
    )


class ResultsRowsTests(TestCase):
    setUpTestData = classmethod(
        test_workspace.CompetitionWorkspaceTests.setUpTestData.__func__
    )
    setUp = test_workspace.CompetitionWorkspaceTests.setUp
    _draft = test_workspace.CompetitionWorkspaceTests._draft

    def _pending(self, draw):
        return Match.objects.get(
            round__draw=draw, round__number=1, status=Match.Status.PENDING
        )

    def test_only_recordable_matches_are_rows(self):
        _, draw = self._draft(published=True)
        pending = self._pending(draw)
        rows = match_rows(draw, self.organizer)
        self.assertEqual([row["id"] for row in rows], [pending.pk])
        self.assertTrue(rows[0]["editable"])
        self.assertEqual(rows[0]["series_label"], "Best of 3")
        self.assertEqual(rows[0]["series_length"], 3)
        slots = {s.position: s.resolved_entry_id for s in pending.slots.all()}
        self.assertEqual(
            [(side["position"], side["entry_id"]) for side in rows[0]["sides"]],
            [(1, slots[1]), (2, slots[2])],
        )
        self.assertEqual(
            rows[0]["save_url"],
            reverse(
                "admin:competitions_results_match_save",
                args=[draw.stage.competition_id, pending.pk],
            ),
        )

    def test_unpublished_draw_has_no_rows(self):
        _, draw = self._draft()
        self.assertEqual(match_rows(draw, self.organizer), [])

    def test_viewer_rows_are_read_only(self):
        _, draw = self._draft(published=True)
        self.viewer.user_permissions.set(
            Permission.objects.filter(codename="view_match")
        )
        row = match_rows(draw, self.viewer)[0]
        self.assertFalse(row["editable"])
        self.assertIsNone(row["save_url"])

    def test_recorded_rows_are_newest_first_with_correction_link(self):
        competition, draw = self._draft(published=True)
        first = self._pending(draw)
        _finish(first, self.organizer, competition)
        final = Match.objects.get(round__draw=draw, round__number=2)
        _finish(final, self.organizer, competition)
        rows = recorded_rows(draw, self.organizer)
        self.assertEqual([row["kind"] for row in rows], ["match", "match"])
        self.assertEqual(
            [row["correct_url"] for row in rows],
            [
                reverse("admin:competitions_match_correct_detail", args=[pk])
                for pk in (final.pk, first.pk)
            ],
        )
        self.assertIn("2–0", rows[0]["label"])

    def test_note_when_nothing_is_ready(self):
        competition, draw = self._draft(published=True)
        _finish(self._pending(draw), self.organizer, competition)
        _finish(
            Match.objects.get(round__draw=draw, round__number=2),
            self.organizer,
            competition,
        )
        context = results_context(competition, draw.stage, draw, self.organizer)
        self.assertEqual(context["result_matches"], [])
        self.assertEqual(
            context["results_note"],
            "No results are waiting. The next step is on the Bracket & matches tab.",
        )


class ResultsGroupRowsTests(TestCase):
    setUp = test_round_robin_commands.RoundRobinCommandTests.setUp
    _registration = test_round_robin_commands.RoundRobinCommandTests._registration
    configure = test_round_robin_commands.RoundRobinCommandTests.configure
    setup_stage = test_round_robin_commands.RoundRobinCommandTests.setup_stage
    choose = test_round_robin_commands.RoundRobinCommandTests.choose
    draw = test_round_robin_commands.RoundRobinCommandTests.draw
    publish = test_round_robin_commands.RoundRobinCommandTests.publish

    def test_group_stage_lists_every_group_with_its_name(self):
        self.configure()
        self.choose()
        self.draw()
        draw = self.publish()
        rows = match_rows(draw, self.actor)
        self.assertEqual({row["group_name"] for row in rows}, {"A", "B"})
        self.assertEqual(
            len(rows),
            Match.objects.filter(round__draw=draw, status=Match.Status.PENDING).count(),
        )


class ResultsQueryTests(TestCase):
    setUp = test_commands.CompetitionCommandTests.setUp
    _registration = test_commands.CompetitionCommandTests._registration

    def _bracket(self, size):
        from datetime import timedelta

        from django.utils import timezone

        from competitions.commands import (
            configure_elimination,
            create_competition,
            publish_draw,
            save_elimination_draw,
            select_entrants,
        )
        from registrations.models import Registration, RegistrationMember
        from tournaments.models import TournamentGame

        division = TournamentGame.objects.create(
            tournament=self.division.tournament,
            game=self.division.game.__class__.objects.create(
                name=f"Game {size}", slug=f"game-{size}"
            ),
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=timezone.now() - timedelta(days=1),
            registration_closes_at=timezone.now() + timedelta(days=1),
            fee_amount="0.00",
            fee_currency="VND",
        )
        registrations = []
        for index in range(size):
            registration = Registration.objects.create(
                tournament_game=division,
                status=Registration.Status.APPROVED,
                fee_amount_snapshot="0.00",
                fee_currency_snapshot="VND",
            )
            RegistrationMember.objects.create(
                registration=registration,
                gamer_tag_snapshot=f"Team {size}-{index}",
                is_captain=True,
                display_order=1,
            )
            registrations.append(registration)
        competition = create_competition(
            actor=self.actor, tournament_game_id=division.pk
        )

        def revision():
            competition.refresh_from_db()
            return competition.revision

        configure_elimination(
            format="SINGLE_ELIMINATION",
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=revision(),
            name="Bracket",
            default_series_length=3,
        )
        entrants = select_entrants(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=revision(),
            registration_ids=[r.pk for r in registrations],
        )
        save_elimination_draw(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=revision(),
            entrant_order=[e.pk for e in entrants],
        )
        draw = publish_draw(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=revision(),
        )
        competition.refresh_from_db()
        return competition, draw

    def _queries(self, size):
        competition, draw = self._bracket(size)
        with CaptureQueriesContext(connection) as queries:
            context = results_context(competition, draw.stage, draw, self.actor)
        self.assertEqual(len(context["result_matches"]), size // 2)
        return len(queries)

    def test_row_queries_do_not_grow_with_matches(self):
        self.assertEqual(self._queries(4), self._queries(8))


class ResultsTftRowsTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision
    _published = test_tft_games.TftGameTests._published
    _seats = test_tft_games.TftGameTests._seats
    _record = test_tft_games.TftGameTests._record
    _game = test_tft_games.TftGameTests._game

    def test_ready_games_match_tft_workspace_record_links(self):
        draw = self._published(16)
        self._record(self._game(draw, 1, lobby=1))
        expected = {
            game["id"]
            for rotation in tft_workspace(draw, actor=self.actor)["rotations"]
            for lobby in rotation["lobbies"]
            for game in lobby["games"]
            if game["record_url"]
        }
        self.assertEqual(ready_game_ids(draw), expected)
        blocks = tft_blocks(draw, self.actor)
        self.assertEqual(
            {block["lobby_number"]: block["game_number"] for block in blocks},
            {1: 2, 2: 1},
        )
        first = next(block for block in blocks if block["lobby_number"] == 2)
        self.assertEqual(len(first["seats"]), 8)
        self.assertEqual(first["shift"], 0)
        self.assertTrue(first["editable"])

    def test_recorded_tft_game_is_listed_with_correction_link(self):
        draw = self._published(16)
        game = self._game(draw, 1, lobby=1)
        self._record(game)
        rows = recorded_rows(draw, self.actor)
        self.assertEqual([row["kind"] for row in rows], ["tft"])
        self.assertEqual(
            rows[0]["correct_url"],
            reverse(
                "admin:competitions_tft_game_correct",
                args=[self.competition.pk, game.pk],
            ),
        )
        self.assertIn("Lobby 1 · Game 1", rows[0]["label"])


class ResultsTabTests(TestCase):
    setUpTestData = classmethod(
        test_workspace.CompetitionWorkspaceTests.setUpTestData.__func__
    )
    setUp = test_workspace.CompetitionWorkspaceTests.setUp
    _draft = test_workspace.CompetitionWorkspaceTests._draft
    _grant_viewer = test_workspace.CompetitionWorkspaceTests._grant_viewer

    def test_results_tab_lists_ready_match_form(self):
        competition, draw = self._draft(published=True)
        match = Match.objects.get(
            round__draw=draw, round__number=1, status=Match.Status.PENDING
        )
        response = self.client.get(workspace_url(competition.pk, "results"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'id="cw-result-match-%d"' % match.pk)
        self.assertContains(
            response,
            reverse(
                "admin:competitions_results_match_save",
                args=[competition.pk, match.pk],
            ),
        )
        self.assertContains(response, "wins by forfeit")
        self.assertContains(response, 'id="cw-results-pending"')
        self.assertContains(response, 'id="cw-results-note"')

    def test_tab_is_listed_only_with_a_published_draw(self):
        competition, _ = self._draft()
        labels = [
            tab["label"]
            for tab in self.client.get(workspace_url(competition.pk)).context["tabs"]
        ]
        self.assertNotIn("Results", labels)
        self.assertEqual(
            self.client.get(workspace_url(competition.pk, "results")).status_code,
            404,
        )

    def test_tab_is_listed_after_bracket_when_published(self):
        competition, _ = self._draft(published=True)
        labels = [
            tab["label"]
            for tab in self.client.get(workspace_url(competition.pk)).context["tabs"]
        ]
        self.assertEqual(labels[:2], ["Bracket & matches", "Results"])

    def test_viewer_sees_rows_without_forms(self):
        competition, _ = self._draft(published=True)
        self._grant_viewer("view_competition", "view_match")
        response = self.client.get(workspace_url(competition.pk, "results"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Best of 3")
        self.assertNotContains(response, "hx-post")

    def test_ended_competition_rows_are_read_only(self):
        competition, draw = self._draft(published=True)
        Competition.objects.filter(pk=competition.pk).update(
            ended_at=timezone.now(), ended_stage=draw.stage
        )
        response = self.client.get(workspace_url(competition.pk, "results"))
        self.assertEqual(response.status_code, 200)
        self.assertNotContains(response, "hx-post")


class ResultsTftTabTests(TestCase):
    setUp = test_tft_games.TftGameTests.setUp
    _registration = test_tft_games.TftGameTests._registration
    _competition = test_tft_games.TftGameTests._competition
    _tft = test_tft_games.TftGameTests._tft
    _revision = test_tft_games.TftGameTests._revision
    _published = test_tft_games.TftGameTests._published

    def test_tft_tab_shows_placement_inputs_and_shift_note(self):
        self._published(14)
        self.client.force_login(self.actor)
        response = self.client.get(workspace_url(self.competition.pk, "results"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'name="seat_', count=14)
        self.assertContains(response, "Recorded placement is in-game placement + 1.")
