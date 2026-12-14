import datetime
import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

os.environ.setdefault("guild_id", "123")
os.environ.setdefault("officer_role", "Officer")

import discord

from ext.EventPoster.calendar import CalendarEvent, fetch_events, select_events
from ext.EventPoster.cog import EventPoster, OFFICER_ROLE
from ext.EventPoster.config import load_config

UTC = datetime.UTC
NOW = datetime.datetime(2026, 1, 1, tzinfo=UTC)


def google_event(event_id, day, series=None, **extra):
    start = NOW + datetime.timedelta(days=day)
    event = {
        "id": event_id,
        "summary": event_id,
        "start": {"dateTime": start.isoformat()},
        "end": {"dateTime": (start + datetime.timedelta(hours=2)).isoformat()},
        "location": "Club",
    }
    if series:
        event["recurringEventId"] = series
        event["originalStartTime"] = {"dateTime": start.isoformat()}
    return event | extra


class CalendarTests(unittest.TestCase):
    def test_selects_next_per_series_and_one_offs_after_exclusions(self):
        events = [
            google_event("early", 1, "series", summary="Skip"),
            google_event("later", 8, "series"),
            google_event("other", 2),
            google_event("officers", 3, "officers-series", summary="QCR Officer Meeting"),
            google_event("officers2", 4, "new-series", summary="QCR Officer Meeting"),
            google_event("officers3", 5, summary="QCR Officer Meeting"),
            google_event("different-case", 6, summary="qcr officer meeting"),
            google_event("private", 4, visibility="private"),
        ]
        result = select_events(events, "UTC", NOW, frozenset({"Skip", "QCR Officer Meeting"}))
        self.assertEqual([event.event_id for event in result], ["other", "different-case", "later"])

    def test_rescheduled_occurrence_keeps_original_identity(self):
        event = google_event("instance", 2, "series")
        original = select_events([event], "UTC", NOW, frozenset())[0]
        event["start"] = {"dateTime": (NOW + datetime.timedelta(days=5)).isoformat()}
        event["end"] = {"dateTime": (NOW + datetime.timedelta(days=5, hours=2)).isoformat()}
        moved = select_events([event], "UTC", NOW, frozenset())[0]
        self.assertEqual(original.occurrence_id, moved.occurrence_id)

    def test_fetch_requires_all_pages_and_read_access(self):
        config = SimpleNamespace(calendar_id="calendar", lookahead_days=30, excluded_names=frozenset({"a"}))
        first = MagicMock()
        first.json.return_value = {"accessRole": "reader", "timeZone": "UTC", "items": [google_event("a", 1)], "nextPageToken": "more"}
        second = MagicMock()
        second.json.return_value = {"accessRole": "reader", "timeZone": "UTC", "items": [google_event("b", 2)]}
        session = MagicMock()
        session.get.side_effect = [first, second]
        with patch("ext.EventPoster.calendar.service_account.Credentials.from_service_account_file") as credentials, \
             patch("ext.EventPoster.calendar.AuthorizedSession", return_value=session):
            self.assertEqual([e.event_id for e in fetch_events(config, NOW)], ["b"])
            credentials.assert_called_once_with(
                "gs_service_account.json", scopes=["https://www.googleapis.com/auth/calendar.events.readonly"]
            )
            self.assertEqual(session.get.call_count, 2)
            second.raise_for_status.side_effect = RuntimeError("page failed")
            session.get.side_effect = [first, second]
            with self.assertRaisesRegex(RuntimeError, "page failed"):
                fetch_events(config, NOW)

    def test_invalid_calendar_event_fails_before_sync(self):
        event = google_event("bad", 1, summary="")
        with self.assertRaisesRegex(ValueError, "invalid Discord"):
            select_events([event], "UTC", NOW, frozenset())

    def test_description_retains_text_without_rich_text_formatting(self):
        event = google_event(
            "meeting", 1,
            description=(
                '<p>Details: <a href="https://example.com"><b>website &amp; more</b></a>'
                '<br>Visit <a href="https://example.org">https://example.org</a></p>'
                '<div><i>Next</i> line</div>'
            ),
        )
        result = select_events([event], "UTC", NOW, frozenset())[0]
        self.assertEqual(result.description, "Details: website & more\nVisit https://example.org\nNext line")

    def test_description_ignores_link_target_for_field_limit(self):
        event = google_event("meeting", 1, description=f'<a href="https://example.com/{"x" * 1000}">Details</a>')
        result = select_events([event], "UTC", NOW, frozenset())[0]
        self.assertEqual(result.description, "Details")


class ConfigTests(unittest.TestCase):
    def test_rejects_misspelled_exclusion_setting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            path.write_text('calendar_id = "cal"\nexclude_ids = []\n')
            with self.assertRaisesRegex(ValueError, "Unknown"):
                load_config(path)

    def test_requires_excluded_names_and_rejects_old_excluded_ids(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            base = 'calendar_id = "cal"\n'
            path.write_text(base + 'excluded_names = ["QCR Officer Meeting"]\n')
            self.assertEqual(load_config(path).excluded_names, frozenset({"QCR Officer Meeting"}))
            for setting in ('excluded_ids = ["old-id"]\n', '', 'excluded_names = [""]\n'):
                with self.subTest(setting=setting):
                    path.write_text(base + setting)
                    with self.assertRaises(ValueError):
                        load_config(path)

    def test_reminder_requires_unique_event_name_and_rejects_old_id(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            base = 'calendar_id = "cal"\nexcluded_names = []\n'
            rule = '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 60\nmessage = "Hello"\n'
            path.write_text(base + rule)
            self.assertIn("Club", load_config(path).reminders)
            for entry in (rule + rule, rule.replace('event_name = "Club"', 'google_id = "id"'),
                          rule.replace('event_name = "Club"', 'event_name = ""')):
                with self.subTest(entry=entry):
                    path.write_text(base + entry)
                    with self.assertRaises(ValueError):
                        load_config(path)

    def test_reminder_lead_time_must_be_positive(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            base = ('calendar_id = "cal"\nexcluded_names = []\n'
                    '[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\n'
                    'message = "Hello"\n')
            for minutes in (0, -1):
                with self.subTest(minutes=minutes):
                    path.write_text(base + f"minutes_before = {minutes}\n")
                    with self.assertRaisesRegex(ValueError, "must be a positive integer"):
                        load_config(path)
            path.write_text(base + "minutes_before = 1\n")
            self.assertEqual(load_config(path).reminders["Club"].minutes_before, 1)

    def test_removed_filename_settings_are_rejected_and_lookahead_is_configurable(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "config.toml"
            base = 'calendar_id = "cal"\nexcluded_names = []\n'
            path.write_text(base + "lookahead_days = 30\n")
            self.assertEqual(load_config(path).lookahead_days, 30)
            for setting in ('credentials_file = "other.json"\n', 'database_file = "other.sqlite3"\n'):
                with self.subTest(setting=setting):
                    path.write_text(base + setting)
                    with self.assertRaisesRegex(ValueError, "fixed filenames"):
                        load_config(path)


class SyncTests(unittest.IsolatedAsyncioTestCase):
    async def test_sync_command_requires_officer_role(self):
        command = EventPoster.sync_events
        officer = SimpleNamespace(user=SimpleNamespace(roles=[SimpleNamespace(name=OFFICER_ROLE)]))
        other = SimpleNamespace(user=SimpleNamespace(roles=[]))
        self.assertIsNone(command.default_permissions)
        self.assertTrue(await command._check_can_run(officer))
        with self.assertRaises(discord.app_commands.MissingRole):
            await command._check_can_run(other)

    async def asyncSetUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.config_path = Path(self.directory.name) / "config.toml"
        self.database_path = Path(self.directory.name) / "state.sqlite3"
        self.config_path.write_text(
            'calendar_id = "cal"\nexcluded_names = []\n'
        )
        self.config_patch = patch("ext.EventPoster.cog.CONFIG_FILE", str(self.config_path))
        self.config_patch.start()
        self.addCleanup(self.config_patch.stop)
        self.database_patch = patch("ext.EventPoster.cog.DATABASE_FILE", str(self.database_path))
        self.database_patch.start()
        self.addCleanup(self.database_patch.stop)
        self.cog = EventPoster(MagicMock())
        self.addCleanup(self.cog.store.close)
        self.guild = SimpleNamespace(
            id=123,
            fetch_scheduled_events=AsyncMock(return_value=[]),
            create_scheduled_event=AsyncMock(),
            fetch_scheduled_event=AsyncMock(),
            get_channel=MagicMock(),
        )
        self.cog.guild = self.guild
        self.start = datetime.datetime.now(UTC) + datetime.timedelta(days=1)
        self.event = CalendarEvent("series|original", "instance", "series", "Club", "Details", "Club", self.start, self.start + datetime.timedelta(hours=2))

    def discord_event(self, event_id=42, name="Club"):
        event = SimpleNamespace(
            id=event_id, name=name, description="Details", location="Club",
            start_time=self.start, end_time=self.start + datetime.timedelta(hours=2),
            status=discord.EventStatus.scheduled,
            url=f"https://discord.com/events/123/{event_id}",
            delete=AsyncMock(), edit=AsyncMock(),
        )
        return event

    async def sync_with(self, events):
        with patch("ext.EventPoster.cog.fetch_events", return_value=events):
            return await self.cog._sync()

    async def test_only_managed_events_are_deleted_and_next_occurrence_is_posted(self):
        old = self.discord_event(42)
        discord_only = self.discord_event(99)
        new = self.discord_event(43)
        self.guild.fetch_scheduled_events.return_value = [old, discord_only]
        self.guild.create_scheduled_event.return_value = new
        self.cog.store.save(123, "cal", "old", 42, False)
        await self.sync_with([self.event])
        old.delete.assert_awaited_once()
        discord_only.delete.assert_not_awaited()
        self.assertEqual(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].discord_id, 43)
        self.guild.fetch_scheduled_events.return_value = [new, discord_only]
        await self.sync_with([self.event])
        self.guild.create_scheduled_event.assert_awaited_once()

    async def test_sync_cleans_finished_mappings_without_deleting_discord_events(self):
        now = datetime.datetime.now(UTC)
        finished = self.discord_event(40)
        finished.start_time = now - datetime.timedelta(hours=3)
        finished.end_time = now - datetime.timedelta(hours=1)
        ongoing = self.discord_event(41)
        ongoing.start_time = now - datetime.timedelta(hours=1)
        ongoing.end_time = now + datetime.timedelta(hours=1)
        unknown_end = self.discord_event(42)
        unknown_end.start_time = now - datetime.timedelta(hours=1)
        unknown_end.end_time = None
        self.guild.fetch_scheduled_events.return_value = [finished, ongoing, unknown_end]
        for key, event in (("finished", finished), ("ongoing", ongoing), ("unknown", unknown_end)):
            self.cog.store.save(123, "cal", key, event.id, True)

        await self.sync_with([])

        self.assertEqual(set(self.cog.store.mappings(123, "cal")), {"ongoing", "unknown"})
        finished.delete.assert_not_awaited()
        ongoing.delete.assert_not_awaited()
        unknown_end.delete.assert_not_awaited()

    async def test_sync_keeps_mapping_for_selected_rescheduled_occurrence(self):
        old = self.discord_event()
        old.start_time = datetime.datetime.now(UTC) - datetime.timedelta(hours=3)
        old.end_time = datetime.datetime.now(UTC) - datetime.timedelta(hours=1)
        old.edit.return_value = self.discord_event()
        self.guild.fetch_scheduled_events.return_value = [old]
        self.cog.store.save(123, "cal", self.event.occurrence_id, old.id, True)

        await self.sync_with([self.event])

        mapping = self.cog.store.mappings(123, "cal")[self.event.occurrence_id]
        self.assertEqual(mapping.discord_id, old.id)
        self.assertTrue(mapping.reminder_sent)
        old.delete.assert_not_awaited()

    async def test_new_exclusion_removes_managed_event_and_stops_reminders(self):
        scheduled = self.discord_event()
        self.guild.create_scheduled_event.return_value = scheduled
        item = google_event("instance", 1, "series", summary="Club")
        item["start"] = {"dateTime": self.start.isoformat()}
        item["end"] = {"dateTime": self.event.end.isoformat()}
        item["originalStartTime"] = {"dateTime": self.start.isoformat()}

        def fetch(config, now):
            return select_events([item], "UTC", now, config.excluded_names)

        with patch("ext.EventPoster.cog.fetch_events", side_effect=fetch):
            await self.cog._sync()
            self.guild.fetch_scheduled_events.return_value = [scheduled]
            self.config_path.write_text(self.config_path.read_text().replace(
                "excluded_names = []", 'excluded_names = ["Club"]'
            ))
            await self.cog._sync()
        scheduled.delete.assert_awaited_once()
        self.assertEqual(self.cog.active_events, {})
        self.assertEqual(self.cog.store.mappings(123, "cal"), {})

    async def test_failed_calendar_fetch_does_not_delete_anything(self):
        old = self.discord_event()
        self.guild.fetch_scheduled_events.return_value = [old]
        self.cog.store.save(123, "cal", "old", 42, False)
        with patch("ext.EventPoster.cog.fetch_events", side_effect=RuntimeError("calendar unavailable")):
            with self.assertRaisesRegex(RuntimeError, "calendar unavailable"):
                await self.cog._sync()
        old.delete.assert_not_awaited()

    async def test_failed_creation_is_retried(self):
        created = self.discord_event()
        self.guild.create_scheduled_event.side_effect = [TimeoutError("unknown outcome"), created]
        with self.assertRaises(TimeoutError):
            await self.sync_with([self.event])
        self.assertEqual(self.cog.store.mappings(123, "cal"), {})
        await self.sync_with([self.event])
        self.assertEqual(self.guild.create_scheduled_event.await_count, 2)
        self.assertEqual(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].discord_id, created.id)

    async def test_failed_mapping_write_is_retried(self):
        created = self.discord_event()
        self.guild.create_scheduled_event.return_value = created
        with patch.object(self.cog.store, "save", side_effect=sqlite3.OperationalError("disk unavailable")):
            with self.assertRaises(sqlite3.OperationalError):
                await self.sync_with([self.event])
        self.assertEqual(self.cog.store.mappings(123, "cal"), {})
        self.guild.create_scheduled_event.return_value = self.discord_event(43)
        await self.sync_with([self.event])
        self.assertEqual(self.guild.create_scheduled_event.await_count, 2)
        self.assertEqual(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].discord_id, 43)

    async def test_changed_event_is_updated_in_place(self):
        old = self.discord_event(name="Old name")
        updated = self.discord_event()
        old.edit.return_value = updated
        self.guild.fetch_scheduled_events.return_value = [old]
        self.cog.store.save(123, "cal", self.event.occurrence_id, 42, False)
        await self.sync_with([self.event])
        old.edit.assert_awaited_once()
        self.guild.create_scheduled_event.assert_not_awaited()

    async def test_reminder_sent_once_and_removed_event_has_no_reminder(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder: {event_name} {event_url}"\n'
        )
        scheduled = self.discord_event()
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        self.guild.get_channel.return_value = channel
        self.guild.fetch_scheduled_event.return_value = scheduled
        self.guild.create_scheduled_event.return_value = scheduled
        await self.sync_with([self.event])
        await self.cog._send_due_reminders()
        await self.cog._send_due_reminders()
        channel.send.assert_awaited_once()
        self.guild.fetch_scheduled_events.return_value = [scheduled]
        await self.sync_with([])
        await self.cog._send_due_reminders()
        channel.send.assert_awaited_once()

    async def test_reminder_state_survives_restart(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        scheduled = self.discord_event()
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        self.guild.get_channel.return_value = channel
        self.guild.fetch_scheduled_event.return_value = scheduled
        self.guild.create_scheduled_event.return_value = scheduled
        await self.sync_with([self.event])
        await self.cog._send_due_reminders()
        self.assertEqual(channel.send.await_args.args[0], "Reminder Club")

        restarted = EventPoster(MagicMock())
        self.addCleanup(restarted.store.close)
        restarted.guild = self.guild
        self.guild.fetch_scheduled_events.return_value = [scheduled]
        with patch("ext.EventPoster.cog.fetch_events", return_value=[self.event]):
            await restarted._sync()
        await restarted._send_due_reminders()
        channel.send.assert_awaited_once()

    async def test_failed_reminder_is_retried(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        scheduled = self.discord_event()
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock(side_effect=[TimeoutError("unknown outcome"), None])
        self.guild.get_channel.return_value = channel
        self.guild.fetch_scheduled_event.return_value = scheduled
        self.guild.create_scheduled_event.return_value = scheduled
        await self.sync_with([self.event])
        with self.assertLogs(level="ERROR") as logs:
            await self.cog._send_due_reminders()
        self.assertIn(self.event.occurrence_id, logs.output[0])
        self.assertFalse(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].reminder_sent)
        await self.cog._send_due_reminders()
        await self.cog._send_due_reminders()
        self.assertEqual(channel.send.await_count, 2)
        self.assertTrue(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].reminder_sent)

    async def test_failed_reminder_does_not_block_other_reminders(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        other = CalendarEvent("other", "other", None, "Club", "Details", "Club",
                              self.start, self.event.end)
        scheduled = [self.discord_event(42), self.discord_event(43)]
        channel = MagicMock(spec=discord.TextChannel)
        response = MagicMock(status=403, reason="Forbidden")
        channel.send = AsyncMock(side_effect=[discord.Forbidden(response, "Missing Permissions"), None,
                                              discord.Forbidden(response, "Missing Permissions")])
        self.guild.get_channel.return_value = channel
        self.guild.fetch_scheduled_event.side_effect = [scheduled[0], scheduled[1], scheduled[0]]
        self.guild.create_scheduled_event.side_effect = scheduled
        await self.sync_with([self.event, other])

        with self.assertLogs(level="ERROR") as logs:
            await self.cog._send_due_reminders()
        self.assertIn(self.event.occurrence_id, logs.output[0])
        mappings = self.cog.store.mappings(123, "cal")
        self.assertFalse(mappings[self.event.occurrence_id].reminder_sent)
        self.assertTrue(mappings[other.occurrence_id].reminder_sent)
        with self.assertLogs(level="ERROR"):
            await self.cog._send_due_reminders()
        self.assertEqual(channel.send.await_count, 3)

    async def test_recreated_event_keeps_sent_reminder_state(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        self.cog.store.save(123, "cal", self.event.occurrence_id, 42, True)
        self.guild.create_scheduled_event.return_value = self.discord_event(43)
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        self.guild.get_channel.return_value = channel
        await self.sync_with([self.event])
        await self.cog._send_due_reminders()
        self.assertTrue(self.cog.store.mappings(123, "cal")[self.event.occurrence_id].reminder_sent)
        channel.send.assert_not_awaited()

    async def test_rescheduling_recalculates_reminder_time(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        scheduled = self.discord_event()
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        self.guild.get_channel.return_value = channel
        self.guild.create_scheduled_event.return_value = scheduled
        await self.sync_with([self.event])

        moved_start = self.start + datetime.timedelta(days=4)
        moved = CalendarEvent(self.event.occurrence_id, "instance", "series", "Club", "Details",
                              "Club", moved_start, moved_start + datetime.timedelta(hours=2))
        edited = self.discord_event()
        edited.start_time = moved.start
        edited.end_time = moved.end
        scheduled.edit.return_value = edited
        self.guild.fetch_scheduled_events.return_value = [scheduled]
        await self.sync_with([moved])
        await self.cog._send_due_reminders()
        scheduled.edit.assert_awaited_once()
        channel.send.assert_not_awaited()

    async def test_same_name_matches_new_series_and_one_off_but_not_different_case(self):
        self.config_path.write_text(
            self.config_path.read_text() +
            '\n[[reminders]]\nevent_name = "Club"\nchannel_id = 1234\nminutes_before = 2880\n'
            'message = "Reminder {event_name}"\n'
        )
        events = [
            CalendarEvent("first", "id1", "series1", "Club", "Details", "Club", self.start, self.event.end),
            CalendarEvent("second", "id2", "series2", "Club", "Details", "Club", self.start, self.event.end),
            CalendarEvent("single", "id3", None, "Club", "Details", "Club", self.start, self.event.end),
            CalendarEvent("case", "id4", None, "club", "Details", "Club", self.start, self.event.end),
        ]
        scheduled = [self.discord_event(i, event.name) for i, event in enumerate(events, 42)]
        channel = MagicMock(spec=discord.TextChannel)
        channel.send = AsyncMock()
        self.guild.get_channel.return_value = channel
        self.guild.create_scheduled_event.side_effect = scheduled
        self.guild.fetch_scheduled_event.side_effect = scheduled[:3]
        await self.sync_with(events)
        await self.cog._send_due_reminders()
        self.assertEqual(channel.send.await_count, 3)
        self.guild.fetch_scheduled_event.assert_any_await(42)
        self.guild.fetch_scheduled_event.assert_any_await(43)
        self.guild.fetch_scheduled_event.assert_any_await(44)

    async def test_failed_config_reload_disables_stale_reminders(self):
        self.cog.active_events[self.event.occurrence_id] = (self.event, self.discord_event())
        self.config_path.write_text("invalid = true")
        with self.assertRaises(ValueError):
            await self.cog._sync()
        self.assertEqual(self.cog.active_events, {})


if __name__ == "__main__":
    unittest.main()
