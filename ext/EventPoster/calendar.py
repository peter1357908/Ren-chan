import datetime
from dataclasses import dataclass
from html.parser import HTMLParser
from urllib.parse import quote
from zoneinfo import ZoneInfo

from google.auth.transport.requests import AuthorizedSession
from google.oauth2 import service_account

from .config import EventPosterConfig

CREDENTIALS_FILE = "gs_service_account.json"


class _PlainText(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.links: list[str | None] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"br", "p", "div", "li"}:
            self.parts.append("\n")
        if tag == "a":
            self.links.append(dict(attrs).get("href"))

    def handle_endtag(self, tag: str) -> None:
        if tag == "a" and self.links:
            href = self.links.pop()
            if href:
                self.parts.append(f" ({href})")

    def handle_data(self, data: str) -> None:
        self.parts.append(data)


@dataclass(frozen=True)
class CalendarEvent:
    occurrence_id: str
    event_id: str
    series_id: str | None
    name: str
    description: str
    location: str
    start: datetime.datetime
    end: datetime.datetime


def _datetime(value: dict, time_zone: ZoneInfo) -> datetime.datetime:
    if "dateTime" in value:
        result = datetime.datetime.fromisoformat(value["dateTime"].replace("Z", "+00:00"))
        if result.tzinfo is None:
            result = result.replace(tzinfo=ZoneInfo(value.get("timeZone", time_zone.key)))
        return result
    return datetime.datetime.combine(datetime.date.fromisoformat(value["date"]), datetime.time(), time_zone)


def select_events(items: list[dict], calendar_time_zone: str, now: datetime.datetime,
                  excluded_names: frozenset[str]) -> list[CalendarEvent]:
    time_zone = ZoneInfo(calendar_time_zone)
    events = []
    for item in items:
        if item.get("status") == "cancelled" or item.get("visibility") == "private":
            continue
        name = item.get("summary", "")
        if name in excluded_names:
            continue
        event_id = item["id"]
        series_id = item.get("recurringEventId")
        start = _datetime(item["start"], time_zone)
        end = _datetime(item["end"], time_zone)
        if start <= now:
            continue
        location = item.get("location") or "See event description"
        parser = _PlainText()
        parser.feed(item.get("description") or "")
        description = "".join(parser.parts).strip()
        if not name or len(name) > 100 or len(description) > 1000 or len(location) > 100 or end <= start:
            raise ValueError(f"Calendar event {event_id} has invalid Discord event fields")
        original = item.get("originalStartTime")
        if series_id and not original:
            raise ValueError(f"Recurring event {event_id} is missing originalStartTime")
        occurrence_id = (
            f"{series_id}|{_datetime(original, time_zone).astimezone(datetime.UTC).isoformat()}"
            if series_id and original else event_id
        )
        events.append(CalendarEvent(occurrence_id, event_id, series_id, name, description, location, start, end))

    events.sort(key=lambda event: event.start)
    selected = []
    seen_series: set[str] = set()
    for event in events:
        if event.series_id:
            if event.series_id in seen_series:
                continue
            seen_series.add(event.series_id)
        selected.append(event)
    return selected


def fetch_events(config: EventPosterConfig, now: datetime.datetime) -> list[CalendarEvent]:
    credentials = service_account.Credentials.from_service_account_file(
        CREDENTIALS_FILE, scopes=["https://www.googleapis.com/auth/calendar.events.readonly"]
    )
    session = AuthorizedSession(credentials)
    url = f"https://www.googleapis.com/calendar/v3/calendars/{quote(config.calendar_id, safe='')}/events"
    params = {
        "singleEvents": "true",
        "orderBy": "startTime",
        "timeMin": now.isoformat(),
        "timeMax": (now + datetime.timedelta(days=config.lookahead_days)).isoformat(),
        "maxResults": 2500,
    }
    items = []
    calendar_time_zone: str
    try:
        while True:
            response = session.get(url, params=params, timeout=30)
            response.raise_for_status()
            payload = response.json()
            if payload.get("accessRole") not in {"reader", "writer", "owner"}:
                raise ValueError("Calendar access must include event details, not just free/busy")
            calendar_time_zone = payload["timeZone"]
            items.extend(payload["items"])
            token = payload.get("nextPageToken")
            if not token:
                break
            params["pageToken"] = token
    finally:
        session.close()
    return select_events(items, calendar_time_zone, now, config.excluded_names)
