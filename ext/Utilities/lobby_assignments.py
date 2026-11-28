"""Keep table assignment independent of Discord for easier testing."""

import random
from dataclasses import dataclass
from typing import Literal


GameMode = Literal["Sanma", "Yonma"]


@dataclass(frozen=True)
class LobbyPlayer:
    discord_id: int
    preference: GameMode | None = None


def assign_tables(players: list[LobbyPlayer]) -> tuple[list[list[int]], list[int]]:
    """Return tables in seat order and any players sitting out."""
    # Reject rosters that cannot produce valid assignments.
    if len(players) < 3:
        raise ValueError("At least three players are required to assign tables.")
    if len({player.discord_id for player in players}) != len(players):
        raise ValueError("Players must not appear more than once.")

    # Shuffle without changing the lobby roster; for five players, seat four.
    players = players.copy()
    random.shuffle(players)
    seated_count = 4 if len(players) == 5 else len(players)

    # Maximize four-player tables while leaving a multiple of three.
    four_player_tables = seated_count // 4
    while (seated_count - 4 * four_player_tables) % 3:
        four_player_tables -= 1
    three_player_tables = (seated_count - 4 * four_player_tables) // 3

    yonma_capacity = four_player_tables * 4
    sanma_capacity = three_player_tables * 3

    # Reserve seats for preferences; put overflow and undecided players aside.
    yonma: list[LobbyPlayer] = []
    sanma: list[LobbyPlayer] = []
    remaining: list[LobbyPlayer] = []
    for player in players:
        if player.preference == "Yonma" and len(yonma) < yonma_capacity:
            yonma.append(player)
        elif player.preference == "Sanma" and len(sanma) < sanma_capacity:
            sanma.append(player)
        else:
            remaining.append(player)

    # Fill remaining yonma seats, then sanma seats; shuffle each group for seats.
    for group, capacity in ((yonma, yonma_capacity), (sanma, sanma_capacity)):
        needed = capacity - len(group)
        group.extend(remaining[:needed])
        del remaining[:needed]
        random.shuffle(group)

    # Split each group into tables in seat order; any leftover player sits out.
    tables = []
    for group, size in ((yonma, 4), (sanma, 3)):
        for offset in range(0, len(group), size):
            tables.append([player.discord_id for player in group[offset:offset + size]])
    return tables, [player.discord_id for player in remaining]
