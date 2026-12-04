from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db.models import F
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.tests.factories import create_account
from competitions.commands import finalize_match
from competitions.models import Competition, Match
from competitions.tests import (
    test_commands,
    test_results_tab,
    test_tft_checkmate,
    test_tft_games,
)


class ResultsSaveTests(TestCase):
    _registration = test_commands.CompetitionCommandTests._registration
    _bracket = test_results_tab.ResultsQueryTests._bracket

    def setUp(self):
        test_commands.CompetitionCommandTests.setUp(self)
        self.client.force_login(self.actor)

    def _first_round(self, draw):
        return list(
            Match.objects.filter(
                round__draw=draw, round__number=1, status=Match.Status.PENDING
            ).order_by("number")
        )

    def _post(self, competition, match, **data):
        slots = {s.position: s.resolved_entry_id for s in match.slots.all()}
        return self.client.post(
            reverse(
                "admin:competitions_results_match_save",
                args=[competition.pk, match.pk],
            ),
            {
                "entry_one": slots[1],
                "entry_two": slots[2],
                "series_length": 3,
                "result": "PLAYED",
                **data,
            },
            HTTP_HX_REQUEST="true",
        )

    def test_played_result_is_recorded_and_next_match_appears(self):
        competition, draw = self._bracket(3)
        (match,) = self._first_round(draw)
        response = self._post(competition, match, side_one_score=2, side_two_score=1)
        self.assertEqual(response.status_code, 200)
        match.refresh_from_db()
        self.assertEqual(
            (match.status, match.side_one_score, match.side_two_score),
            (Match.Status.FINAL, 2, 1),
        )
        final = Match.objects.get(round__draw=draw, round__number=2)
        self.assertContains(response, 'hx-swap-oob="beforeend:#cw-results-pending"')
        self.assertContains(response, 'id="cw-result-match-%d"' % final.pk)
        self.assertContains(response, 'id="cw-result-match-%d"' % match.pk)

    def test_forfeit_win_for_side_two(self):
        competition, draw = self._bracket(3)
        (match,) = self._first_round(draw)
        self._post(competition, match, result="FORFEIT_2")
        match.refresh_from_db()
        winner = match.slots.get(position=2).resolved_entry_id
        self.assertEqual(
            (match.status, match.outcome, match.winner_id),
            (Match.Status.FINAL, Match.Outcome.FORFEIT, winner),
        )

    def test_double_forfeit(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        self._post(competition, match, result="DOUBLE_FORFEIT")
        match.refresh_from_db()
        self.assertEqual(
            (match.status, match.outcome, match.winner_id),
            (Match.Status.FINAL, Match.Outcome.DOUBLE_FORFEIT, None),
        )

    def test_invalid_score_returns_row_with_error_and_typed_values(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        response = self._post(competition, match, side_one_score=3, side_two_score=1)
        self.assertEqual(response.status_code, 200)
        self.assertContains(
            response, "A final best-of score must have one winner at the win target."
        )
        self.assertContains(response, 'value="3"')
        self.assertContains(response, 'id="cw-result-match-%d"' % match.pk)
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.PENDING)

    def test_played_needs_both_scores(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        response = self._post(competition, match, side_one_score=2)
        self.assertContains(response, "Enter both scores.")
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.PENDING)

    def test_another_rows_save_does_not_fail_this_row(self):
        competition, draw = self._bracket(4)
        first, second = self._first_round(draw)
        self._post(competition, first, side_one_score=2, side_two_score=0)
        self._post(competition, second, side_one_score=0, side_two_score=2)
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(
            (first.status, second.status), (Match.Status.FINAL, Match.Status.FINAL)
        )

    def test_save_response_contains_only_saved_row_and_new_rows(self):
        competition, draw = self._bracket(4)
        first, second = self._first_round(draw)
        response = self._post(competition, first, side_one_score=2, side_two_score=0)
        self.assertNotContains(response, 'id="cw-result-match-%d"' % second.pk)
        self.assertNotContains(response, "cw-results-pending")

    def test_changed_pairing_is_refused_and_keeps_scores(self):
        competition, draw = self._bracket(4)
        first, second = self._first_round(draw)
        stranger = second.slots.get(position=1).resolved_entry_id
        response = self._post(
            competition, first, entry_two=stranger, side_one_score=2, side_two_score=1
        )
        self.assertContains(response, "This match is now")
        self.assertContains(response, 'value="2"')
        first.refresh_from_db()
        self.assertEqual(first.status, Match.Status.PENDING)

    def test_changed_pairing_wins_over_form_errors(self):
        competition, draw = self._bracket(4)
        first, second = self._first_round(draw)
        stranger = second.slots.get(position=1).resolved_entry_id
        response = self._post(competition, first, entry_two=stranger, side_one_score=2)
        self.assertContains(response, "This match is now")
        self.assertNotContains(response, "Enter both scores.")
        self.assertContains(response, 'value="2"')

    def test_save_after_competition_ended_is_refused(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        Competition.objects.filter(pk=competition.pk).update(
            ended_at=timezone.now(), ended_stage=draw.stage
        )
        response = self._post(competition, match, side_one_score=2, side_two_score=0)
        self.assertContains(response, "Reopen the competition before making changes.")
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.PENDING)

    def test_changed_series_rule_is_refused(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        response = self._post(
            competition, match, series_length=5, side_one_score=3, side_two_score=0
        )
        self.assertContains(response, "This match is now Best of 3.")
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.PENDING)

    def test_already_recorded_is_reported(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        finalize_match(
            actor=self.actor,
            match_id=match.pk,
            expected_revision=competition.revision,
            outcome=Match.Outcome.PLAYED,
            side_one_score=2,
            side_two_score=0,
        )
        response = self._post(competition, match, side_one_score=0, side_two_score=2)
        self.assertContains(response, "This match was already recorded")
        match.refresh_from_db()
        self.assertEqual((match.side_one_score, match.side_two_score), (2, 0))

    def test_revision_race_is_retried_once(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        calls = []

        def racing(**kwargs):
            calls.append(kwargs["expected_revision"])
            if len(calls) == 1:
                Competition.objects.filter(pk=competition.pk).update(
                    revision=F("revision") + 1
                )
                raise ValidationError("Competition changed. Reload and try again.")
            return finalize_match(**kwargs)

        with patch("competitions.admin_results.finalize_match", side_effect=racing):
            self._post(competition, match, side_one_score=2, side_two_score=0)
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.FINAL)
        self.assertEqual(calls[1], calls[0] + 1)

    def test_viewer_without_change_match_gets_403(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        viewer = create_account(email="results-viewer@example.com", is_staff=True)
        viewer.groups.add(Group.objects.get_or_create(name="Organizers")[0])
        viewer.user_permissions.set(
            Permission.objects.filter(codename__in=("view_competition", "view_match"))
        )
        self.client.force_login(viewer)
        response = self._post(competition, match, side_one_score=2, side_two_score=0)
        self.assertEqual(response.status_code, 403)
        match.refresh_from_db()
        self.assertEqual(match.status, Match.Status.PENDING)

    def test_get_is_not_allowed(self):
        competition, draw = self._bracket(4)
        match = self._first_round(draw)[0]
        response = self.client.get(
            reverse(
                "admin:competitions_results_match_save",
                args=[competition.pk, match.pk],
            )
        )
        self.assertEqual(response.status_code, 405)


class TftPostMixin:
    def _post_game(self, game, places, seats=None, seat_ids=None):
        seats = seats or self._seats(game)
        data = {
            "seats": seat_ids
            if seat_ids is not None
            else ",".join(str(seat.pk) for seat in seats)
        }
        data.update({f"seat_{seat.pk}": place for seat, place in zip(seats, places)})
        return self.client.post(
            reverse(
                "admin:competitions_results_tft_save",
                args=[self.competition.pk, game.pk],
            ),
            data,
            HTTP_HX_REQUEST="true",
        )


class ResultsTftSaveTests(TftPostMixin, TestCase):
    _f = test_tft_games.TftGameTests
    _registration = _f._registration
    _competition = _f._competition
    _tft = _f._tft
    _revision = _f._revision
    _published = _f._published
    _seats = _f._seats
    _record = _f._record
    _game = _f._game
    del _f

    def setUp(self):
        test_tft_games.TftGameTests.setUp(self)
        self.client.force_login(self.actor)

    def test_typed_placements_record_the_game_and_show_the_next(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        response = self._post_game(game, range(1, 9))
        self.assertEqual(response.status_code, 200)
        game.refresh_from_db()
        self.assertIsNotNone(game.recorded_at)
        self.assertContains(response, 'id="cw-result-game-%d"' % game.pk)
        self.assertContains(response, 'id="cw-result-game-%d"' % self._game(draw, 2).pk)
        self.assertNotContains(
            response, 'id="cw-result-game-%d"' % self._game(draw, 1, lobby=2).pk
        )

    def test_duplicate_placement_is_an_error_on_the_block(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        response = self._post_game(game, [1, 1, 3, 4, 5, 6, 7, 8])
        self.assertContains(response, "Place every seated player exactly once, 1 to 8.")
        self.assertContains(response, 'value="1"')
        game.refresh_from_db()
        self.assertIsNone(game.recorded_at)

    def test_changed_seats_are_refused(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        seats = self._seats(game)
        response = self._post_game(
            game,
            range(1, 8),
            seats=seats[:7],
            seat_ids=",".join(str(seat.pk) for seat in seats[:7]),
        )
        self.assertContains(response, "Players in this lobby changed")
        self.assertContains(response, 'name="seat_%d"' % seats[7].pk)
        game.refresh_from_db()
        self.assertIsNone(game.recorded_at)

    def test_save_after_competition_ended_is_refused(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        Competition.objects.filter(pk=self.competition.pk).update(
            ended_at=timezone.now(), ended_stage=draw.stage
        )
        response = self._post_game(game, range(1, 9))
        self.assertContains(response, "Reopen the competition before making changes.")
        game.refresh_from_db()
        self.assertIsNone(game.recorded_at)

    def test_malformed_seats_value_is_a_row_error(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        response = self._post_game(game, range(1, 9), seat_ids="x")
        self.assertEqual(response.status_code, 200)
        game.refresh_from_db()
        self.assertIsNone(game.recorded_at)

    def test_already_recorded_game_is_reported(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        self._record(game)
        response = self._post_game(game, range(8, 0, -1))
        self.assertContains(response, "This game was already recorded.")

    def test_change_match_alone_cannot_record_tft(self):
        draw = self._published(16)
        game = self._game(draw, 1)
        organizer = create_account(email="tft-scorer@example.com", is_staff=True)
        organizer.groups.add(Group.objects.get_or_create(name="Organizers")[0])
        organizer.user_permissions.set(
            Permission.objects.filter(
                codename__in=("view_competition", "view_match", "change_match")
            )
        )
        self.client.force_login(organizer)
        self.assertEqual(self._post_game(game, range(1, 9)).status_code, 403)
        game.refresh_from_db()
        self.assertIsNone(game.recorded_at)


class ResultsCheckmateTests(TftPostMixin, TestCase):
    _f = test_tft_checkmate.CheckmateStageTests
    _registration = _f._registration
    _competition = _f._competition
    _tft = _f._tft
    _revision = _f._revision
    _published = _f._published
    _seats = _f._seats
    _play = _f._play
    _game = _f._game
    _final = _f._final
    del _f

    def setUp(self):
        test_tft_checkmate.CheckmateStageTests.setUp(self)
        self.client.force_login(self.actor)

    def test_checkmate_note_after_deciding_game(self):
        draw = self._final()
        self._play(draw, 1)
        self._play(draw, 2)
        game = self._game(draw, 3)
        response = self._post_game(game, range(1, 9))
        game.refresh_from_db()
        self.assertIsNotNone(game.recorded_at)
        self.assertContains(response, 'id="cw-results-note"')
        self.assertContains(response, "Checkmate decided this stage.")
