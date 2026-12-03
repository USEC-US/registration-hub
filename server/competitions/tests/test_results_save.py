from unittest.mock import patch

from django.contrib.auth.models import Group, Permission
from django.core.exceptions import ValidationError
from django.db.models import F
from django.test import TestCase
from django.urls import reverse

from accounts.tests.factories import create_account
from competitions.commands import finalize_match
from competitions.models import Competition, Match
from competitions.tests import test_commands, test_results_tab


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
