import asyncio
import logging
import re

import discord

from .lobby_assignments import GameMode, LobbyPlayer, assign_tables
from .score_entry import ScoreEntryService, TableScoreView, table_message, table_message_length


MESSAGE_LIMIT = 2000  # set to the Discord message content limit
# See: https://docs.discord.com/developers/resources/message#create-message


class LobbyView(discord.ui.LayoutView):
    roster_display = discord.ui.TextDisplay("Loading lobby...")
    join_row = discord.ui.ActionRow()
    manage_row = discord.ui.ActionRow()
    add_label = discord.ui.TextDisplay("**Add Others**")
    add_row = discord.ui.ActionRow()
    remove_label = discord.ui.TextDisplay("**Remove Others**")
    remove_row = discord.ui.ActionRow()

    def __init__(self, name: str, officer_role: str, maintainer_id: int, creator_id: int, score_service: ScoreEntryService):
        super().__init__(timeout=3600)
        self.name = discord.utils.escape_mentions(name)
        self.officer_role = officer_role
        self.maintainer_id = maintainer_id
        self.creator_id = creator_id
        self.score_service = score_service
        self.players: dict[int, LobbyPlayer] = {}
        self.closed = False
        self.lock = asyncio.Lock()
        self.roster_display.content = self.roster()

    def roster(self) -> str:
        status = " (closed)" if self.closed else ""
        players = "\n".join(
            f"<@{player.discord_id}>" + (f" - {player.preference}" if player.preference else "")
            for player in self.players.values()
        )
        return f"**Lobby: {self.name}**{status}\n**Players: {len(self.players)}**\n{players or 'No players yet.'}"

    def can_manage(self, user: discord.User | discord.Member) -> bool:
        return user.id == self.creator_id or (
            isinstance(user, discord.Member)
            and any(role.name == self.officer_role for role in user.roles)
        )

    async def update_roster_message(self, interaction: discord.Interaction) -> None:
        # Every roster edit must suppress mentions; Discord does not retain
        # the original message's allowed-mentions setting.
        if interaction.message is None:
            raise RuntimeError("Lobby interaction has no message.")
        previous = self.roster_display.content
        self.roster_display.content = self.roster()
        updated = False
        try:
            await interaction.message.edit(view=self, allowed_mentions=discord.AllowedMentions.none())
            updated = True
        finally:
            if not updated:
                self.roster_display.content = previous

    async def close_lobby(self, interaction: discord.Interaction) -> None:
        self.closed = True
        controls = [child for child in self.walk_children() if isinstance(child, (discord.ui.Button, discord.ui.UserSelect))]
        for child in controls:
            child.disabled = True
        updated = False
        try:
            await self.update_roster_message(interaction)
            updated = True
        finally:
            if not updated:
                self.closed = False
                for child in controls:
                    child.disabled = False
        self.stop()

    async def on_error(
        self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item
    ) -> None:
        logging.error("Lobby interaction failed", exc_info=(type(error), error, error.__traceback__))
        if item is self.assign and not self.closed:
            message = (
                "Table assignment could not be completed. The lobby is still open, but assignments may already "
                f"have been posted. Check the channel before trying again, or contact <@{self.maintainer_id}>."
            )
        elif self.closed:
            message = f"The lobby is closed, but the table announcement may be incomplete. Please contact <@{self.maintainer_id}>."
        else:
            message = f"An error occurred while updating the lobby. Please contact an officer or <@{self.maintainer_id}>."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    async def add_player(
        self, interaction: discord.Interaction, player_id: int, preference: GameMode | None = None
    ) -> None:
        self.players[player_id] = LobbyPlayer(player_id, preference)
        # Leave room for the closed marker.
        if len(self.roster()) + len(" (closed)") > MESSAGE_LIMIT:
            self.players.pop(player_id)
            await interaction.followup.send("This lobby is full; its roster cannot fit in a Discord message.", ephemeral=True)
            return
        updated = False
        try:
            await self.update_roster_message(interaction)
            updated = True
        finally:
            if not updated:
                self.players.pop(player_id)

    async def remove_player(self, interaction: discord.Interaction, player_id: int) -> None:
        players = self.players.copy()
        self.players.pop(player_id)
        updated = False
        try:
            await self.update_roster_message(interaction)
            updated = True
        finally:
            if not updated:
                self.players = players

    async def join_with_preference(self, interaction: discord.Interaction, preference: GameMode) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
                return
            player_id = interaction.user.id
            if player_id not in self.players:
                await self.add_player(interaction, player_id, preference)
                return
            previous = self.players[player_id]
            if previous.preference == preference:
                await interaction.followup.send(f"Your preference is already {preference}.", ephemeral=True)
                return
            self.players[player_id] = LobbyPlayer(player_id, preference)
            if len(self.roster()) + len(" (closed)") > MESSAGE_LIMIT:
                self.players[player_id] = previous
                await interaction.followup.send(
                    "Your preference cannot be displayed because the lobby roster is full.",
                    ephemeral=True,
                )
                return
            updated = False
            try:
                await self.update_roster_message(interaction)
                updated = True
            finally:
                if not updated:
                    self.players[player_id] = previous

    @join_row.button(label="Join", style=discord.ButtonStyle.success)
    async def join(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
            elif interaction.user.id in self.players:
                await interaction.followup.send("You are already in this lobby.", ephemeral=True)
            else:
                await self.add_player(interaction, interaction.user.id)

    @join_row.button(label="Join Sanma", style=discord.ButtonStyle.secondary)
    async def join_sanma(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.join_with_preference(interaction, "Sanma")

    @join_row.button(label="Join Yonma", style=discord.ButtonStyle.secondary)
    async def join_yonma(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.join_with_preference(interaction, "Yonma")

    @add_row.select(cls=discord.ui.UserSelect, placeholder="Add Others")
    async def add_others(self, interaction: discord.Interaction, select: discord.ui.UserSelect) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
            elif not self.can_manage(interaction.user):
                await interaction.followup.send("Only the lobby creator or an officer can add others.", ephemeral=True)
            elif select.values[0].id in self.players:
                await interaction.followup.send("That user is already in this lobby.", ephemeral=True)
            else:
                await self.add_player(interaction, select.values[0].id)

    @remove_row.select(cls=discord.ui.UserSelect, placeholder="Remove Others")
    async def remove_others(self, interaction: discord.Interaction, select: discord.ui.UserSelect) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
            elif not self.can_manage(interaction.user):
                await interaction.followup.send("Only the lobby creator or an officer can remove others.", ephemeral=True)
            elif select.values[0].id not in self.players:
                await interaction.followup.send("That user is not in this lobby.", ephemeral=True)
            else:
                await self.remove_player(interaction, select.values[0].id)

    @manage_row.button(label="Leave", style=discord.ButtonStyle.secondary)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
            elif interaction.user.id not in self.players:
                await interaction.followup.send("You are not in this lobby.", ephemeral=True)
            else:
                await self.remove_player(interaction, interaction.user.id)

    @manage_row.button(label="Assign Tables", style=discord.ButtonStyle.primary)
    async def assign(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
                return
            if not self.can_manage(interaction.user):
                await interaction.followup.send(
                    "Only the lobby creator or an officer can assign tables.",
                    ephemeral=True,
                )
                return
            if len(self.players) < 3:
                await interaction.followup.send("At least three players are required to assign tables.", ephemeral=True)
                return

            channel = interaction.channel
            if not isinstance(channel, discord.abc.Messageable):
                await interaction.followup.send("Cannot send table assignments in this channel.", ephemeral=True)
                return
            if interaction.message is None:
                await interaction.followup.send("Cannot find the original lobby message.", ephemeral=True)
                return

            tables, sitting_out = assign_tables(list(self.players.values()))

            name = re.sub(r"([\\\[\]_*~`|])", r"\\\1", self.name)
            heading = f"**Table assignments: [{name}](<{interaction.message.jump_url}>)**"
            messages: list[tuple[str, dict[int, list[int]], str]] = [
                (heading, {}, "")
            ]
            for number, table in enumerate(tables, start=1):
                intro, message_tables, _ = messages[-1]
                candidate = {**message_tables, number: table}
                if len(message_tables) == 25 or table_message_length(intro, candidate) > MESSAGE_LIMIT:
                    messages.append((heading, {number: table}, ""))
                else:
                    message_tables[number] = table
            if sitting_out:
                section = f"**Sitting out:** <@{sitting_out[0]}>"
                intro, message_tables, _ = messages[-1]
                if table_message_length(intro, message_tables, section) > MESSAGE_LIMIT:
                    messages.append((heading, {}, section))
                else:
                    messages[-1] = (intro, message_tables, section)

            allowed_mentions = discord.AllowedMentions(everyone=False, roles=False, users=True)
            for intro, message_tables, outro in messages:
                if message_tables:
                    view = TableScoreView(message_tables, self.score_service, intro, outro)
                    view.message = await channel.send(view.content(), allowed_mentions=allowed_mentions, view=view)
                else:
                    await channel.send(table_message(intro, {}, outro), allowed_mentions=allowed_mentions)
            await self.close_lobby(interaction)

    @manage_row.button(label="Close Lobby", style=discord.ButtonStyle.danger)
    async def close(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await interaction.response.defer()
        async with self.lock:
            if self.closed:
                await interaction.followup.send("This lobby is closed.", ephemeral=True)
            elif not self.can_manage(interaction.user):
                await interaction.followup.send("Only the lobby creator or an officer can close this lobby.", ephemeral=True)
            else:
                await self.close_lobby(interaction)
