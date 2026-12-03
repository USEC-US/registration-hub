from django.core.exceptions import ValidationError
from django.test import TestCase

from competitions import commands
from competitions.commands import create_competition, select_entrants
from competitions.models import (
    ChangeSet,
    Lobby,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    StageDraw,
)
from competitions.tests import test_commands
from competitions.tests import test_tft_plan
from competitions.tft_commands import _tft_rotation_payload, save_tft_draw
from registrations.models import Registration, RegistrationMember


class TftCommandTests(TestCase):
    setUp = test_commands.CompetitionCommandTests.setUp
    _registration = test_commands.CompetitionCommandTests._registration
    _competition = test_tft_plan.TftPlanTests._competition
    _tft = test_tft_plan.TftPlanTests._tft

    def _revision(self):
        self.competition.refresh_from_db()
        return self.competition.revision

    def _save(self, **overrides):
        return save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
            **overrides,
        )

    def _publish(self):
        return commands.publish_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )

    def _check_first_rotation(self, interval, last):
        self._competition(30)
        self._tft(reseed_interval=interval)
        draw = self._save()
        self.assertTrue(draw.randomized)
        rotation = draw.rotations.get()
        self.assertEqual(
            (rotation.number, rotation.state, rotation.first_game),
            (1, "DRAFT", 1),
        )
        self.assertEqual(rotation.last_game, last)
        self.assertEqual(
            [lobby.size_at_generation for lobby in rotation.lobbies.all()],
            [8, 8, 7, 7],
        )
        self.assertEqual(
            LobbyGame.objects.filter(lobby__rotation=rotation).count(),
            4 * last,
        )
        seats = LobbySeat.objects.filter(rotation=rotation)
        self.assertEqual(seats.count(), 30)
        self.assertTrue(all(s.lobby.rotation_id == s.rotation_id for s in seats))
        self.assertEqual(sorted(s.seed for s in seats), list(range(1, 31)))
        self.assertEqual(
            {s.entry_id: s.seed for s in seats},
            {e.pk: e.seed for e in draw.entries.all()},
        )
        change = ChangeSet.objects.filter(kind="draw_saved").latest("pk")
        self.assertTrue(change.private_data["randomized"])
        self.assertEqual(
            change.private_data["tft_rotation"],
            _tft_rotation_payload(rotation),
        )
        self.assertEqual(
            sorted(change.private_data["entrant_order"]),
            sorted(e.pk for e in self.entrants),
        )

    def test_save_draw_random_and_rotation_1_draft(self):
        self._check_first_rotation(None, 6)

    def test_save_draw_rotation_1_stops_at_reseed_interval(self):
        self._check_first_rotation(2, 2)

    def test_save_draw_rejects_blocked_field(self):
        self._competition(10)
        self._tft()
        with self.assertRaises(ValidationError):
            self._save()
        self.assertFalse(LobbyRotation.objects.exists())

    def test_save_draw_rejects_non_tft_and_published(self):
        from competitions.tests.test_swiss_plan import SwissPlanTests

        self._competition(8)
        SwissPlanTests._swiss(self)
        with self.assertRaises(ValidationError):
            self._save()
        self._tft()
        self._save()
        self._publish()
        with self.assertRaises(ValidationError):
            self._save()

    def test_save_twice_supersedes_first_rotation_with_new_draw(self):
        self._competition(12)
        self._tft()
        first = self._save()
        second = self._save()
        first.refresh_from_db()
        self.assertEqual(first.state, StageDraw.State.SUPERSEDED)
        self.assertEqual(second.rotations.get().state, "DRAFT")

    def test_publish_publishes_rotation(self):
        self._competition(30)
        self._tft()
        self._save()
        draw = self._publish()
        draw.refresh_from_db()
        rotation = draw.rotations.get()
        self.assertEqual(draw.state, "PUBLISHED")
        self.assertEqual(rotation.state, "PUBLISHED")
        self.assertEqual(rotation.published_at, draw.published_at)
        self.assertEqual(draw.stage.competition.stages.get().status, "READY")
        change = ChangeSet.objects.filter(kind="draw_published").latest("pk")
        self.assertEqual(
            change.public_data["tft_rotation"], _tft_rotation_payload(rotation)
        )
        self.assertEqual(
            set(change.public_data["tft_rotation"]),
            {"rotation_id", "number", "first_game", "last_game", "lobbies"},
        )

    def test_payload_lists_lobbies_in_seat_order(self):
        self._competition(14)
        self._tft()
        rotation = self._save().rotations.get()
        payload = _tft_rotation_payload(rotation)
        self.assertEqual(payload["number"], 1)
        self.assertEqual([lb["number"] for lb in payload["lobbies"]], [1, 2])
        for lobby, row in zip(
            Lobby.objects.filter(rotation=rotation), payload["lobbies"]
        ):
            self.assertEqual(
                row["entrant_ids"],
                [
                    s.entry.entrant_id
                    for s in lobby.seats.order_by("seed").select_related("entry")
                ],
            )

    def test_publish_requires_one_draft_rotation(self):
        self._competition(12)
        self._tft()
        draw = self._save()
        draw.rotations.update(state="SUPERSEDED")
        with self.assertRaises(ValidationError):
            self._publish()

    def test_publish_rejects_team_division(self):
        self._competition(12)
        self._tft()
        self._save()
        self.division.main_roster_size = 2
        self.division.save()
        with self.assertRaises(ValidationError):
            self._publish()
        self.assertFalse(LobbyRotation.objects.filter(state="PUBLISHED").exists())

    def _bulk_registrations(self, count):
        registrations = Registration.objects.bulk_create(
            Registration(
                tournament_game=self.division,
                status=Registration.Status.APPROVED,
                fee_amount_snapshot="0.00",
                fee_currency_snapshot="VND",
            )
            for _ in range(count)
        )
        RegistrationMember.objects.bulk_create(
            RegistrationMember(
                registration=r,
                gamer_tag_snapshot=f"Bulk {i}",
                is_captain=True,
                display_order=1,
            )
            for i, r in enumerate(registrations)
        )
        return registrations

    def _select(self, registrations):
        competition = create_competition(
            actor=self.actor, tournament_game_id=self.division.pk
        )
        return select_entrants(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=competition.revision,
            registration_ids=[r.pk for r in registrations],
        )

    def test_tft_selection_allows_300_entrants(self):
        registrations = self._bulk_registrations(300)
        competition = create_competition(
            actor=self.actor, tournament_game_id=self.division.pk
        )
        self.competition = competition
        self._tft()
        entrants = select_entrants(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=self._revision(),
            registration_ids=[r.pk for r in registrations],
        )
        self.assertEqual(len(entrants), 300)

    def test_tft_selection_rejects_over_cap(self):
        competition = create_competition(
            actor=self.actor, tournament_game_id=self.division.pk
        )
        self.competition = competition
        self._tft()
        with self.assertRaisesMessage(ValidationError, "1024"):
            select_entrants(
                actor=self.actor,
                competition_id=competition.pk,
                expected_revision=self._revision(),
                registration_ids=list(range(1, 1026)),
            )

    def test_elimination_selection_still_rejects_257(self):
        registrations = self._bulk_registrations(257)
        with self.assertRaisesMessage(ValidationError, "256"):
            self._select(registrations)
