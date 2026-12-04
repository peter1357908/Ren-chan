import asyncio
import datetime
import logging

import discord
from discord import app_commands
from discord.ext import commands, tasks

from global_stuff import assert_getenv

from .calendar import CalendarEvent, fetch_events
from .config import load_config
from .store import EventStore

GUILD_ID = int(assert_getenv("guild_id"))
OFFICER_ROLE = assert_getenv("officer_role")
CONFIG_FILE = "event_poster.toml"
DATABASE_FILE = "event_poster.sqlite3"


class EventPoster(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self.config = load_config(CONFIG_FILE)
        self.store = EventStore(DATABASE_FILE)
        self.lock = asyncio.Lock()
        self.active_events: dict[str, tuple[CalendarEvent, discord.ScheduledEvent]] = {}
        self.guild: discord.Guild | None = None

    async def cog_load(self):
        self.sync_loop.start()
        self.reminder_loop.start()

    async def cog_unload(self):
        self.sync_loop.cancel()
        self.reminder_loop.cancel()
        async with self.lock:
            self.store.close()

    async def _sync(self) -> str:
        async with self.lock:
            self.active_events = {}
            config = load_config(CONFIG_FILE)
            self.config = config
            if self.guild is None:
                self.guild = self.bot.get_guild(GUILD_ID)
            if self.guild is None:
                raise RuntimeError(f"Configured guild {GUILD_ID} is not available")
            for reminder in config.reminders.values():
                if not isinstance(self.guild.get_channel(reminder.channel_id), discord.TextChannel):
                    raise ValueError(f"Reminder channel {reminder.channel_id} is not a text channel in this guild")
            now = datetime.datetime.now(datetime.UTC)
            selected = await asyncio.to_thread(fetch_events, config, now)
            discord_events = await self.guild.fetch_scheduled_events()
            discord_by_id = {event.id: event for event in discord_events}
            mappings = self.store.mappings(self.guild.id, config.calendar_id)
            selected_ids = {event.occurrence_id for event in selected}
            created = updated = removed = 0

            for occurrence_id, mapping in mappings.items():
                if occurrence_id in selected_ids:
                    continue
                existing = discord_by_id.get(mapping.discord_id)
                if existing is not None and existing.start_time > now:
                    await existing.delete(reason="Google Calendar event no longer selected")
                    removed += 1
                if (existing is None or existing.start_time > now
                        or (existing.end_time is not None and existing.end_time <= now)):
                    self.store.remove(self.guild.id, config.calendar_id, occurrence_id)

            active = {}
            for event in selected:
                mapping = mappings.get(event.occurrence_id)
                existing = discord_by_id.get(mapping.discord_id) if mapping else None
                reminder_sent = mapping.reminder_sent if mapping else False
                if existing is None:
                    existing = await self.guild.create_scheduled_event(
                        name=event.name,
                        description=event.description,
                        start_time=event.start,
                        end_time=event.end,
                        entity_type=discord.EntityType.external,
                        privacy_level=discord.PrivacyLevel.guild_only,
                        location=event.location,
                        reason="Google Calendar sync",
                    )
                    self.store.save(self.guild.id, config.calendar_id, event.occurrence_id, existing.id, reminder_sent)
                    created += 1
                elif (existing.name != event.name or (existing.description or "") != event.description
                      or existing.location != event.location or existing.start_time != event.start
                      or existing.end_time != event.end):
                    existing = await existing.edit(
                        name=event.name, description=event.description, location=event.location,
                        start_time=event.start, end_time=event.end, reason="Google Calendar sync"
                    )
                    updated += 1
                active[event.occurrence_id] = (event, existing)

            self.active_events = active
            result = f"Calendar sync complete: {created} created, {updated} updated, {removed} removed."
            logging.info(result)
            return result

    async def _send_due_reminders(self) -> None:
        async with self.lock:
            if self.guild is None:
                return
            now = datetime.datetime.now(datetime.UTC)
            mappings = self.store.mappings(self.guild.id, self.config.calendar_id)
            for occurrence_id, (event, scheduled_event) in self.active_events.items():
                reminder = self.config.reminders.get(event.name)
                mapping = mappings.get(occurrence_id)
                if reminder is None or mapping is None or mapping.reminder_sent:
                    continue
                if now >= event.start or now < event.start - datetime.timedelta(minutes=reminder.minutes_before):
                    continue
                channel = self.guild.get_channel(reminder.channel_id)
                if not isinstance(channel, discord.TextChannel):
                    logging.error("Reminder channel %s is not a text channel in this guild", reminder.channel_id)
                    continue
                try:
                    try:
                        current = await self.guild.fetch_scheduled_event(scheduled_event.id)
                    except discord.NotFound:
                        logging.warning("Event %s no longer exists on Discord; sync before sending its reminder", occurrence_id)
                        continue
                    if current.status != discord.EventStatus.scheduled or current.start_time != event.start:
                        logging.warning("Event %s changed on Discord; sync before sending its reminder", occurrence_id)
                        continue
                    await channel.send(
                        reminder.message.format(event_name=current.name, event_url=current.url),
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                except (discord.HTTPException, OSError):
                    logging.exception("Failed to check or send reminder for %s (%s)", event.name, occurrence_id)
                    continue
                self.store.save(self.guild.id, self.config.calendar_id, occurrence_id, scheduled_event.id, True)

    @tasks.loop(hours=24, reconnect=True)
    async def sync_loop(self):
        try:
            await self._sync()
        except Exception:
            logging.exception("Automatic Calendar sync failed")

    @sync_loop.before_loop
    async def before_sync_loop(self):
        await self.bot.wait_until_ready()

    @tasks.loop(minutes=1, reconnect=True)
    async def reminder_loop(self):
        try:
            await self._send_due_reminders()
        except Exception:
            logging.exception("Reminder check failed")

    @reminder_loop.before_loop
    async def before_reminder_loop(self):
        await self.bot.wait_until_ready()

    @app_commands.command(name="sync_events", description="Sync Google Calendar events and reload reminder settings.")
    @app_commands.checks.has_role(OFFICER_ROLE)
    async def sync_events(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        try:
            result = await self._sync()
        except Exception:
            logging.exception("Manual Calendar sync failed")
            await interaction.followup.send("Calendar sync failed. Check the bot log for details.", ephemeral=True)
            return
        await interaction.followup.send(result, ephemeral=True)

async def setup(bot: commands.Bot):
    logging.info("Loading cog `%s`...", EventPoster.__name__)
    await bot.add_cog(EventPoster(bot), guild=discord.Object(id=GUILD_ID))
