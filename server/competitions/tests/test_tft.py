from django.test import SimpleTestCase

from competitions.tft import (
    TftFieldError,
    TftPlacement,
    TftStanding,
    lobby_qualifiers,
    lobby_sizes,
    overall_qualifiers,
    place_seeds,
    rank_tft,
    recorded_placement,
    standings_fingerprint,
    targeted_move,
)

GAMES2 = [(1, 1), (1, 2)]


def line(entry_id, placed, *, stage=1, carried=False):
    """Placements for one entrant, one per game number; points = 9 - placement."""
    return [
        TftPlacement(stage, game, entry_id, p, 9 - p, carried)
        for game, p in enumerate(placed, start=1)
    ]


def order(seeds, placements, games, preset):
    return [s.entry_id for s in rank_tft(seeds, placements, games, preset=preset)]


class LobbySizeTests(SimpleTestCase):
    def test_lobby_sizes_examples(self):
        self.assertEqual(lobby_sizes(30), [8, 8, 7, 7])
        self.assertEqual(lobby_sizes(8), [8])
        self.assertEqual(lobby_sizes(6), [6])
        self.assertEqual(lobby_sizes(12), [6, 6])
        self.assertEqual(lobby_sizes(1024), [8] * 128)

    def test_lobby_sizes_blocked_fields(self):
        for n in (0, 5, 9, 10, 11, 17, 1025):
            with self.assertRaises(TftFieldError):
                lobby_sizes(n)

    def test_lobby_sizes_invariants_6_to_1024(self):
        for n in range(6, 1025):
            if n in (9, 10, 11, 17):
                continue
            sizes = lobby_sizes(n)
            self.assertEqual((sum(sizes), len(sizes)), (n, -(-n // 8)))
            self.assertLessEqual(max(sizes) - min(sizes), 1)
            self.assertGreaterEqual(min(sizes), 6)
            self.assertEqual(sizes, sorted(sizes, reverse=True))


class PlacementTests(SimpleTestCase):
    def test_snake_30_golden(self):
        lobbies = place_seeds(list(range(1, 31)), "SNAKE")
        self.assertEqual(lobbies[0], [1, 8, 9, 16, 17, 24, 25, 30])
        self.assertEqual(lobbies[1], [2, 7, 10, 15, 18, 23, 26, 29])
        self.assertEqual(lobbies[2], [3, 6, 11, 14, 19, 22, 27])
        self.assertEqual(lobbies[3], [4, 5, 12, 13, 20, 21, 28])

    def test_stacked_30_golden(self):
        self.assertEqual(
            place_seeds(list(range(1, 31)), "STACKED"),
            [
                list(range(1, 9)),
                list(range(9, 17)),
                list(range(17, 24)),
                list(range(24, 31)),
            ],
        )

    def test_place_seeds_unknown_method(self):
        with self.assertRaises(ValueError):
            place_seeds(list(range(1, 9)), "RANDOM")

    def test_recorded_placement(self):
        self.assertEqual([recorded_placement(p, 7) for p in (1, 7)], [2, 8])
        self.assertEqual([recorded_placement(p, 6) for p in (1, 6)], [3, 8])
        with self.assertRaises(ValueError):
            recorded_placement(8, 7)
        with self.assertRaises(ValueError):
            recorded_placement(0, 8)
        with self.assertRaises(ValueError):
            recorded_placement(1, 9)


class RankTests(SimpleTestCase):
    def rank(self, preset, seeds, lines, games=GAMES2):
        placements = [
            p for entry_id, placed in lines.items() for p in line(entry_id, placed)
        ]
        return order(seeds, placements, games, preset)

    def test_rank_tiebreak_order_simple(self):
        # points → firsts → top4s → most recent game → seed; see S§4
        # Each case gives the worse entrant the better seed.
        cases = [
            ("points", {"A": (2, 2), "B": (1, 8)}),
            ("firsts", {"A": (1, 5), "B": (3, 3)}),
            ("top fours", {"A": (4, 4), "B": (3, 5)}),
            ("most recent", {"A": (5, 3), "B": (3, 5)}),
            ("earlier recent", {"A": (6, 2, 4), "B": (2, 6, 4)}),
            ("seed", {"A": (3, 5), "B": (3, 5)}),
        ]
        for name, c in cases:
            games = [(1, g) for g in range(1, len(c["A"]) + 1)]
            with self.subTest(name):
                got = self.rank("SIMPLE", {1: 2, 2: 1}, {1: c["A"], 2: c["B"]}, games)
                self.assertEqual(got, [2, 1] if name == "seed" else [1, 2])

    def test_rank_tiebreak_order_riot(self):
        # points → 2×1sts + other top-4s → placement counts → most recent → seed
        cases = [
            ("points", {"A": (2, 2), "B": (1, 8)}),
            ("riot score", {"A": (1, 7), "B": (2, 6)}),
            ("counts", {"A": (2, 4), "B": (3, 3)}),
            ("most recent", {"A": (5, 3), "B": (3, 5)}),
            ("seed", {"A": (3, 5), "B": (3, 5)}),
        ]
        for name, c in cases:
            with self.subTest(name):
                got = self.rank("RIOT", {1: 2, 2: 1}, {1: c["A"], 2: c["B"]})
                self.assertEqual(got, [2, 1] if name == "seed" else [1, 2])

    def test_presets_disagree(self):
        # Default table, 3 games. A: (1, 5, 6) = 8+4+3 = 15 pts, RIOT score 2×1 + 0 = 2.
        # B: (4, 4, 4) = 15 pts, RIOT score 0 + 3 = 3. SIMPLE ranks A first; RIOT ranks B first.
        games = [(1, 1), (1, 2), (1, 3)]
        placements = line(1, (1, 5, 6)) + line(2, (4, 4, 4))
        seeds = {1: 1, 2: 2}
        self.assertEqual(order(seeds, placements, games, "SIMPLE"), [1, 2])
        self.assertEqual(order(seeds, placements, games, "RIOT"), [2, 1])

    def test_unknown_preset(self):
        with self.assertRaises(ValueError):
            rank_tft({1: 1}, [], GAMES2, preset="OTHER")

    def test_stats_and_unplayed_games(self):
        games = [(1, 1), (1, 2), (1, 3)]
        got = rank_tft(
            {1: 1, 2: 2}, line(1, (1, 4)) + line(2, (8,)), games, preset="SIMPLE"
        )
        a, b = got
        self.assertEqual((a.entry_id, a.rank, b.entry_id, b.rank), (1, 1, 2, 2))
        self.assertEqual(
            (a.points, a.carried_points, a.firsts, a.top_fours), (13, 0, 1, 2)
        )
        self.assertEqual(a.placement_counts, (1, 0, 0, 1, 0, 0, 0, 0))
        self.assertEqual(a.placements, (1, 4, None))
        self.assertEqual(b.placements, (8, None, None))
        self.assertEqual((b.points, b.firsts, b.top_fours), (1, 0, 0))

    def test_carried_points_in_pool(self):
        # Carried placements count toward points, counts, and recency;
        # carried_points equals the sum of carried placements' points.
        games = [(1, 1), (1, 2), (2, 1)]
        placements = (
            line(1, (3, 5), carried=True)
            + line(1, (4,), stage=2)
            + line(2, (5, 3), carried=True)
            + line(2, (4,), stage=2)
        )
        got = rank_tft({1: 1, 2: 2}, placements, games, preset="SIMPLE")
        # Equal on points (15), firsts, top-4s and the latest game; the earlier
        # carried game decides, so entrant 2 (3rd beats 5th) wins over seed 1.
        self.assertEqual([s.entry_id for s in got], [2, 1])
        loser = got[1]
        self.assertEqual(
            (loser.points, loser.carried_points, loser.placements), (15, 10, (3, 5, 4))
        )
        self.assertEqual(loser.placement_counts, (0, 0, 1, 1, 1, 0, 0, 0))

    def test_short_lobby_player_tie_falls_to_seed(self):
        # In-game 1st of a 7-player lobby is recorded 2nd; in-game 2nd of an
        # 8-player lobby is also recorded 2nd. Identical records fall to seed.
        games = [(1, 1), (1, 2)]
        short = [
            TftPlacement(
                1, g, 1, recorded_placement(p, 7), 9 - recorded_placement(p, 7), False
            )
            for g, p in enumerate((1, 7), start=1)
        ]
        full = [
            TftPlacement(
                1, g, 2, recorded_placement(p, 8), 9 - recorded_placement(p, 8), False
            )
            for g, p in enumerate((2, 8), start=1)
        ]
        self.assertEqual(order({1: 2, 2: 1}, short + full, games, "SIMPLE"), [2, 1])
        self.assertEqual(order({1: 1, 2: 2}, short + full, games, "SIMPLE"), [1, 2])

    def test_seed_collision_falls_to_entry_id(self):
        games = [(1, 1)]
        tied = line(1, (3,)) + line(2, (3,))
        self.assertEqual(order({2: 1, 1: 1}, tied, games, "SIMPLE"), [1, 2])


def standing(entry_id, rank):
    return TftStanding(entry_id, rank, 0, 0, 0, 0, (0,) * 8, ())


class HandoffTests(SimpleTestCase):
    def setUp(self):
        self.standings = [
            standing(e, r) for r, e in enumerate((1, 5, 2, 6, 3, 7, 4, 8), 1)
        ]
        self.lobbies = [[1, 2, 3, 4], [5, 6, 7, 8]]

    def test_overall_qualifiers_skip_ineligible(self):
        self.assertEqual(overall_qualifiers(self.standings, 3, {5, 2, 6, 3}), [5, 2, 6])

    def test_lobby_qualifiers_order(self):
        everyone = set(range(1, 9))
        self.assertEqual(
            lobby_qualifiers(self.standings, self.lobbies, 2, everyone), [1, 5, 2, 6]
        )

    def test_lobby_qualifiers_order_and_ineligible_skip(self):
        # Withdrawn lobby-1 winner is skipped; the next eligible entrant moves up.
        eligible = set(range(2, 9))
        self.assertEqual(
            lobby_qualifiers(self.standings, self.lobbies, 2, eligible), [5, 2, 6, 3]
        )

    def test_fingerprint(self):
        base = standings_fingerprint(self.standings)
        self.assertEqual(base, standings_fingerprint(list(self.standings)))
        self.assertNotEqual(base, standings_fingerprint(self.standings[::-1]))
        self.assertEqual(len(base), 64)


class TargetedMoveTests(SimpleTestCase):
    def test_targeted_move(self):
        self.assertEqual(
            targeted_move(
                {
                    1: [(1, 1), (2, 2), (3, 3), (4, 4), (5, 5), (6, 6), (7, 7)],
                    2: [(8, 8), (9, 9), (10, 10), (11, 11), (12, 12)],
                }
            ),
            (7, 1, 2),
        )
        self.assertIsNone(
            targeted_move(
                {1: [(i, i) for i in range(1, 7)], 2: [(i, i) for i in range(7, 12)]}
            )
        )  # largest only 6
        self.assertIsNone(
            targeted_move({1: [(i, i) for i in range(1, 9)]})
        )  # nobody short

    def test_targeted_move_picks_highest_seed_not_entry_id(self):
        lobbies = {
            1: [(10, 3), (2, 9), (30, 1), (4, 2), (5, 4), (6, 5), (7, 6)],
            2: [(8, 1), (9, 2), (11, 3), (12, 4), (13, 5)],
        }
        self.assertEqual(targeted_move(lobbies), (2, 1, 2))

    def test_targeted_move_lowest_numbered_short_lobby(self):
        lobbies = {
            1: [(i, i) for i in range(1, 9)],
            2: [(i, i) for i in range(11, 16)],
            3: [(i, i) for i in range(21, 26)],
        }
        self.assertEqual(targeted_move(lobbies), (8, 1, 2))

    def test_targeted_move_lowest_numbered_largest_lobby(self):
        lobbies = {
            1: [(i, i) for i in range(1, 6)],
            2: [(i, i) for i in range(11, 18)],
            3: [(i, i) for i in range(21, 28)],
        }
        self.assertEqual(targeted_move(lobbies), (17, 2, 1))

    def test_targeted_move_short_lobby_not_lobby_two(self):
        lobbies = {
            1: [(i, i) for i in range(1, 8)],
            2: [(i, i) for i in range(11, 18)],
            3: [(i, i) for i in range(21, 26)],
        }
        self.assertEqual(targeted_move(lobbies), (7, 1, 3))
