import unittest
from unittest.mock import patch

from ext.Utilities.lobby_assignments import LobbyPlayer, assign_tables


class TableAssignmentTests(unittest.TestCase):
    def test_table_sizes_and_players(self):
        examples = {
            3: [3], 4: [4], 5: [4], 6: [3, 3], 7: [4, 3],
            8: [4, 4], 10: [4, 3, 3], 11: [4, 4, 3],
            12: [4, 4, 4], 19: [4, 4, 4, 4, 3],
        }
        for count, sizes in examples.items():
            with self.subTest(count=count):
                players = list(range(count))
                tables, sitting_out = assign_tables([LobbyPlayer(player) for player in players])
                self.assertEqual([len(table) for table in tables], sizes)
                self.assertEqual(len(sitting_out), int(count == 5))
                assigned = [player for table in tables for player in table] + sitting_out
                self.assertCountEqual(assigned, players)
                self.assertEqual(players, list(range(count)))

    def test_all_larger_counts_maximize_four_player_tables(self):
        for count in range(6, 201):
            with self.subTest(count=count):
                tables, sitting_out = assign_tables([LobbyPlayer(player) for player in range(count)])
                number_of_fours = sum(len(table) == 4 for table in tables)
                self.assertEqual(sitting_out, [])
                self.assertEqual(sum(map(len, tables)), count)
                self.assertTrue(all(len(table) in (3, 4) for table in tables))
                # Enumerate possible four-table counts and choose the largest
                # that leaves a multiple of three players.
                self.assertEqual(
                    number_of_fours,
                    max(fours for fours in range(count // 4 + 1) if (count - 4 * fours) % 3 == 0),
                )

    def test_shuffled_order_determines_who_sits_out(self):
        with patch("ext.Utilities.lobby_assignments.random.shuffle", side_effect=lambda players: players.reverse()):
            tables, sitting_out = assign_tables([LobbyPlayer(player) for player in [1, 2, 3, 4, 5]])
        self.assertCountEqual(tables[0], [5, 4, 3, 2])
        self.assertEqual(sitting_out, [1])

    def test_invalid_inputs(self):
        for players in ([], [1], [1, 2], [1, 1, 2]):
            with self.subTest(players=players), self.assertRaises(ValueError):
                assign_tables([LobbyPlayer(player) for player in players])

    def test_preferences_are_honored_within_maximized_table_sizes(self):
        players = (
            [LobbyPlayer(i, "Yonma") for i in range(4)]
            + [LobbyPlayer(i, "Sanma") for i in range(4, 7)]
            + [LobbyPlayer(i) for i in range(7, 10)]
        )
        tables, sitting_out = assign_tables(players)
        self.assertEqual([len(table) for table in tables], [4, 3, 3])
        self.assertEqual(set(tables[0]), {0, 1, 2, 3})
        self.assertTrue({4, 5, 6}.issubset(set(tables[1] + tables[2])))
        self.assertEqual(sitting_out, [])

    def test_overflow_preferences_and_five_player_sitout(self):
        players = [LobbyPlayer(i, "Sanma") for i in range(5)] + [LobbyPlayer(i, "Yonma") for i in range(5, 8)]
        tables, sitting_out = assign_tables(players)
        self.assertEqual([len(table) for table in tables], [4, 4])
        self.assertEqual(sitting_out, [])
        self.assertCountEqual([player for table in tables for player in table], range(8))

        players = [LobbyPlayer(1, "Yonma")] + [LobbyPlayer(i, "Sanma") for i in range(2, 6)]
        tables, sitting_out = assign_tables(players)
        self.assertIn(1, tables[0])
        self.assertEqual(len(sitting_out), 1)
        self.assertCountEqual(tables[0] + sitting_out, range(1, 6))

    def test_preference_matches_are_maximized_for_all_small_rosters(self):
        for count in range(3, 21):
            for yonma_count in range(count + 1):
                for sanma_count in range(count - yonma_count + 1):
                    players = (
                        [LobbyPlayer(i, "Yonma") for i in range(yonma_count)]
                        + [LobbyPlayer(i, "Sanma") for i in range(yonma_count, yonma_count + sanma_count)]
                        + [LobbyPlayer(i) for i in range(yonma_count + sanma_count, count)]
                    )
                    tables, sitting_out = assign_tables(players)
                    yonma_seats = sum(len(table) for table in tables if len(table) == 4)
                    sanma_seats = sum(len(table) for table in tables if len(table) == 3)
                    matches = sum(
                        players[player_id].preference == ("Yonma" if len(table) == 4 else "Sanma")
                        for table in tables for player_id in table
                    )
                    with self.subTest(count=count, yonma=yonma_count, sanma=sanma_count):
                        self.assertEqual(matches, min(yonma_count, yonma_seats) + min(sanma_count, sanma_seats))
                        self.assertCountEqual([player for table in tables for player in table] + sitting_out, range(count))


if __name__ == "__main__":
    unittest.main()
