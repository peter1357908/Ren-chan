import sqlite3
from dataclasses import dataclass


@dataclass(frozen=True)
class Mapping:
    occurrence_id: str
    discord_id: int
    reminder_sent: bool


class EventStore:
    def __init__(self, path: str):
        self.connection = sqlite3.connect(path)
        self.connection.execute("""
            CREATE TABLE IF NOT EXISTS events (
                guild_id TEXT NOT NULL,
                calendar_id TEXT NOT NULL,
                occurrence_id TEXT NOT NULL,
                discord_id TEXT NOT NULL,
                reminder_sent INTEGER NOT NULL,
                PRIMARY KEY (guild_id, calendar_id, occurrence_id)
            )
        """)
        self.connection.commit()

    def mappings(self, guild_id: int, calendar_id: str) -> dict[str, Mapping]:
        rows = self.connection.execute(
            "SELECT occurrence_id, discord_id, reminder_sent FROM events "
            "WHERE guild_id = ? AND calendar_id = ?", (str(guild_id), calendar_id)
        )
        return {row[0]: Mapping(row[0], int(row[1]), bool(row[2])) for row in rows}

    def save(self, guild_id: int, calendar_id: str, occurrence_id: str,
             discord_id: int, reminder_sent: bool) -> None:
        with self.connection:
            self.connection.execute(
                "INSERT INTO events VALUES (?, ?, ?, ?, ?) "
                "ON CONFLICT(guild_id, calendar_id, occurrence_id) DO UPDATE SET "
                "discord_id=excluded.discord_id, reminder_sent=excluded.reminder_sent",
                (str(guild_id), calendar_id, occurrence_id, str(discord_id), reminder_sent)
            )

    def remove(self, guild_id: int, calendar_id: str, occurrence_id: str) -> None:
        with self.connection:
            self.connection.execute(
                "DELETE FROM events WHERE guild_id = ? AND calendar_id = ? AND occurrence_id = ?",
                (str(guild_id), calendar_id, occurrence_id)
            )

    def close(self) -> None:
        self.connection.close()
