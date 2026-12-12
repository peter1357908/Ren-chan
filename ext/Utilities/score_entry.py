"""Reusable private score-entry forms and table selector."""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import Awaitable, Callable, Literal

import discord


SEATS = ("East", "South", "West", "North")
# Match the range of Discord slash-command INTEGER options.
MAX_DISCORD_INTEGER = 2**53 - 1
MAX_LABEL_NAME_LENGTH = 20
# Reserve message space for a table status and report link added after submission.
TABLE_STATUS_RESERVE = 120
GameLength = Literal["Hanchan", "Tonpuu"]
Leaderboard = Literal["Club Leaderboard", "Friendly Leaderboard"]
TableStatus = Literal["open", "submitting", "recorded", "check"]


@dataclass(frozen=True)
class ScoreSubmission:
    leaderboard: Leaderboard
    game_length: GameLength
    players: tuple[discord.Member, ...]
    scores: tuple[int, ...]
    leftover: int
    chombo: tuple[int, int, int, int]


@dataclass(frozen=True)
class ScoreEntryService:
    officer_role: str
    elder_role: str
    maintainer_id: int
    submit: Callable[[ScoreSubmission], Awaitable[str]]
    sanma_starting_points: int
    yonma_starting_points: int

    def authorized(self, user: discord.User | discord.Member) -> bool:
        # TODO: Allow other users to submit Club scores pending officer/elder approval.
        return isinstance(user, discord.Member) and any(
            role.name in (self.officer_role, self.elder_role) for role in user.roles
        )


@dataclass
class ScoreDraft:
    service: ScoreEntryService
    owner_id: int
    seats: list[str]
    scores: list[str] = field(default_factory=lambda: ["", "", "", ""])
    length: str = ""
    leftover: str = "0"
    chombo: list[str] = field(default_factory=lambda: ["0", "0", "0", "0"])
    revision: int = 0
    attempted: bool = False
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    names: dict[int, str] = field(default_factory=dict)
    table_view: "TableScoreView | None" = None
    table_number: int | None = None


async def check_access(interaction: discord.Interaction, owner_id: int) -> bool:
    if interaction.user.id != owner_id:
        await interaction.response.send_message("This score entry belongs to another user.", ephemeral=True)
        return False
    return True


def short_name(name: str) -> str:
    return name if len(name) <= MAX_LABEL_NAME_LENGTH else name[:MAX_LABEL_NAME_LENGTH - 1] + "…"


def seat_label(draft: ScoreDraft, index: int, field_name: str = "") -> str:
    label = f"{SEATS[index]} {field_name}".strip()
    player = draft.seats[index].strip()
    name = draft.names.get(int(player)) if player.isdigit() else None
    return f"{label} — {short_name(name)}" if name else label


def parse_seats(draft: ScoreDraft) -> tuple[int, ...]:
    count = 4 if draft.seats[3].strip() else 3
    ids = []
    for seat, value in zip(SEATS[:count], draft.seats[:count]):
        match = re.fullmatch(r"(?:<@!?(\d+)>|(\d+))", value.strip())
        if not match:
            raise ValueError(f"{seat} must be a Discord user ID or user mention.")
        ids.append(int(match.group(1) or match.group(2)))
    if len(set(ids)) != count:
        raise ValueError("Each seat must have a different player.")
    return tuple(ids)


def parse_integer(value: str, label: str) -> int:
    try:
        number = int(value.strip())
    except ValueError:
        raise ValueError(f"{label} must be an integer.") from None
    if not -MAX_DISCORD_INTEGER <= number <= MAX_DISCORD_INTEGER:
        raise ValueError(f"{label} is outside Discord's supported integer range.")
    return number


def parse_scores(draft: ScoreDraft) -> tuple[GameLength, tuple[int, ...]]:
    length = draft.length.strip().casefold()
    if length not in ("hanchan", "tonpuu"):
        raise ValueError("Game length must be Hanchan or Tonpuu.")
    count = 4 if draft.seats[3].strip() else 3
    if count == 3 and draft.scores[3].strip():
        raise ValueError("Leave the North score blank for Sanma.")
    scores = []
    for seat, value in zip(SEATS[:count], draft.scores[:count]):
        score = parse_integer(value, f"{seat}'s score")
        if score % 100:
            raise ValueError(f"{seat}'s score must be a multiple of 100.")
        scores.append(score)
    return ("Hanchan" if length == "hanchan" else "Tonpuu"), tuple(scores)


def parse_adjustments(draft: ScoreDraft) -> tuple[int, tuple[int, int, int, int]]:
    leftover = parse_integer(draft.leftover.strip() or "0", "Leftover points")
    counts = [parse_integer(value.strip() or "0", f"{seat} chombo count")
              for seat, value in zip(SEATS, draft.chombo)]
    if any(count < 0 for count in counts):
        raise ValueError("Chombo counts cannot be negative.")
    if not draft.seats[3].strip() and counts[3]:
        raise ValueError("Leave the North chombo count blank or zero for Sanma.")
    return leftover, (counts[0], counts[1], counts[2], counts[3])


def review_draft(draft: ScoreDraft) -> tuple[str, list[str]]:
    """Build the private review and collect errors without discarding entered values."""
    errors = []
    try:
        parse_seats(draft)
    except ValueError as error:
        errors.append(str(error))
    try:
        _, scores = parse_scores(draft)
    except ValueError as error:
        scores = ()
        if str(error) not in errors:
            errors.append(str(error))
    try:
        leftover, _ = parse_adjustments(draft)
    except ValueError as error:
        errors.append(str(error))
        try:
            leftover = parse_integer(draft.leftover.strip() or "0", "Leftover points")
        except ValueError:
            leftover = None

    mode = "Yonma" if draft.seats[3].strip() else "Sanma"
    if scores and leftover is not None:
        starting_points = (draft.service.yonma_starting_points if mode == "Yonma"
                           else draft.service.sanma_starting_points)
        expected = len(scores) * starting_points
        total = sum(scores) + leftover
        difference = total - expected
        if difference:
            errors.append(f"Total is {abs(difference):,} points {'over' if difference > 0 else 'short'} "
                          f"(scores plus leftover: {total:,}; expected: {expected:,}).")

    def display(value: str) -> str:
        return discord.utils.escape_mentions(discord.utils.escape_markdown(value.strip())) or "not entered"

    lines = [f"**{mode} {display(draft.length)}**"]
    for seat, player, score, count in zip(SEATS, draft.seats, draft.scores, draft.chombo):
        if (seat == "North" and not player.strip() and not score.strip()
                and count.strip() in ("", "0")):
            continue
        player_text = f"<@{player.strip()}>" if player.strip().isdigit() else display(player)
        lines.append(f"{seat}: {player_text} — score: {display(score)}, chombo: {display(count.strip() or '0')}")
    lines.append(f"Leftover points: {display(draft.leftover.strip() or '0')}")
    if errors:
        lines.append("**Fix before submitting:**\n" + "\n".join(f"- {error}" for error in errors))
    else:
        lines.append("Scores and leftover points add up. Choose a leaderboard to submit.")
    return "\n".join(lines), errors


class ScoreModal(discord.ui.Modal):
    def __init__(self, draft: ScoreDraft, title: str):
        super().__init__(title=title, timeout=900)
        self.draft = draft
        self.revision = draft.revision

    async def on_error(self, interaction: discord.Interaction, error: Exception) -> None:
        logging.error("Score entry modal failed", exc_info=(type(error), error, error.__traceback__))
        message = f"Score entry failed. Please contact <@{self.draft.service.maintainer_id}>."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)

    async def next_step(
        self, interaction: discord.Interaction, step: str, error: str | None = None, *,
        initial_seats: bool = False,
    ) -> None:
        text = f"{error} Use the button to retry." if error else "Players selected. Enter scores and game length."
        await interaction.response.send_message(
            text, view=ScoreStepView(self.draft, step, initial_seats=initial_seats), ephemeral=True,
        )

    async def can_update(self, interaction: discord.Interaction) -> bool:
        if not await check_access(interaction, self.draft.owner_id):
            return False
        if self.revision != self.draft.revision or self.draft.attempted:
            await interaction.response.send_message(
                "This form is outdated or the entry has already been submitted. Use the latest review.",
                ephemeral=True,
            )
            return False
        return True

    async def show_review(self, interaction: discord.Interaction, *, update_step: bool = False) -> None:
        summary, errors = review_draft(self.draft)
        view = ScoreConfirmationView(self.draft, errors, self.draft.service.authorized(interaction.user))
        if not self.draft.service.authorized(interaction.user):
            summary += "\nOnly officers or elders can submit to the Club Leaderboard."
        if update_step and interaction.message is not None:
            await interaction.response.edit_message(
                content=summary, view=view, allowed_mentions=discord.AllowedMentions.none(),
            )
        else:
            await interaction.response.send_message(
                summary, view=view, ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )


class SeatsModal(ScoreModal):
    def __init__(self, draft: ScoreDraft, *, initial: bool = False):
        super().__init__(draft, "Players and seats")
        self.initial = initial
        self.inputs: list[discord.ui.UserSelect] = []
        for seat, value in zip(SEATS, draft.seats):
            item = discord.ui.UserSelect(
                placeholder=f"Select {seat} player",
                required=seat != "North",
                min_values=0 if seat == "North" else 1,
                default_values=[discord.Object(id=int(value))] if value else [],
            )
            self.inputs.append(item)
            self.add_item(discord.ui.Label(text=seat, component=item))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.can_update(interaction):
            return
        if any(any(not isinstance(player, (discord.Member, discord.User)) for player in item.values)
               for item in self.inputs):
            await self.next_step(
                interaction, "seats", "Could not resolve a selected player. Please select them again.",
                initial_seats=self.initial,
            )
            return
        self.draft.seats = [str(item.values[0].id) if item.values else "" for item in self.inputs]
        for item in self.inputs:
            for player in item.values:
                self.draft.names[player.id] = player.display_name
        self.draft.revision += 1
        if self.initial:
            try:
                parse_seats(self.draft)
            except ValueError as error:
                await self.next_step(interaction, "seats", str(error), initial_seats=True)
                return
            await self.next_step(interaction, "scores")
        else:
            await self.show_review(interaction)


class ScoresModal(ScoreModal):
    def __init__(self, draft: ScoreDraft, *, update_step: bool = False):
        super().__init__(draft, "Scores and game length")
        self.update_step = update_step
        self.inputs = []
        seat_count = 4 if draft.seats[3].strip() or draft.scores[3].strip() else 3
        for index, (seat, value) in enumerate(zip(SEATS[:seat_count], draft.scores[:seat_count])):
            item = discord.ui.TextInput(default=value, required=seat != "North" or bool(draft.seats[3].strip()),
                                        max_length=20)
            self.inputs.append(item)
            self.add_item(discord.ui.Label(text=seat_label(draft, index, "score"), component=item))
        self.length_input = discord.ui.Select(
            placeholder="Select game length",
            options=[discord.SelectOption(label=length, value=length, default=length.casefold() == draft.length.casefold())
                     for length in ("Hanchan", "Tonpuu")],
            required=True,
        )
        self.add_item(discord.ui.Label(text="Game length", component=self.length_input))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.can_update(interaction):
            return
        self.draft.scores = [item.value for item in self.inputs] + [""] * (4 - len(self.inputs))
        self.draft.length = self.length_input.values[0]
        self.draft.revision += 1
        await self.show_review(interaction, update_step=self.update_step)


class AdjustmentsModal(ScoreModal):
    def __init__(self, draft: ScoreDraft):
        super().__init__(draft, "Leftover points and chombo")
        self.leftover_input = discord.ui.TextInput(default=draft.leftover, required=False, max_length=20)
        self.add_item(discord.ui.Label(text="Leftover points", component=self.leftover_input))
        self.inputs = []
        for index, value in enumerate(draft.chombo):
            item = discord.ui.TextInput(default=value, required=False, max_length=20)
            self.inputs.append(item)
            self.add_item(discord.ui.Label(text=seat_label(draft, index, "chombo"), component=item))

    async def on_submit(self, interaction: discord.Interaction) -> None:
        if not await self.can_update(interaction):
            return
        self.draft.leftover = self.leftover_input.value
        self.draft.chombo = [item.value for item in self.inputs]
        self.draft.revision += 1
        await self.show_review(interaction)


class ScoreView(discord.ui.View):
    def __init__(self, draft: ScoreDraft):
        super().__init__(timeout=900)
        self.draft = draft

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return await check_access(interaction, self.draft.owner_id)

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        logging.error("Score entry interaction failed", exc_info=(type(error), error, error.__traceback__))
        message = (
            f"Score entry failed and may have been partially saved. "
            f"Check the leaderboard before retrying and contact <@{self.draft.service.maintainer_id}>."
            if self.draft.attempted else
            f"Score entry failed. Please contact <@{self.draft.service.maintainer_id}>."
        )
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)


class ScoreStepView(ScoreView):
    def __init__(self, draft: ScoreDraft, step: str, *, initial_seats: bool = False):
        super().__init__(draft)
        self.step = step
        self.initial_seats = initial_seats
        self.continue_entry.label = {
            "seats": "Select players",
            "scores": "Enter scores",
            "adjustments": "Edit chombo / leftovers",
        }[step]

    @discord.ui.button(label="Continue", style=discord.ButtonStyle.primary)
    async def continue_entry(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        if self.step == "seats":
            modal = SeatsModal(self.draft, initial=self.initial_seats)
        elif self.step == "scores":
            modal = ScoresModal(self.draft, update_step=True)
        else:
            modal = AdjustmentsModal(self.draft)
        await interaction.response.send_modal(modal)


class ScoreConfirmationView(ScoreView):
    def __init__(self, draft: ScoreDraft, errors: list[str] | None = None, can_submit_club: bool = True):
        super().__init__(draft)
        self.revision = draft.revision
        if errors is None:
            _, errors = review_draft(draft)
        blocked = bool(errors) or draft.attempted
        self.club.disabled = blocked or not can_submit_club
        self.friendly.disabled = blocked

    async def submit_scores(self, interaction: discord.Interaction, leaderboard: Leaderboard) -> None:
        await interaction.response.defer(ephemeral=True, thinking=True)
        async with self.draft.lock:
            if self.revision != self.draft.revision:
                await interaction.followup.send(
                    "This review is outdated. Continue from the latest score-entry form.",
                    ephemeral=True,
                )
                return
            if self.draft.attempted:
                await interaction.followup.send(
                    "This entry has already been submitted or may have partially failed. Check the leaderboard before retrying.",
                    ephemeral=True,
                )
                return
            if leaderboard == "Club Leaderboard" and not self.draft.service.authorized(interaction.user):
                await interaction.followup.send(
                    "Only officers or elders can submit to the Club Leaderboard.", ephemeral=True,
                )
                return
            _, errors = review_draft(self.draft)
            if errors:
                await interaction.followup.send(
                    "Fix the issues shown in the review before submitting.", ephemeral=True,
                )
                return
            if interaction.guild is None:
                await interaction.followup.send("Score entry requires a server.", ephemeral=True)
                return
            if interaction.channel is None:
                await interaction.followup.send("Cannot find the channel for the score announcement.", ephemeral=True)
                return
            ids = parse_seats(self.draft)
            length, scores = parse_scores(self.draft)
            leftover, chombo = parse_adjustments(self.draft)
            players = []
            for player_id in ids:
                try:
                    players.append(await interaction.guild.fetch_member(player_id))
                except discord.NotFound:
                    await interaction.followup.send(
                        f"Player <@{player_id}> is not a server member. Edit the seats and try again.",
                        ephemeral=True, allowed_mentions=discord.AllowedMentions.none(),
                    )
                    return
            if self.revision != self.draft.revision:
                await interaction.followup.send(
                    "This review is outdated. Continue from the latest score-entry form.",
                    ephemeral=True,
                )
                return
            table_view, table_number = self.draft.table_view, self.draft.table_number
            if table_view is not None and table_number is not None:
                rejection = await table_view.reserve(table_number)
                if rejection:
                    await interaction.followup.send(rejection, ephemeral=True)
                    return
            submission = ScoreSubmission(leaderboard, length, tuple(players), scores, leftover, chombo)
            self.draft.attempted = True
            try:
                response = await self.draft.service.submit(submission)
            except Exception:
                if table_view is not None and table_number is not None:
                    await table_view.finish(table_number, "check")
                raise
            if response.startswith("Error:"):
                self.draft.attempted = False
                if table_view is not None and table_number is not None:
                    await table_view.release(table_number)
                await interaction.followup.send(response, ephemeral=True)
                return
            try:
                report = entry_report(interaction.user.id, table_number, response)
                # Ping the players, but not the user who entered the scores unless they played.
                allowed_mentions = discord.AllowedMentions(everyone=False, roles=False, users=players)
                if table_view is not None and table_view.message is not None:
                    report_message = await table_view.message.reply(
                        report, suppress_embeds=True, allowed_mentions=allowed_mentions, mention_author=False,
                    )
                else:
                    report_message = await interaction.channel.send(
                        report, suppress_embeds=True, allowed_mentions=allowed_mentions,
                    )
            except Exception:
                logging.exception("Could not post score report")
                if table_view is not None and table_number is not None:
                    await table_view.finish(table_number, "recorded")
                await interaction.followup.send(
                    "Scores were saved, but the report could not be posted. "
                    "Do not submit them again; please contact the bot maintainer.",
                    ephemeral=True,
                )
                return
            if table_view is not None and table_number is not None:
                if not await table_view.finish(table_number, "recorded", report_message.jump_url):
                    await interaction.followup.send(
                        "Scores were saved and the report was posted, but the assignment message could not "
                        "be updated. Please contact the bot maintainer.",
                        ephemeral=True,
                    )
                    return
            await interaction.followup.send("Scores submitted.", ephemeral=True)

    @discord.ui.button(label="Submit to Club", style=discord.ButtonStyle.primary)
    async def club(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.submit_scores(interaction, "Club Leaderboard")

    @discord.ui.button(label="Submit to Friendly", style=discord.ButtonStyle.primary)
    async def friendly(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.submit_scores(interaction, "Friendly Leaderboard")

    @discord.ui.button(label="Edit players", style=discord.ButtonStyle.secondary)
    async def edit_seats(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.open_edit(interaction, SeatsModal)

    @discord.ui.button(label="Edit scores", style=discord.ButtonStyle.secondary)
    async def edit_scores(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.open_edit(interaction, ScoresModal)

    @discord.ui.button(label="Edit chombo / leftovers", style=discord.ButtonStyle.secondary)
    async def edit_adjustments(self, interaction: discord.Interaction, button: discord.ui.Button) -> None:
        await self.open_edit(interaction, AdjustmentsModal)

    async def open_edit(self, interaction: discord.Interaction, modal: type[ScoreModal]) -> None:
        if self.revision != self.draft.revision or self.draft.attempted:
            await interaction.response.send_message(
                "This review is outdated or the entry has already been submitted. Use the latest review.",
                ephemeral=True,
            )
            return
        await interaction.response.send_modal(modal(self.draft))


def entry_report(user_id: int, table_number: int | None, response: str) -> str:
    prefix = f"**Table {table_number}** · " if table_number is not None else ""
    return f"{prefix}Entered by <@{user_id}>\n{response}"


@dataclass
class TableState:
    players: list[int]
    status: TableStatus = "open"
    report_url: str | None = None


def table_section(number: int, state: TableState) -> str:
    heading = f"**Table {number}**"
    if state.status == "recorded":
        heading += f" · [Recorded](<{state.report_url}>)" if state.report_url else " · Recorded (report unavailable)"
    elif state.status == "check":
        heading += " · Check required"
    return heading + "\n" + "\n".join(f"{seat}: <@{player_id}>" for seat, player_id in zip(SEATS, state.players))


def table_message(intro: str, tables: dict[int, TableState], outro: str = "") -> str:
    parts = [intro, *(table_section(number, state) for number, state in tables.items()), outro]
    return "\n\n".join(part for part in parts if part)


def table_message_length(intro: str, tables: dict[int, list[int]], outro: str = "") -> int:
    """Reserve space for table statuses and report links added after submission."""
    states = {number: TableState(players) for number, players in tables.items()}
    return len(table_message(intro, states, outro)) + TABLE_STATUS_RESERVE * len(tables)


class TableScoreSelect(discord.ui.Select):
    def __init__(self, table_view: "TableScoreView"):
        super().__init__(placeholder="Select a table to enter scores", options=table_view.options())
        self.table_view = table_view

    async def callback(self, interaction: discord.Interaction) -> None:
        await self.table_view.start_entry(interaction, int(self.values[0]))


class TableScoreView(discord.ui.View):
    """Track score entry for the tables in one assignment message."""

    def __init__(self, tables: dict[int, list[int]], service: ScoreEntryService, intro: str = "", outro: str = ""):
        super().__init__(timeout=24 * 60 * 60)
        self.tables = {number: TableState(list(players)) for number, players in tables.items()}
        self.service = service
        self.intro = intro
        self.outro = outro
        self.message: discord.Message | None = None
        self.lock = asyncio.Lock()
        self.select = TableScoreSelect(self)
        self.add_item(self.select)

    def content(self) -> str:
        return table_message(self.intro, self.tables, self.outro)

    def options(self) -> list[discord.SelectOption]:
        suffixes = {"recorded": " — Recorded", "check": " — Check required"}
        return [discord.SelectOption(label=f"Table {number}{suffixes.get(state.status, '')}", value=str(number))
                for number, state in self.tables.items()]

    def unavailable_message(self, number: int) -> str | None:
        status = self.tables[number].status
        if status == "recorded":
            return f"Scores for Table {number} have already been recorded."
        if status == "check":
            return (f"A previous submission for Table {number} may have partially failed. "
                    "Check the leaderboard and use the score-entry commands if needed.")
        if status == "submitting":
            return f"Scores for Table {number} are being submitted. Check the channel shortly."
        return None

    async def start_entry(self, interaction: discord.Interaction, number: int) -> None:
        state = self.tables[number]
        if state.status in ("recorded", "check"):
            await interaction.response.send_message(self.unavailable_message(number), ephemeral=True)
            return
        seats = [str(player_id) for player_id in state.players]
        seats.extend([""] * (4 - len(seats)))
        names = {}
        if interaction.guild is not None:
            for player_id in state.players:
                member = interaction.guild.get_member(player_id)
                if member is not None:
                    names[player_id] = member.display_name
        draft = ScoreDraft(
            self.service, interaction.user.id, seats, names=names, table_view=self, table_number=number,
        )
        await interaction.response.send_modal(ScoresModal(draft))

    async def reserve(self, number: int) -> str | None:
        async with self.lock:
            rejection = self.unavailable_message(number)
            if rejection is None:
                self.tables[number].status = "submitting"
            return rejection

    async def release(self, number: int) -> None:
        async with self.lock:
            if self.tables[number].status == "submitting":
                self.tables[number].status = "open"

    async def finish(self, number: int, status: TableStatus, report_url: str | None = None) -> bool:
        async with self.lock:
            self.tables[number].status = status
            self.tables[number].report_url = report_url
            self.select.options = self.options()
            if self.message is None:
                return False
            try:
                await self.message.edit(
                    content=self.content(), view=self, allowed_mentions=discord.AllowedMentions.none(),
                )
            except discord.HTTPException:
                logging.exception("Could not update table assignment message")
                return False
            return True

    async def on_error(self, interaction: discord.Interaction, error: Exception, item: discord.ui.Item) -> None:
        logging.error("Table selector failed", exc_info=(type(error), error, error.__traceback__))
        message = "Could not start score entry. Please contact the bot maintainer."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
