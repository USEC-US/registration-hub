from collections import defaultdict

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.utils import timezone

from competitions.commands import create_competition
from competitions.models import (
    ChangeSet,
    CompetitionEntrant,
    GamePlacement,
    LobbyGame,
    LobbyRotation,
    LobbySeat,
    StageDraw,
    StageEntry,
)
from competitions.tests import test_swiss_commands, test_tft_corrections
from competitions.tft_commands import (
    _tft_rotation_payload,
    configure_tft,
    record_tft_game,
)
from competitions.tft_standings import _build_rotation
from registrations.models import Registration
from tournaments.models import Tournament, TournamentGame

# Constant at 64 and 128 lobbies: stage, competition, draws, entries, rotations,
# lobbies, seats, games, placements, then standings and the lobby-wide lookups.
STAGE_QUERIES = 15
RESOLVED_QUERIES = 21
PAYLOAD_QUERIES = 2
POINTS = [128, 64, 32, 16, 8, 4, 2, 1]

PRIVATE_KEYS = {
    "actor",
    "actor_id",
    "internal_reason",
    "private_data",
    "seat_id",
    "seat_placements",
    "token",
    "registration_id",
    "source_fingerprint",
    "moved_from",
    "vacated_at",
}


def walk_keys(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from walk_keys(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk_keys(item)


class TftApiTests(TestCase):
    _f = test_tft_corrections.TftCorrectionTests
    setUp = _f.setUp
    _registration = _f._registration
    _competition = _f._competition
    _plain_tft = _f._plain_tft
    _tft = _f._tft
    _revision = _f._revision
    _published = _f._published
    _seats = _f._seats
    _play = _f._play
    _generate = _f._generate
    _publish_rotation = _f._publish_rotation
    _through_rotation = _f._through_rotation
    _key = staticmethod(_f._key)
    _record_open = _f._record_open
    _play_all = _f._play_all
    _save_draw = _f._save_draw
    _publish = _f._publish
    _advance = _f._advance
    _stage_one = _f._stage_one
    _game = _f._game
    _recorded = _f._recorded
    _preview = _f._preview
    _apply = _f._apply
    del _f

    def _stage(self, stage_id):
        response = self.client.get(f"/api/competition-stages/{stage_id}/")
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _changes(self):
        response = self.client.get(
            f"/api/tournament-games/{self.division.pk}/competition/changes/",
            {"page_size": 100},
        )
        self.assertEqual(response.status_code, 200)
        return response.json()

    def _record_one(self, game):
        record_tft_game(
            actor=self.actor,
            game_id=game.pk,
            expected_revision=self._revision(),
            placements={s.pk: i for i, s in enumerate(self._seats(game), 1)},
        )

    def test_shape_of_a_published_partly_played_stage(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        seats = self._seats(game)
        self._record_one(game)
        data = self._stage(draw.stage_id)

        self.assertEqual(
            data["tft_rules"],
            {
                "game_count": 2,
                "reseed_interval": None,
                "placement_method": "SNAKE",
                "points": POINTS,
                "advancement_mode": "",
                "advancement_count": None,
                "tiebreak_preset": "SIMPLE",
                "carry_points": False,
                "checkmate_threshold": None,
            },
        )
        self.assertEqual(data["rounds"], [])
        self.assertEqual(data["groups"], [])
        self.assertIsNone(data["qualification"])
        self.assertEqual(len(data["entries"]), 14)

        (rotation,) = data["tft_rotations"]
        self.assertEqual(
            {k: rotation[k] for k in ("number", "first_game", "last_game")},
            {"number": 1, "first_game": 1, "last_game": 2},
        )
        first, second = rotation["lobbies"]
        self.assertEqual(
            (first["number"], first["size"], first["missing_top"]), (1, 7, 1)
        )
        self.assertEqual([s["seed"] for s in first["seats"]], [s.seed for s in seats])
        self.assertTrue(all(not s["vacated"] for s in first["seats"]))
        self.assertEqual(
            set(first["seats"][0]), {"seed", "entry", "vacated", "standing"}
        )
        self.assertEqual(
            set(first["seats"][0]["entry"]),
            {"id", "seed", "status", "display_name", "display_tag"},
        )
        recorded, open_game = first["games"]
        self.assertEqual((recorded["number"], recorded["recorded"]), (1, True))
        self.assertEqual(
            recorded["placements"],
            [
                {
                    "entry_id": seat.entry_id,
                    "recorded": place + 2,
                    "points": POINTS[place + 1],
                }
                for place, seat in enumerate(seats)
            ],
        )
        self.assertEqual(open_game, {"number": 2, "recorded": False, "placements": []})
        self.assertEqual(
            [g["recorded"] for g in second["games"]],
            [False, False],
        )

        standings = data["tft_standings"]
        self.assertEqual([row["rank"] for row in standings], list(range(1, 15)))
        self.assertEqual(
            set(standings[0]),
            {
                "rank",
                "entry",
                "points",
                "carried_points",
                "stage_points",
                "firsts",
                "top_fours",
                "placements",
                "status",
                "checked",
                "checkmate_game",
            },
        )
        leader = standings[0]
        self.assertEqual(leader["entry"]["id"], seats[0].entry_id)
        self.assertEqual(
            (leader["points"], leader["carried_points"], leader["firsts"]), (64, 0, 0)
        )
        self.assertEqual(leader["placements"], [2, None])
        self.assertEqual(standings[-1]["placements"], [None, None])
        self.assertEqual({row["status"] for row in standings}, {"ACTIVE"})
        by_entry = {row["entry"]["id"]: row["rank"] for row in standings}
        self.assertEqual(
            [s["standing"] for s in first["seats"]],
            [by_entry[s["entry"]["id"]] for s in first["seats"]],
        )

    def test_draft_and_superseded_rotations_are_absent(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        self._generate(draw)
        discarded = self._generate(draw)
        self.assertEqual(
            [r["number"] for r in self._stage(draw.stage_id)["tft_rotations"]], [1]
        )
        draft = self._generate(draw)
        self.assertEqual(
            draw.rotations.filter(state=LobbyRotation.State.SUPERSEDED).count(), 2
        )
        self._publish_rotation(draft)
        discarded.refresh_from_db()
        self.assertEqual(discarded.state, LobbyRotation.State.SUPERSEDED)
        rotations = self._stage(draw.stage_id)["tft_rotations"]
        self.assertEqual(
            [(r["number"], r["first_game"], r["last_game"]) for r in rotations],
            [(1, 1, 2), (2, 3, 4)],
        )

    def test_vacated_seat_is_shown_as_withdrawn(self):
        draw = self._published(14, game_count=2)
        game = self._game(draw, 1)
        self._record_one(game)
        seat = self._seats(game)[-1]
        LobbySeat.objects.filter(pk=seat.pk).update(vacated_at=timezone.now())
        CompetitionEntrant.objects.filter(pk=seat.entry.entrant_id).update(
            status=CompetitionEntrant.Status.WITHDRAWN
        )
        data = self._stage(draw.stage_id)
        lobby = data["tft_rotations"][0]["lobbies"][0]
        self.assertEqual(len(lobby["seats"]), 7)
        row = next(s for s in lobby["seats"] if s["entry"]["id"] == seat.entry_id)
        self.assertTrue(row["vacated"])
        self.assertEqual(row["entry"]["status"], "WITHDRAWN")
        self.assertEqual(
            [s["vacated"] for s in lobby["seats"]].count(True),
            1,
        )
        standing = next(
            r for r in data["tft_standings"] if r["entry"]["id"] == seat.entry_id
        )
        self.assertEqual(standing["status"], "WITHDRAWN")
        CompetitionEntrant.objects.filter(pk=seat.entry.entrant_id).update(
            status=CompetitionEntrant.Status.DISQUALIFIED
        )
        standing = next(
            r
            for r in self._stage(draw.stage_id)["tft_standings"]
            if r["entry"]["id"] == seat.entry_id
        )
        self.assertEqual(standing["status"], "DISQUALIFIED")

    def test_resolved_advancing_stage_marks_qualified_and_eliminated(self):
        draw = self._stage_one(
            14,
            game_count=1,
            final_games=1,
            advancement_mode="OVERALL",
            advancement_count=8,
        )
        before = self._stage(draw.stage_id)
        self.assertEqual(before["qualification"]["state"], "PENDING")
        self.assertEqual({r["status"] for r in before["tft_standings"]}, {"ACTIVE"})
        self._play_all(draw, defaultdict(int))
        data = self._stage(draw.stage_id)
        self.assertEqual(data["qualification"]["state"], "RESOLVED")
        self.assertEqual(data["qualification"]["advance_count"], 8)
        qualifiers = [e["id"] for e in data["qualification"]["qualifiers"]]
        self.assertEqual(len(qualifiers), 8)
        status = {r["entry"]["id"]: r["status"] for r in data["tft_standings"]}
        self.assertEqual(
            sorted(status.values()), ["ELIMINATED"] * 6 + ["QUALIFIED"] * 8
        )
        self.assertEqual({status[i] for i in qualifiers}, {"QUALIFIED"})
        self.assertIsNone(data["champion"])

    def test_final_stage_reports_champion_and_never_eliminates(self):
        draw = self._published(6, game_count=1)
        self._play(draw, 1)
        data = self._stage(draw.stage_id)
        draw.stage.refresh_from_db()
        self.assertEqual(data["champion"]["id"], draw.stage.champion_id)
        self.assertEqual(
            data["tft_standings"][0]["entry"]["display_name"],
            data["champion"]["display_name"],
        )
        self.assertEqual({r["status"] for r in data["tft_standings"]}, {"ACTIVE"})
        self.assertIsNone(data["qualification"])
        self.assertEqual(data["status"], "COMPLETE")

    def test_carried_points_are_reported_on_the_successor(self):
        self._competition(14)
        self._plain_tft(game_count=1, advancement_mode="OVERALL", advancement_count=8)
        self._plain_tft(2, game_count=1, carry_points=True)
        from competitions.tft_commands import save_tft_draw

        save_tft_draw(
            actor=self.actor,
            competition_id=self.competition.pk,
            expected_revision=self._revision(),
        )
        first = self._publish(1)
        self._play(first, 1)
        second = self._advance(2)
        data = self._stage(second.stage_id)
        self.assertEqual(len(data["tft_standings"]), 8)
        self.assertTrue(all(r["carried_points"] > 0 for r in data["tft_standings"]))
        self.assertTrue(all(r["placements"] == [None] for r in data["tft_standings"]))
        self.assertTrue(all(r["stage_points"] == 0 for r in data["tft_standings"]))
        self._play(second, 1)
        rows = self._stage(second.stage_id)["tft_standings"]
        self.assertTrue(all(len(r["placements"]) == 1 for r in rows))
        self.assertTrue(all(1 <= r["placements"][0] <= 8 for r in rows))
        for r in rows:
            self.assertEqual(r["stage_points"] + r["carried_points"], r["points"])
            self.assertEqual(
                r["stage_points"], second.stage.tft_points[r["placements"][0] - 1]
            )
        from competitions.admin_workspace import tft_workspace

        admin_rows = tft_workspace(second)["standings"]
        self.assertTrue(all(len(r["placements"]) == 1 for r in admin_rows))

    def test_missing_top_counts_active_seats(self):
        draw = self._published(14, game_count=2)
        lobby = lambda: self._stage(draw.stage_id)["tft_rotations"][0]["lobbies"][0]
        self.assertEqual((lobby()["size"], lobby()["missing_top"]), (7, 1))
        seat = self._seats(self._game(draw, 1))[-1]
        LobbySeat.objects.filter(pk=seat.pk).update(vacated_at=timezone.now())
        self.assertEqual((lobby()["size"], lobby()["missing_top"]), (7, 2))

    def test_payload_has_no_private_keys(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        self._publish_rotation(self._generate(draw))
        game = self._game(draw, 1)
        preview = self._preview(game, self._recorded(game)[::-1])
        self._apply(preview, "PRIVATE-reason")
        for payload in (
            self._stage(draw.stage_id),
            self.client.get(
                f"/api/tournament-games/{self.division.pk}/competition/"
            ).json(),
            self._changes(),
        ):
            self.assertEqual(PRIVATE_KEYS & set(walk_keys(payload)), set())
        text = str(self._changes()) + str(self._stage(draw.stage_id))
        self.assertNotIn("PRIVATE-reason", text)

    def test_changes_feed_renders_tft_kinds_from_public_data_only(self):
        draw = self._published(16, game_count=4, reseed_interval=2)
        self._through_rotation(draw, 1, 2)
        rotation = self._generate(draw)
        self.assertEqual(self._changes()["results"][0]["kind"], "tft_game_recorded")
        self._publish_rotation(rotation)
        game = self._game(draw, 1)
        self._apply(self._preview(game, self._recorded(game)[::-1]), "PRIVATE-reason")
        feed = {}
        for change in self._changes()["results"]:
            feed.setdefault(change["kind"], change)
        self.assertIn("tft_game_recorded", feed)
        self.assertNotIn("tft_rotation_saved", feed)
        self.assertNotIn("tft_seat_moved", feed)
        recorded = feed["tft_game_recorded"]
        self.assertEqual(recorded["stage_id"], draw.stage_id)
        self.assertEqual((recorded["lobby_number"], recorded["game_number"]), (2, 2))
        self.assertEqual(len(recorded["placements"]), 8)
        self.assertEqual(set(recorded["placements"][0]), {"entrant_id", "recorded"})
        published = feed["tft_rotation_published"]
        self.assertEqual(
            (published["number"], published["first_game"], published["last_game"]),
            (2, 3, 4),
        )
        self.assertEqual(set(published["lobbies"][0]), {"number", "entrant_ids"})
        self.assertNotIn("rotation_id", published)
        corrected = feed["tft_game_corrected"]
        self.assertEqual((corrected["lobby_number"], corrected["game_number"]), (1, 1))
        self.assertNotIn("handoff_impact", corrected)
        stage_feed = self.client.get(
            f"/api/tournament-games/{self.division.pk}/competition/changes/",
            {"stage": draw.stage_id},
        ).json()
        kinds = {c["kind"] for c in stage_feed["results"]}
        self.assertLessEqual(
            {"tft_game_recorded", "tft_rotation_published", "tft_game_corrected"}, kinds
        )
        self.assertTrue({"tft_rotation_saved", "tft_seat_moved"}.isdisjoint(kinds))

    def test_correction_discloses_voided_games_to_viewers(self):
        draw = self._stage_one(
            14,
            game_count=1,
            final_games=2,
            advancement_mode="OVERALL",
            advancement_count=8,
        )
        self._play_all(draw, defaultdict(int))
        successor = self._advance(2)
        self._record_one(self._game(successor, 1))
        game = self._game(draw, 1)
        self._apply(self._preview(game, self._recorded(game)[::-1]), "PRIVATE-reason")
        corrected = next(
            c for c in self._changes()["results"] if c["kind"] == "tft_game_corrected"
        )
        impact = corrected["handoff_impact"]
        self.assertEqual(
            impact["retired_draws"],
            [{"stage_id": successor.stage_id, "draw_id": successor.pk}],
        )
        self.assertEqual(
            impact["reset_games"],
            [
                {
                    "stage_id": successor.stage_id,
                    "draw_id": successor.pk,
                    "lobby_number": 1,
                    "game_number": 1,
                }
            ],
        )
        self.assertEqual(impact["reset_matches"], [])
        public_keys = set(walk_keys(corrected))
        self.assertNotIn("was_published", public_keys)
        self.assertNotIn("PRIVATE-reason", str(corrected))

    def test_changeset_public_data_for_correction_carries_handoff(self):
        draw = self._stage_one(
            14,
            game_count=1,
            final_games=2,
            advancement_mode="OVERALL",
            advancement_count=8,
        )
        self._play_all(draw, defaultdict(int))
        successor = self._advance(2)
        self._record_one(self._game(successor, 1))
        game = self._game(draw, 1)
        self._apply(self._preview(game, self._recorded(game)[::-1]))
        change = ChangeSet.objects.filter(kind="tft_game_corrected").get()
        self.assertEqual(
            change.public_data["handoff_impact"]["reset_games"][0]["draw_id"],
            successor.pk,
        )
        self.assertNotIn("was_published", str(change.public_data))

    # -- query budget -------------------------------------------------------

    def _large_stage(
        self, lobby_count, *, recorded_games=2, game_count=3, **advancement
    ):
        """A published single-rotation TFT stage seeded with bulk inserts."""
        count = lobby_count * 8
        division = TournamentGame.objects.create(
            tournament=Tournament.objects.create(
                name=f"Big {lobby_count}", slug=f"big-{lobby_count}", is_published=True
            ),
            game=self.division.game,
            main_roster_size=1,
            substitute_limit=0,
            registration_opens_at=self.division.registration_opens_at,
            registration_closes_at=self.division.registration_closes_at,
            fee_amount="0.00",
            fee_currency="VND",
        )
        competition = create_competition(
            actor=self.actor, tournament_game_id=division.pk
        )
        self.competition = competition
        stage = configure_tft(
            actor=self.actor,
            competition_id=competition.pk,
            expected_revision=competition.revision,
            name="Big TFT",
            game_count=game_count,
            reseed_interval=None,
            **advancement,
        )
        registrations = Registration.objects.bulk_create(
            Registration(
                tournament_game=division,
                status=Registration.Status.APPROVED,
                fee_amount_snapshot="0.00",
                fee_currency_snapshot="VND",
            )
            for _ in range(count)
        )
        entrants = CompetitionEntrant.objects.bulk_create(
            CompetitionEntrant(
                competition=competition,
                registration=registration,
                display_name=f"Big {i}",
            )
            for i, registration in enumerate(registrations, 1)
        )
        now = timezone.now()
        draw = StageDraw.objects.create(
            stage=stage,
            version=1,
            state=StageDraw.State.PUBLISHED,
            randomized=True,
            published_at=now,
        )
        entries = StageEntry.objects.bulk_create(
            StageEntry(draw=draw, entrant=entrant, seed=seed)
            for seed, entrant in enumerate(entrants, 1)
        )
        rotation = _build_rotation(draw, 1, [e.pk for e in entries], "")
        rotation.state = LobbyRotation.State.PUBLISHED
        rotation.published_at = now
        rotation.save(update_fields=("state", "published_at"))
        stage.published_at = now
        stage.save(update_fields=("published_at",))
        seats = defaultdict(list)
        for seat in LobbySeat.objects.filter(rotation=rotation).order_by("seed"):
            seats[seat.lobby_id].append(seat)
        games = list(
            LobbyGame.objects.filter(
                lobby__rotation=rotation, number__lte=recorded_games
            )
        )
        GamePlacement.objects.bulk_create(
            GamePlacement(game=game, seat=seat, in_game_placement=place)
            for game in games
            for place, seat in enumerate(seats[game.lobby_id], 1)
        )
        LobbyGame.objects.filter(pk__in=[g.pk for g in games]).update(recorded_at=now)
        return draw, rotation

    def _count(self, fn):
        with CaptureQueriesContext(connection) as queries:
            fn()
        return len(queries)

    def test_1024_player_stage_query_count(self):
        counts = {}
        for lobbies in (64, 128):
            draw, _ = self._large_stage(lobbies)
            with self.assertNumQueries(STAGE_QUERIES):
                response = self.client.get(f"/api/competition-stages/{draw.stage_id}/")
            data = response.json()
            self.assertEqual(response.status_code, 200)
            counts[lobbies] = len(data["tft_rotations"][0]["lobbies"])
            self.assertEqual(len(data["tft_standings"]), lobbies * 8)
            first = data["tft_rotations"][0]["lobbies"][0]["games"]
            self.assertEqual([g["recorded"] for g in first], [True, True, False])
            self.assertEqual(len(first[0]["placements"]), 8)
        self.assertEqual(counts, {64: 64, 128: 128})

    def test_resolved_per_lobby_stage_query_count_is_constant(self):
        counts = []
        for lobbies in (64, 128):
            draw, _ = self._large_stage(
                lobbies,
                game_count=2,
                advancement_mode="PER_LOBBY",
                advancement_count=2,
            )
            url = f"/api/competition-stages/{draw.stage_id}/"
            counts.append(self._count(lambda url=url: self.client.get(url)))
            data = self.client.get(url).json()
            self.assertEqual(data["qualification"]["state"], "RESOLVED")
            self.assertEqual(len(data["qualification"]["qualifiers"]), lobbies * 2)
            statuses = [r["status"] for r in data["tft_standings"]]
            self.assertEqual(statuses.count("QUALIFIED"), lobbies * 2)
            self.assertEqual(statuses.count("ELIMINATED"), lobbies * 6)
        self.assertEqual(counts, [RESOLVED_QUERIES] * 2)

    def test_rotation_payload_query_count_is_constant(self):
        counts = []
        for lobbies in (64, 128):
            _, rotation = self._large_stage(lobbies)
            counts.append(
                self._count(lambda rotation=rotation: _tft_rotation_payload(rotation))
            )
            payload = _tft_rotation_payload(rotation)
            self.assertEqual(len(payload["lobbies"]), lobbies)
            self.assertEqual(len(payload["lobbies"][0]["entrant_ids"]), 8)
        self.assertEqual(counts, [PAYLOAD_QUERIES] * 2)

    def test_rotation_payload_lists_active_entrants_in_seed_order(self):
        draw = self._published(14, game_count=2)
        rotation = draw.rotations.get()
        seat = rotation.seats.order_by("seed").first()
        LobbySeat.objects.filter(pk=seat.pk).update(vacated_at=timezone.now())
        payload = _tft_rotation_payload(rotation)
        first = [
            s.entry.entrant_id
            for s in rotation.lobbies.get(number=1)
            .seats.filter(vacated_at__isnull=True)
            .select_related("entry")
            .order_by("seed")
        ]
        self.assertEqual(payload["lobbies"][0]["entrant_ids"], first)
        self.assertNotIn(seat.entry.entrant_id, first)


class TftFieldsOnOtherFormatsTests(TestCase):
    setUp = test_swiss_commands.SwissCommandTests.setUp
    _registration = test_swiss_commands.SwissCommandTests._registration
    _competition = test_swiss_commands.SwissCommandTests._competition
    _swiss = test_swiss_commands.SwissCommandTests._swiss
    _elimination = test_swiss_commands.SwissCommandTests._elimination
    _revision = test_swiss_commands.SwissCommandTests._revision
    _draw = test_swiss_commands.SwissCommandTests._draw

    def test_swiss_stage_has_empty_tft_fields(self):
        self._draw()
        data = self.client.get(f"/api/competition-stages/{self.stage.pk}/").json()
        self.assertIsNone(data["tft_rules"])
        self.assertEqual(data["tft_standings"], [])
        self.assertEqual(data["tft_rotations"], [])
        self.assertTrue(data["swiss_standings"])
