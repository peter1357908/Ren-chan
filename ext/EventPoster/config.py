import string
import tomllib
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Reminder:
    channel_id: int
    minutes_before: int
    message: str


@dataclass(frozen=True)
class EventPosterConfig:
    calendar_id: str
    lookahead_days: int
    excluded_names: frozenset[str]
    reminders: dict[str, Reminder]


def load_config(path: str | Path) -> EventPosterConfig:
    with open(path, "rb") as f:
        raw = tomllib.load(f)
    if "excluded_ids" in raw:
        raise ValueError("Replace excluded_ids with excluded_names containing event names")
    if "credentials_file" in raw or "database_file" in raw:
        raise ValueError("Remove credentials_file and database_file; EventPoster uses fixed filenames")
    unknown = set(raw) - {
        "calendar_id", "lookahead_days", "excluded_names", "reminders"
    }
    if unknown:
        raise ValueError(f"Unknown event poster settings: {', '.join(sorted(unknown))}")

    def text(key: str) -> str:
        value = raw.get(key)
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{key} must be a non-empty string")
        return value

    days = raw.get("lookahead_days", 365)
    if type(days) is not int or days < 1:
        raise ValueError("lookahead_days must be a positive integer")
    excluded = raw.get("excluded_names")
    if not isinstance(excluded, list) or any(
        not isinstance(item, str) or not item.strip() for item in excluded
    ):
        raise ValueError("excluded_names must be an array of non-empty strings")

    entries = raw.get("reminders", [])
    if not isinstance(entries, list):
        raise ValueError("reminders must be an array of tables")
    reminders: dict[str, Reminder] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            raise ValueError("each reminder must be a table")
        if "google_id" in entry:
            raise ValueError("Replace reminder google_id with event_name containing the event's name")
        if set(entry) != {"event_name", "channel_id", "minutes_before", "message"}:
            raise ValueError("each reminder needs event_name, channel_id, minutes_before, and message")
        event_name = entry.get("event_name")
        channel_id = entry.get("channel_id")
        minutes = entry.get("minutes_before")
        message = entry.get("message")
        if not isinstance(event_name, str) or not event_name.strip() or event_name in reminders:
            raise ValueError("each reminder needs a unique non-empty event_name")
        if type(channel_id) is not int or channel_id <= 0:
            raise ValueError(f"invalid channel_id for reminder {event_name}")
        if type(minutes) is not int or minutes <= 0:
            raise ValueError(f"minutes_before for reminder {event_name} must be a positive integer")
        if not isinstance(message, str) or not message:
            raise ValueError(f"invalid message for reminder {event_name}")
        try:
            for _, field, format_spec, conversion in string.Formatter().parse(message):
                if field is not None and (field not in {"event_name", "event_url"} or format_spec or conversion):
                    raise ValueError("only {event_name} and {event_url} are supported")
            message.format(event_name="Event", event_url="https://discord.com/events/1/1")
        except (ValueError, KeyError) as exc:
            raise ValueError(f"invalid message for reminder {event_name}: {exc}") from exc
        reminders[event_name] = Reminder(channel_id, minutes, message)

    return EventPosterConfig(
        calendar_id=text("calendar_id"),
        lookahead_days=days,
        excluded_names=frozenset(excluded),
        reminders=reminders,
    )
