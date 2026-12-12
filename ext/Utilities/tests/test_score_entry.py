import asyncio
import importlib.util
import sys
import unittest
from collections import namedtuple
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import discord

from ext.Utilities.score_entry import (
    AdjustmentsModal,
    ScoreConfirmationView,
    ScoreDraft,
    ScoreEntryService,
    ScoresModal,
    SeatsModal,
    TableScoreView,
    parse_adjustments,
    parse_scores,
    parse_seats,
)


def interaction(user_id=1, role="Officer"):
    user = MagicMock(spec=discord.Member)
    user.id = user_id
    user.roles = [SimpleNamespace(name=role)] if role else []
    return SimpleNamespace(
        user=user,
        response=SimpleNamespace(
            send_message=AsyncMock(), edit_message=AsyncMock(), send_modal=AsyncMock(), defer=AsyncMock(),
            is_done=MagicMock(return_value=True),
        ),
        followup=SimpleNamespace(send=AsyncMock()),
        channel=SimpleNamespace(send=AsyncMock()),
        message=None,
        guild=SimpleNamespace(
            fetch_member=AsyncMock(side_effect=lambda player_id: SimpleNamespace(id=player_id)),
            get_member=lambda player_id: SimpleNamespace(display_name=NAMES[player_id]) if player_id in NAMES else None,
        ),
    )


NAMES = {10: "Alice", 11: "A very long display name here", 20: "Dora"}


def assignment_view(service, tables):
    view = TableScoreView(tables, service, "**Table assignments: Games**")
    view.message = MagicMock(spec=discord.Message)
    view.message.reply = AsyncMock(return_value=SimpleNamespace(jump_url="https://discord.com/channels/1/2/3"))
    return view


def table_draft(view, number, user_id=1):
    seats = [str(player_id) for player_id in view.tables[number].players]
    seats.extend([""] * (4 - len(seats)))
    draft = ScoreDraft(view.service, user_id, seats, table_view=view, table_number=number)
    draft.length = "Hanchan"
    count = len(view.tables[number].players)
    draft.scores = ["35000"] * 3 + [""] if count == 3 else ["25000"] * 4
    return draft


def enter(input_field, value):
    input_field._value = value


def select_players(modal, ids):
    for item, player_id in zip(modal.inputs, ids):
        member = MagicMock(spec=discord.Member)
        member.id = player_id
        member.display_name = f"Player {player_id}"
        item._values = [member] if player_id is not None else []


class ScoreEntryTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.submit = AsyncMock(return_value="Scores saved: <@10>")
        self.service = ScoreEntryService("Officer", "Elder", 123, self.submit, 35000, 25000)

    async def test_enter_game_result_command_opens_empty_seats_and_submits_manual_games(self):
        config = ModuleType("ext.Utilities.config")
        config.OFFICER_ROLE = "Officer"
        config.ELDER_ROLE = "Elder"
        config.BOT_MAINTAINER_ID = 123
        config.MAX_NAME_LEN = 30
        config.SANMA_STARTING_POINTS = 35000
        config.YONMA_STARTING_POINTS = 25000
        helpers = ModuleType("ext.Utilities.helpers")
        path = Path(__file__).resolve().parents[1] / "cog.py"
        spec = importlib.util.spec_from_file_location("ext.Utilities._test_cog", path)
        module = importlib.util.module_from_spec(spec)
        with patch.dict(sys.modules, {"ext.Utilities.config": config, "ext.Utilities.helpers": helpers}):
            spec.loader.exec_module(module)

        commands = {command.name: command for command in module.Utilities.__cog_app_commands__}
        self.assertIn("enter_game_result", commands)
        self.assertNotIn("enter_scores_club", commands)
        self.assertNotIn("enter_scores_friendly", commands)
        self.assertEqual(commands["enter_game_result"].parameters, [])

        for ids, role, leaderboard, score in (
            ([10, 11, 12, None], None, "Friendly Leaderboard", "35000"),
            ([10, 11, 12, 13], "Elder", "Club Leaderboard", "25000"),
        ):
            with self.subTest(leaderboard=leaderboard):
                cog = module.Utilities(MagicMock())
                cog._enter_scores = AsyncMock(return_value="Scores saved: <@10>")
                user = interaction(role=role)
                await commands["enter_game_result"].callback(cog, user)
                seats = user.response.send_modal.await_args.args[0]
                self.assertIsInstance(seats, SeatsModal)
                self.assertEqual(seats.draft.seats, ["", "", "", ""])
                self.assertIsNone(seats.draft.table_view)
                select_players(seats, ids)
                await seats.on_submit(user)
                step = user.response.send_message.await_args.kwargs["view"]
                self.assertTrue(user.response.send_message.await_args.kwargs["ephemeral"])
                self.assertEqual(user.response.send_message.await_args.args[0],
                                 "Players selected. Enter scores and game length.")
                self.assertEqual(step.continue_entry.label, "Enter scores")
                user.response.send_message.reset_mock()
                await step.continue_entry.callback(user)
                scores = user.response.send_modal.await_args.args[0]
                self.assertIsInstance(scores, ScoresModal)
                user.response.send_message.assert_not_awaited()
                self.assertEqual(len(scores.inputs), 3 if ids[3] is None else 4)
                for item in scores.inputs:
                    enter(item, score)
                if ids[3] is not None:
                    enter(scores.inputs[0], "24000")
                scores.length_input._values = ["Hanchan"]
                user.message = SimpleNamespace()
                await scores.on_submit(user)
                review = user.response.edit_message.await_args.kwargs["view"]
                self.assertFalse(user.response.edit_message.await_args.kwargs["allowed_mentions"].users)
                user.response.send_message.assert_not_awaited()
                if ids[3] is not None:
                    self.assertTrue(review.club.disabled)
                    await review.edit_adjustments.callback(user)
                    adjustments = user.response.send_modal.await_args.args[0]
                    enter(adjustments.leftover_input, "1000")
                    enter(adjustments.inputs[0], "1")
                    await adjustments.on_submit(user)
                    review = user.response.send_message.await_args.kwargs["view"]
                self.assertEqual(review.club.disabled, role is None)
                self.assertFalse(review.friendly.disabled)
                await review.submit_scores(user, leaderboard)
                result = cog._enter_scores.await_args.kwargs
                self.assertEqual(result["leaderboard_type"], leaderboard)
                self.assertEqual(result["player_east"].id, 10)
                self.assertEqual(result["player_south"].id, 11)
                self.assertEqual(result["player_west"].id, 12)
                self.assertEqual(result["player_north"].id if result["player_north"] else None, ids[3])
                self.assertEqual(result["score_north"], 25000 if ids[3] is not None else None)
                self.assertEqual(result["leftover_points"], 1000 if ids[3] is not None else 0)
                self.assertEqual(result["chombo_east"], 1 if ids[3] is not None else 0)
                self.assertEqual(user.channel.send.await_args.args[0], "Entered by <@1>\nScores saved: <@10>")

    async def test_initial_seat_retry_still_continues_to_scores(self):
        for ids, error in (([10, 10, 12, None], "different player"), ([None, 11, 12, None], "East must be")):
            with self.subTest(ids=ids):
                draft = ScoreDraft(self.service, 1, ["", "", "", ""])
                modal = SeatsModal(draft, initial=True)
                user = interaction()
                select_players(modal, ids)
                await modal.on_submit(user)
                self.assertIn(error, user.response.send_message.await_args.args[0])
                step = user.response.send_message.await_args.kwargs["view"]
                self.assertEqual(step.continue_entry.label, "Select players")
                await step.continue_entry.callback(user)
                retry = user.response.send_modal.await_args.args[0]
                self.assertTrue(retry.initial)
                select_players(retry, [10, 11, 12, None])
                await retry.on_submit(user)
                step = user.response.send_message.await_args.kwargs["view"]
                await step.continue_entry.callback(user)
                self.assertIsInstance(user.response.send_modal.await_args.args[0], ScoresModal)

    async def test_table_score_modal_does_not_replace_assignment_message(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        modal = ScoresModal(draft)
        user = interaction()
        user.message = SimpleNamespace()
        for item in modal.inputs:
            enter(item, "35000")
        modal.length_input._values = ["Hanchan"]
        await modal.on_submit(user)
        user.response.edit_message.assert_not_awaited()
        self.assertTrue(user.response.send_message.await_args.kwargs["ephemeral"])

    async def test_score_step_without_source_message_sends_private_review(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        modal = ScoresModal(draft, update_step=True)
        user = interaction()
        for item in modal.inputs:
            enter(item, "35000")
        modal.length_input._values = ["Hanchan"]
        await modal.on_submit(user)
        user.response.edit_message.assert_not_awaited()
        self.assertTrue(user.response.send_message.await_args.kwargs["ephemeral"])

    async def test_table_selector_opens_scores_with_assigned_seats_and_player_names(self):
        view = TableScoreView({3: [10, 11, 12], 4: [20, 21, 22, 23]}, self.service)
        self.assertEqual(view.timeout, 86400)
        select = view.children[0]
        with patch.object(discord.ui.Select, "values", new_callable=PropertyMock) as values:
            values.return_value = ["3"]
            elder = interaction(role=None)
            await select.callback(elder)
            modal = elder.response.send_modal.await_args.args[0]
            self.assertIsInstance(modal, ScoresModal)
            self.assertEqual(modal.draft.seats, ["10", "11", "12", ""])
            self.assertIs(modal.draft.table_view, view)
            self.assertEqual(modal.draft.table_number, 3)
            components = modal.to_dict()["components"]
            self.assertEqual([component["label"] for component in components],
                             ["East score — Alice", "South score — A very long display…", "West score", "Game length"])
            self.assertTrue(all(len(component["label"]) <= 45 for component in components))
            seats = SeatsModal(modal.draft)
            components = seats.to_dict()["components"]
            self.assertEqual([component["label"] for component in components], ["East", "South", "West", "North"])
            self.assertEqual([component["component"].get("default_values", []) for component in components],
                             [[{"id": 10, "type": "user"}], [{"id": 11, "type": "user"}],
                              [{"id": 12, "type": "user"}], []])
            self.assertTrue(all(component["component"]["required"] for component in components[:3]))
            self.assertFalse(components[3]["component"]["required"])

            values.return_value = ["4"]
            await select.callback(elder)
            modal = elder.response.send_modal.await_args.args[0]
            self.assertEqual(modal.draft.seats, ["20", "21", "22", "23"])
            self.assertEqual(len(modal.inputs), 4)
            self.assertTrue(modal.to_dict()["components"][3]["component"]["required"])

    async def test_review_edits_preserve_values_and_submit_combined_entry(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        user = interaction()
        scores = ScoresModal(draft)
        for item, value in zip(scores.inputs, ["34000", "35000", "35000"]):
            enter(item, value)
        scores.length_input._values = ["Tonpuu"]
        await scores.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertIsInstance(review, ScoreConfirmationView)
        self.assertTrue(review.club.disabled)
        self.assertIn("1,000 points short", user.response.send_message.await_args.args[0])

        await review.edit_seats.callback(user)
        seats = user.response.send_modal.await_args.args[0]
        select_players(seats, [13, 10, 11, None])
        await seats.on_submit(user)
        self.assertEqual(parse_seats(draft), (13, 10, 11))
        review = user.response.send_message.await_args.kwargs["view"]
        await review.edit_adjustments.callback(user)
        adjustments = user.response.send_modal.await_args.args[0]
        enter(adjustments.leftover_input, "1000")
        for item, value in zip(adjustments.inputs, ["1", "0", "2", "0"]):
            enter(item, value)
        await adjustments.on_submit(user)
        self.assertEqual(parse_adjustments(draft), (1000, (1, 0, 2, 0)))
        confirmation = user.response.send_message.await_args.kwargs["view"]
        self.assertFalse(confirmation.club.disabled)
        self.assertFalse(confirmation.friendly.disabled)
        self.assertIn("Tonpuu", user.response.send_message.await_args.args[0])
        self.assertTrue(user.response.send_message.await_args.kwargs["ephemeral"])

        await confirmation.submit_scores(user, "Club Leaderboard")
        result = self.submit.await_args.args[0]
        self.assertEqual(result.leaderboard, "Club Leaderboard")
        self.assertEqual([player.id for player in result.players], [13, 10, 11])
        self.assertEqual(result.scores, (34000, 35000, 35000))
        self.assertEqual(result.leftover, 1000)
        self.assertEqual(result.chombo, (1, 0, 2, 0))
        user.channel.send.assert_awaited_once()
        await confirmation.submit_scores(user, "Friendly Leaderboard")
        self.submit.assert_awaited_once()
        self.assertIn("already been submitted", user.followup.send.await_args.args[0])

    async def test_modal_resolves_submitted_user_selects(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        modal = SeatsModal(draft)
        user = interaction()
        key = namedtuple("ResolveKey", "id")
        members = {}
        components = []
        for item, player_id in zip(modal.inputs, ["13", "11", "12", ""]):
            if player_id:
                member = MagicMock(spec=discord.Member)
                member.id = int(player_id)
                members[key(player_id)] = member
            components.append({"type": 18, "component": {
                "type": 5, "custom_id": item.custom_id, "values": [player_id] if player_id else [],
            }})
        modal._refresh(user, components, members)
        await modal.on_submit(user)
        self.assertEqual(parse_seats(draft), (13, 11, 12))

    async def test_invalid_inputs_are_shown_in_review_and_disable_submission(self):
        draft = ScoreDraft(self.service, 1, ["10", "10", "12", ""])
        user = interaction()
        modal = SeatsModal(draft)
        select_players(modal, [10, 10, 12, None])
        await modal.on_submit(user)
        self.assertIn("different player", user.response.send_message.await_args.args[0])
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertTrue(review.club.disabled)
        self.assertTrue(review.friendly.disabled)
        await review.submit_scores(user, "Club Leaderboard")
        self.submit.assert_not_awaited()

        draft.seats = ["10", "11", "12", ""]
        draft.length = "Hanchan"
        draft.scores = ["25100", "24900", "123", ""]
        with self.assertRaisesRegex(ValueError, "multiple of 100"):
            parse_scores(draft)
        draft.chombo = ["-1", "0", "0", "0"]
        with self.assertRaisesRegex(ValueError, "cannot be negative"):
            parse_adjustments(draft)

    async def test_total_review_uses_configured_starting_points_and_rejects_submission(self):
        service = ScoreEntryService("Officer", "Elder", 123, self.submit, 40000, 30000)
        draft = ScoreDraft(service, 1, ["10", "11", "12", "13"])
        draft.length = "Hanchan"
        draft.scores = ["30000", "30000", "30000", "31000"]
        user = interaction()
        modal = ScoresModal(draft)
        for item, value in zip(modal.inputs, draft.scores):
            enter(item, value)
        modal.length_input._values = ["Hanchan"]
        await modal.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertIn("1,000 points over", user.response.send_message.await_args.args[0])
        self.assertIn("expected: 120,000", user.response.send_message.await_args.args[0])
        self.assertTrue(review.to_components()[0]["components"][0]["disabled"])
        self.assertTrue(review.to_components()[0]["components"][1]["disabled"])
        await review.submit_scores(user, "Club Leaderboard")
        self.assertIn("Fix the issues", user.followup.send.await_args.args[0])
        self.submit.assert_not_awaited()

    async def test_review_reports_total_even_with_other_validation_errors(self):
        draft = ScoreDraft(self.service, 1, ["10", "10", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "34000", ""]
        draft.chombo[0] = "-1"
        user = interaction()
        modal = ScoresModal(draft)
        for item, value in zip(modal.inputs, draft.scores):
            enter(item, value)
        modal.length_input._values = ["Hanchan"]
        await modal.on_submit(user)
        summary = user.response.send_message.await_args.args[0]
        self.assertIn("different player", summary)
        self.assertIn("cannot be negative", summary)
        self.assertIn("1,000 points short", summary)
        self.assertTrue(user.response.send_message.await_args.kwargs["view"].club.disabled)

    async def test_switching_player_count_preserves_north_values_until_corrected(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", "13"])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", "25000"]
        draft.chombo[3] = "1"
        user = interaction()
        seats = SeatsModal(draft)
        select_players(seats, [10, 11, 12, None])
        await seats.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertIn("North score", user.response.send_message.await_args.args[0])
        self.assertIn("North chombo", user.response.send_message.await_args.args[0])
        self.assertTrue(review.club.disabled)

        await review.edit_scores.callback(user)
        scores = user.response.send_modal.await_args.args[0]
        self.assertEqual(len(scores.inputs), 4)
        self.assertEqual(scores.inputs[3].default, "25000")
        for item, value in zip(scores.inputs, ["35000", "35000", "35000", ""]):
            enter(item, value)
        scores.length_input._values = ["Hanchan"]
        await scores.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertTrue(review.club.disabled)
        await review.edit_adjustments.callback(user)
        adjustments = user.response.send_modal.await_args.args[0]
        self.assertEqual(adjustments.inputs[3].default, "1")
        for item in adjustments.inputs:
            enter(item, "0")
        enter(adjustments.leftover_input, "0")
        await adjustments.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertFalse(review.club.disabled)
        self.assertIn("Sanma", user.response.send_message.await_args.args[0])

        await review.edit_seats.callback(user)
        seats = user.response.send_modal.await_args.args[0]
        select_players(seats, [10, 11, 12, 14])
        await seats.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertTrue(review.club.disabled)
        self.assertIn("North's score", user.response.send_message.await_args.args[0])
        await review.edit_scores.callback(user)
        scores = user.response.send_modal.await_args.args[0]
        self.assertTrue(scores.to_dict()["components"][3]["component"]["required"])
        for item in scores.inputs:
            enter(item, "25000")
        scores.length_input._values = ["Tonpuu"]
        await scores.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertFalse(review.club.disabled)
        self.assertIn("Yonma", user.response.send_message.await_args.args[0])
        await review.submit_scores(user, "Friendly Leaderboard")
        self.assertEqual([p.id for p in self.submit.await_args.args[0].players], [10, 11, 12, 14])

    async def test_old_review_and_old_modal_cannot_overwrite_newer_edits(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        review = ScoreConfirmationView(draft)
        old_modal = ScoresModal(draft)
        user = interaction()
        seats = SeatsModal(draft)
        select_players(seats, [13, 11, 12, None])
        await seats.on_submit(user)
        await review.edit_scores.callback(user)
        self.assertIn("outdated", user.response.send_message.await_args.args[0])
        await old_modal.on_submit(user)
        self.assertIn("outdated", user.response.send_message.await_args.args[0])
        self.assertEqual(draft.seats[0], "13")
        self.assertEqual(draft.scores[0], "35000")

    async def test_sanma_rejects_north_chombo_instead_of_silently_discarding_it(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        modal = AdjustmentsModal(draft)
        enter(modal.leftover_input, "0")
        for item, value in zip(modal.inputs, ["0", "0", "0", "1"]):
            enter(item, value)
        user = interaction()
        await modal.on_submit(user)
        self.assertIn("North", user.response.send_message.await_args.args[0])
        self.assertTrue(user.response.send_message.await_args.kwargs["view"].club.disabled)

    async def test_review_keeps_invalid_values_editable(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["invalid", "35000", "35000", ""]
        user = interaction()
        await AdjustmentsModal(draft).on_submit(user)
        self.assertIn("integer", user.response.send_message.await_args.args[0])
        self.assertTrue(user.response.send_message.await_args.kwargs["view"].club.disabled)
        draft.seats[0] = ""
        await AdjustmentsModal(draft).on_submit(user)
        self.assertIn("East must be", user.response.send_message.await_args.args[0])
        scores = ScoresModal(draft)
        for item, value in zip(scores.inputs, ["35000", "35000", "35000", ""]):
            enter(item, value)
        scores.length_input._values = ["Hanchan"]
        await scores.on_submit(user)
        self.assertIn("East must be", user.response.send_message.await_args.args[0])

    async def test_numeric_fields_respect_discord_integer_limits(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = [str(2**53), "0", "0", ""]
        with self.assertRaisesRegex(ValueError, "range"):
            parse_scores(draft)
        draft.leftover = str(-(2**53))
        with self.assertRaisesRegex(ValueError, "range"):
            parse_adjustments(draft)
        draft.leftover = "0"
        draft.chombo[0] = str(2**53)
        with self.assertRaisesRegex(ValueError, "range"):
            parse_adjustments(draft)
        draft.scores[0] = str(2**53 - 92)
        self.assertEqual(parse_scores(draft)[1][0], 2**53 - 92)
        draft.chombo[0] = str(2**53 - 1)
        self.assertEqual(parse_adjustments(draft)[1][0], 2**53 - 1)

    async def test_owner_checked_and_only_officers_or_elders_submit_to_club(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        view = ScoreConfirmationView(draft)
        other = interaction(user_id=2)
        self.assertFalse(await view.interaction_check(other))
        self.assertTrue(other.response.send_message.await_args.kwargs["ephemeral"])

        member = interaction(role=None)
        self.assertTrue(await view.interaction_check(member))
        self.assertTrue(ScoreConfirmationView(draft, can_submit_club=False).club.disabled)
        self.assertFalse(ScoreConfirmationView(draft, can_submit_club=False).friendly.disabled)
        await view.submit_scores(member, "Club Leaderboard")
        self.assertIn("Only officers or elders", member.followup.send.await_args.args[0])
        self.submit.assert_not_awaited()
        await view.submit_scores(member, "Friendly Leaderboard")
        self.assertEqual(self.submit.await_args.args[0].leaderboard, "Friendly Leaderboard")

    async def test_review_for_member_disables_club_submission(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        user = interaction(role=None)
        scores = ScoresModal(draft)
        for item in scores.inputs:
            enter(item, "35000")
        scores.length_input._values = ["Hanchan"]
        await scores.on_submit(user)
        review = user.response.send_message.await_args.kwargs["view"]
        self.assertTrue(review.club.disabled)
        self.assertFalse(review.friendly.disabled)
        self.assertIn("Only officers or elders", user.response.send_message.await_args.args[0])

    async def test_table_report_replies_to_assignment_and_marks_table_recorded(self):
        view = assignment_view(self.service, {1: [10, 11, 12], 2: [20, 21, 22, 23]})
        user = interaction(user_id=5, role=None)
        await ScoreConfirmationView(table_draft(view, 2, 5)).submit_scores(user, "Friendly Leaderboard")
        report = view.message.reply.await_args
        self.assertEqual(report.args[0], "**Table 2** · Entered by <@5>\nScores saved: <@10>")
        self.assertEqual([player.id for player in report.kwargs["allowed_mentions"].users], [20, 21, 22, 23])
        self.assertFalse(report.kwargs["mention_author"])
        user.channel.send.assert_not_awaited()
        self.assertEqual(view.tables[2].status, "recorded")
        edit = view.message.edit.await_args.kwargs
        self.assertIn("**Table 2** · [Recorded](<https://discord.com/channels/1/2/3>)", edit["content"])
        self.assertIs(edit["view"], view)
        self.assertFalse(edit["allowed_mentions"].users)
        self.assertEqual([option.label for option in view.select.options], ["Table 1", "Table 2 — Recorded"])

        with patch.object(discord.ui.Select, "values", new_callable=PropertyMock) as values:
            values.return_value = ["2"]
            late = interaction(user_id=6)
            await view.select.callback(late)
            self.assertIn("already been recorded", late.response.send_message.await_args.args[0])
            late.response.send_modal.assert_not_awaited()

    async def test_only_one_draft_can_record_a_table(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        started, resume = asyncio.Event(), asyncio.Event()

        async def submit(submission):
            started.set()
            await resume.wait()
            return "Scores saved"

        self.submit.side_effect = submit
        first, second = interaction(user_id=1), interaction(user_id=2)
        first_view = ScoreConfirmationView(table_draft(view, 1, 1))
        second_view = ScoreConfirmationView(table_draft(view, 1, 2))
        task = asyncio.create_task(first_view.submit_scores(first, "Club Leaderboard"))
        await started.wait()
        await second_view.submit_scores(second, "Club Leaderboard")
        self.assertIn("being submitted", second.followup.send.await_args.args[0])
        resume.set()
        await task
        await second_view.submit_scores(second, "Club Leaderboard")
        self.assertIn("already been recorded", second.followup.send.await_args.args[0])
        self.submit.assert_awaited_once()

    async def test_table_returns_to_open_after_validation_error_and_needs_check_after_failure(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        user = interaction()
        self.submit.return_value = "Error: invalid"
        await ScoreConfirmationView(table_draft(view, 1)).submit_scores(user, "Club Leaderboard")
        self.assertEqual(view.tables[1].status, "open")
        view.message.edit.assert_not_awaited()

        self.submit.side_effect = RuntimeError("sheet failed")
        with self.assertRaises(RuntimeError):
            await ScoreConfirmationView(table_draft(view, 1)).submit_scores(user, "Club Leaderboard")
        self.assertEqual(view.tables[1].status, "check")
        self.assertIn("**Table 1** · Check required", view.message.edit.await_args.kwargs["content"])
        self.assertEqual(view.select.options[0].label, "Table 1 — Check required")

    async def test_cancelled_submission_does_not_allow_duplicate_submission(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        started = asyncio.Event()

        async def submit(submission):
            started.set()
            await asyncio.Event().wait()

        self.submit.side_effect = submit
        task = asyncio.create_task(
            ScoreConfirmationView(table_draft(view, 1)).submit_scores(interaction(), "Club Leaderboard")
        )
        await started.wait()
        task.cancel()
        with self.assertRaises(asyncio.CancelledError):
            await task
        self.assertEqual(view.tables[1].status, "submitting")
        self.assertIn("being submitted", await view.reserve(1))
        view.message.edit.assert_not_awaited()

    async def test_failed_report_still_marks_table_recorded(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        view.message.reply.side_effect = RuntimeError("reply failed")
        user = interaction()
        with self.assertLogs(level="ERROR"):
            await ScoreConfirmationView(table_draft(view, 1)).submit_scores(user, "Club Leaderboard")
        self.assertEqual(view.tables[1].status, "recorded")
        self.assertIn("**Table 1** · Recorded (report unavailable)", view.message.edit.await_args.kwargs["content"])
        self.assertIn("Scores were saved, but the report could not be posted", user.followup.send.await_args.args[0])

    async def test_assignment_edit_failure_warns_submitter_without_reopening_table(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        response = SimpleNamespace(status=403, reason="Forbidden")
        view.message.edit.side_effect = discord.HTTPException(response, "edit failed")
        user = interaction()
        with self.assertLogs(level="ERROR"):
            await ScoreConfirmationView(table_draft(view, 1)).submit_scores(user, "Club Leaderboard")
        self.assertEqual(view.tables[1].status, "recorded")
        self.assertIn("Scores were saved and the report was posted", user.followup.send.await_args.args[0])

    async def test_validation_response_delivery_failure_does_not_lock_table(self):
        view = assignment_view(self.service, {1: [10, 11, 12]})
        self.submit.return_value = "Error: invalid"
        user = interaction()
        user.followup.send.side_effect = RuntimeError("delivery failed")
        with self.assertRaisesRegex(RuntimeError, "delivery failed"):
            await ScoreConfirmationView(table_draft(view, 1)).submit_scores(user, "Club Leaderboard")
        self.assertEqual(view.tables[1].status, "open")

    async def test_validation_errors_can_be_corrected_without_duplicate_writes(self):
        self.submit.return_value = "Error: scores do not add up."
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        view = ScoreConfirmationView(draft)
        user = interaction()
        await view.submit_scores(user, "Friendly Leaderboard")
        self.assertFalse(draft.attempted)
        self.assertIn("Error:", user.followup.send.await_args.args[0])
        user.channel.send.assert_not_awaited()

    async def test_yonma_submission_keeps_north_and_all_adjustments(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", "13"])
        draft.length = "Hanchan"
        draft.scores = ["25000", "26000", "24000", "24000"]
        draft.leftover = "1000"
        draft.chombo = ["1", "2", "3", "4"]
        user = interaction(role="Elder")
        await ScoreConfirmationView(draft).submit_scores(user, "Friendly Leaderboard")
        result = self.submit.await_args.args[0]
        self.assertEqual(result.leaderboard, "Friendly Leaderboard")
        self.assertEqual([player.id for player in result.players], [10, 11, 12, 13])
        self.assertEqual(result.scores, (25000, 26000, 24000, 24000))
        self.assertEqual(result.leftover, 1000)
        self.assertEqual(result.chombo, (1, 2, 3, 4))

    async def test_outdated_confirmation_cannot_submit_changed_values(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        view = ScoreConfirmationView(draft)
        modal = SeatsModal(draft)
        select_players(modal, [13, 11, 12, None])
        user = interaction()
        await modal.on_submit(user)
        await view.submit_scores(user, "Club Leaderboard")
        self.assertIn("outdated", user.followup.send.await_args.args[0])
        self.submit.assert_not_awaited()

    async def test_confirmation_does_not_submit_if_edited_during_member_lookup(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        user = interaction()
        started, resume = asyncio.Event(), asyncio.Event()

        async def fetch(player_id):
            started.set()
            await resume.wait()
            return SimpleNamespace(id=player_id)

        user.guild.fetch_member.side_effect = fetch
        submission = asyncio.create_task(ScoreConfirmationView(draft).submit_scores(user, "Club Leaderboard"))
        await started.wait()
        modal = SeatsModal(draft)
        select_players(modal, [13, 11, 12, None])
        await modal.on_submit(interaction())
        resume.set()
        await submission
        self.assertIn("outdated", user.followup.send.await_args.args[0])
        self.submit.assert_not_awaited()

    async def test_missing_member_can_be_corrected_without_writing(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        user = interaction()
        user.guild.fetch_member.side_effect = discord.NotFound(
            SimpleNamespace(status=404, reason="Not Found"), "Unknown member"
        )
        await ScoreConfirmationView(draft).submit_scores(user, "Club Leaderboard")
        self.assertIn("not a server member", user.followup.send.await_args.args[0])
        self.assertFalse(draft.attempted)
        self.submit.assert_not_awaited()

    async def test_failed_public_announcement_does_not_repeat_saved_scores(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        view = ScoreConfirmationView(draft)
        user = interaction()
        user.channel.send.side_effect = RuntimeError("announcement failed")
        with self.assertLogs(level="ERROR"):
            await view.submit_scores(user, "Club Leaderboard")
        self.assertIn("Scores were saved, but the report could not be posted", user.followup.send.await_args.args[0])
        await view.submit_scores(user, "Club Leaderboard")
        self.submit.assert_awaited_once()
        self.assertIn("already been submitted", user.followup.send.await_args.args[0])

    async def test_concurrent_submission_and_uncertain_failure_are_not_retried(self):
        draft = ScoreDraft(self.service, 1, ["10", "11", "12", ""])
        draft.length = "Hanchan"
        draft.scores = ["35000", "35000", "35000", ""]
        view = ScoreConfirmationView(draft)
        first, second = interaction(), interaction()
        await asyncio.gather(view.submit_scores(first, "Club Leaderboard"), view.submit_scores(second, "Club Leaderboard"))
        self.submit.assert_awaited_once()

        draft.attempted = False
        self.submit.side_effect = RuntimeError("sheet failed")
        with self.assertRaises(RuntimeError):
            await view.submit_scores(first, "Club Leaderboard")
        await view.submit_scores(second, "Club Leaderboard")
        self.assertEqual(self.submit.await_count, 2)


if __name__ == "__main__":
    unittest.main()
