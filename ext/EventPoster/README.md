# EventPoster

EventPoster syncs Google Calendar events to Discord. See the [setup instructions](../../README.md#recurring-events) for connecting the calendar and configuring the bot.

## Module structure

- [cog.py](./cog.py): coordinates Discord event sync, reminders and `/sync_events`.
- [calendar.py](./calendar.py): fetches, filters and selects Calendar occurrences.
- [config.py](./config.py): loads and validates the event and reminder settings.
- [store.py](./store.py): persists event mappings and reminder state in SQLite.
- [tests/](./tests/): tests selection, configuration, sync and reminders.

## Syncing events

The bot syncs at startup and every 24 hours. An officer can run `/sync_events` to reload `event_poster.toml` and sync immediately.

Within `lookahead_days` (365 by default), the bot posts the next upcoming occurrence of each recurring series and every upcoming one-off event. Excluded names and events marked private are skipped. When an occurrence is deleted from Google Calendar, sync removes its bot-managed Discord event and selects the next occurrence. Changes to the name, time, location or description update the Discord event.

Google Calendar is authoritative for bot-managed events: deleting one only on Discord may cause it to be recreated on sync. The bot leaves other Discord events alone and does not delete events that have already started. A failed Calendar fetch does not delete Discord events.

All-day events use midnight in the calendar's time zone. Events without a location use "See event description". HTML descriptions are converted to plain text: formatting and hyperlink targets are discarded, while visible link text (including visible URLs) is retained. Events exceeding Discord's field limits cause sync to fail rather than being truncated.

## Reminders

Each `[[reminders]]` entry in `event_poster.toml` specifies an exact, case-sensitive event name, Discord text channel ID, positive lead time in minutes and message. The rule applies to all events with that name; events without a rule have no reminder. If the reminder time has passed but the event has not started, an unsent reminder is sent on the next check after a successful sync. Messages support `{event_name}` and `{event_url}` placeholders. Mentions are disabled.

## State and recovery

The bot stores event mappings and reminder delivery state in `event_poster.sqlite3`. During sync, it removes mappings for events that have ended on Discord and are no longer among the upcoming Calendar events selected for posting; this does not delete the Discord event or reminder message. Keep and back up the database across deployments. Changing `calendar_id` leaves the previous calendar's mappings and Discord events untouched; clean up or migrate them deliberately.

Failures are logged in `logs/bot.log`; check the error there and correct the calendar, configuration or Discord permissions as needed. A failed sync pauses reminders until the next successful sync; run `/sync_events` to retry immediately. A reminder rejected by Discord is retried on the next minute's check without blocking other reminders. Reminders are not sent after the event starts.

If Discord accepts an event or reminder but the bot fails before recording it, a retry may create a duplicate. Remove duplicate reminders in Discord. For duplicate events, you can delete both copies and run `/sync_events` to recreate the managed event. This loses existing RSVPs, and any already-posted reminder still links to the deleted event; the bot will not resend it.

To keep RSVPs, instead delete only the untracked copy. Inspect tracked event IDs from the repository root:

```bash
python -c 'import sqlite3; db = sqlite3.connect("file:event_poster.sqlite3?mode=ro", uri=True); print(*db.execute("SELECT occurrence_id, discord_id FROM events"), sep="\n"); db.close()'
```
