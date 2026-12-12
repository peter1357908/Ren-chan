import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, PropertyMock, patch

import discord

from ext.Utilities.lobby import LobbyView, MESSAGE_LIMIT
from ext.Utilities.lobby_assignments import LobbyPlayer
from ext.Utilities.score_entry import ScoreEntryService


def set_players(view, player_ids):
    view.players = {player_id: LobbyPlayer(player_id) for player_id in player_ids}


def controls(view):
    return [child for child in view.walk_children() if isinstance(child, (discord.ui.Button, discord.ui.UserSelect))]


def interaction(user_id: int, officer: bool = False):
    user = MagicMock(spec=discord.Member)
    user.id = user_id
    user.roles = [SimpleNamespace(name="Officer")] if officer else []
    channel = MagicMock(spec=discord.TextChannel)
    channel.send = AsyncMock(side_effect=lambda *args, **kwargs: MagicMock(spec=discord.Message))
    return SimpleNamespace(
        user=user,
        channel=channel,
        response=SimpleNamespace(defer=AsyncMock()),
        followup=SimpleNamespace(send=AsyncMock()),
        message=SimpleNamespace(edit=AsyncMock(), jump_url="https://discord.com/channels/1/2/3"),
    )


class LobbyViewTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.score_service = ScoreEntryService("Officer", "Elder", 123, AsyncMock(), 35000, 25000)
        self.view = LobbyView("Mahjong Lobby", "Officer", 123, creator_id=42, score_service=self.score_service)

    async def test_join_leave_and_duplicate_actions(self):
        self.assertIn("**Players: 0**", self.view.roster())
        first = interaction(1)
        await self.view.join.callback(first)
        self.assertEqual(list(self.view.players), [1])
        self.assertIn("**Players: 1**", first.message.edit.await_args.kwargs["view"].roster_display.content)
        self.assertIn("<@1>", first.message.edit.await_args.kwargs["view"].roster_display.content)
        self.assertFalse(first.message.edit.await_args.kwargs["allowed_mentions"].users)

        duplicate = interaction(1)
        await self.view.join.callback(duplicate)
        duplicate.followup.send.assert_awaited_once_with("You are already in this lobby.", ephemeral=True)

        missing = interaction(2)
        await self.view.leave.callback(missing)
        missing.followup.send.assert_awaited_once_with("You are not in this lobby.", ephemeral=True)

        await self.view.leave.callback(first)
        self.assertEqual(list(self.view.players), [])
        self.assertIn("**Players: 0**", first.message.edit.await_args.kwargs["view"].roster_display.content)
        self.assertIn("No players yet.", first.message.edit.await_args.kwargs["view"].roster_display.content)

    async def test_join_with_preference_and_change_it(self):
        user = interaction(1)
        await self.view.join_sanma.callback(user)
        self.assertEqual(self.view.players[1], LobbyPlayer(1, "Sanma"))
        self.assertIn("<@1> - Sanma", user.message.edit.await_args.kwargs["view"].roster_display.content)
        await self.view.join_yonma.callback(user)
        self.assertEqual(self.view.players[1], LobbyPlayer(1, "Yonma"))
        await self.view.join_yonma.callback(user)
        self.assertIn("already Yonma", user.followup.send.await_args.args[0])

        user.message.edit.side_effect = RuntimeError("edit failed")
        with self.assertRaises(RuntimeError):
            await self.view.join_sanma.callback(user)
        self.assertEqual(self.view.players[1], LobbyPlayer(1, "Yonma"))

    async def test_manager_added_player_can_set_preference(self):
        with patch.object(discord.ui.UserSelect, "values", new_callable=PropertyMock) as values:
            values.return_value = [SimpleNamespace(id=5)]
            await self.view.add_others.callback(interaction(42))
        self.assertEqual(self.view.players[5], LobbyPlayer(5))
        await self.view.join_sanma.callback(interaction(5))
        self.assertEqual(self.view.players[5], LobbyPlayer(5, "Sanma"))

    async def test_preference_change_rejected_when_roster_would_be_too_long(self):
        self.view.name = "x"
        player_id = 10**18
        while True:
            self.view.players[player_id] = LobbyPlayer(player_id)
            if len(self.view.roster()) + len(" (closed)") > MESSAGE_LIMIT:
                self.view.players.pop(player_id)
                break
            player_id += 1
        self.view.name += "x" * (MESSAGE_LIMIT - len(self.view.roster()) - len(" (closed)"))
        user = interaction(10**18)
        await self.view.join_sanma.callback(user)
        self.assertEqual(self.view.players[10**18], LobbyPlayer(10**18))
        self.assertIn("roster is full", user.followup.send.await_args.args[0])
        user.message.edit.assert_not_awaited()

    async def test_add_others_permissions_and_duplicates(self):
        with patch.object(discord.ui.UserSelect, "values", new_callable=PropertyMock) as values:
            values.return_value = [SimpleNamespace(id=5)]
            unauthorized = interaction(1)
            await self.view.add_others.callback(unauthorized)
            self.assertEqual(list(self.view.players), [])
            self.assertTrue(unauthorized.followup.send.await_args.kwargs["ephemeral"])

            creator = interaction(42)
            await self.view.add_others.callback(creator)
            self.assertEqual(list(self.view.players), [5])
            self.assertIn("<@5>", creator.message.edit.await_args.kwargs["view"].roster_display.content)
            self.assertFalse(creator.message.edit.await_args.kwargs["allowed_mentions"].users)

            officer = interaction(10, officer=True)
            await self.view.add_others.callback(officer)
            self.assertEqual(list(self.view.players), [5])
            self.assertIn("already in this lobby", officer.followup.send.await_args.args[0])

            values.return_value = [SimpleNamespace(id=6)]
            await self.view.add_others.callback(officer)
            self.assertEqual(list(self.view.players), [5, 6])
            self.assertIn("**Players: 2**", officer.message.edit.await_args.kwargs["view"].roster_display.content)

            self.view.closed = True
            await self.view.add_others.callback(creator)
            self.assertEqual(list(self.view.players), [5, 6])
            self.assertIn("closed", creator.followup.send.await_args.args[0])

    async def test_add_others_rejects_full_lobby_and_restores_state_on_edit_failure(self):
        with patch.object(discord.ui.UserSelect, "values", new_callable=PropertyMock) as values:
            values.return_value = [SimpleNamespace(id=5)]
            set_players(self.view, range(10**18, 10**18 + 100))
            creator = interaction(42)
            await self.view.add_others.callback(creator)
            self.assertNotIn(5, self.view.players)
            self.assertIn("lobby is full", creator.followup.send.await_args.args[0])
            creator.message.edit.assert_not_awaited()

            set_players(self.view, [1])
            creator.message.edit.side_effect = RuntimeError("edit failed")
            with self.assertRaises(RuntimeError):
                await self.view.add_others.callback(creator)
            self.assertEqual(list(self.view.players), [1])

    async def test_remove_others_permissions_and_roster(self):
        set_players(self.view, [5, 6, 7])
        with patch.object(discord.ui.UserSelect, "values", new_callable=PropertyMock) as values:
            values.return_value = [SimpleNamespace(id=5)]
            unauthorized = interaction(1)
            await self.view.remove_others.callback(unauthorized)
            self.assertEqual(list(self.view.players), [5, 6, 7])
            self.assertTrue(unauthorized.followup.send.await_args.kwargs["ephemeral"])

            creator = interaction(42)
            await self.view.remove_others.callback(creator)
            self.assertEqual(list(self.view.players), [6, 7])
            self.assertNotIn("<@5>", creator.message.edit.await_args.kwargs["view"].roster_display.content)
            self.assertFalse(creator.message.edit.await_args.kwargs["allowed_mentions"].users)

            officer = interaction(10, officer=True)
            await self.view.remove_others.callback(officer)
            self.assertIn("not in this lobby", officer.followup.send.await_args.args[0])
            values.return_value = [SimpleNamespace(id=6)]
            await self.view.remove_others.callback(officer)
            self.assertEqual(list(self.view.players), [7])

            self.view.closed = True
            values.return_value = [SimpleNamespace(id=7)]
            await self.view.remove_others.callback(creator)
            self.assertEqual(list(self.view.players), [7])
            self.assertIn("closed", creator.followup.send.await_args.args[0])

    async def test_remove_others_restores_roster_on_edit_failure(self):
        set_players(self.view, [1, 2, 3])
        creator = interaction(42)
        creator.message.edit.side_effect = RuntimeError("edit failed")
        with patch.object(discord.ui.UserSelect, "values", new_callable=PropertyMock) as values:
            values.return_value = [SimpleNamespace(id=2)]
            with self.assertRaises(RuntimeError):
                await self.view.remove_others.callback(creator)
        self.assertEqual(list(self.view.players), [1, 2, 3])

    async def test_menu_labels_match_component_order(self):
        components = self.view.to_components()
        self.assertEqual(components[0]["content"], self.view.roster())
        self.assertEqual([item["label"] for item in components[1]["components"]], ["Join", "Join Sanma", "Join Yonma"])
        self.assertEqual([item["label"] for item in components[2]["components"]], ["Leave", "Assign Tables", "Close Lobby"])
        self.assertEqual(components[3]["content"], "**Add Others**")
        self.assertEqual(components[4]["components"][0]["placeholder"], "Add Others")
        self.assertEqual(components[5]["content"], "**Remove Others**")
        self.assertEqual(components[6]["components"][0]["placeholder"], "Remove Others")

    async def test_only_creator_or_officer_can_assign_and_at_least_three_are_required(self):
        set_players(self.view, [1, 2, 3])
        non_officer = interaction(1)
        await self.view.assign.callback(non_officer)
        self.assertIn("creator or an officer", non_officer.followup.send.await_args.args[0])
        self.assertTrue(non_officer.followup.send.await_args.kwargs["ephemeral"])
        self.assertFalse(self.view.closed)

        set_players(self.view, [1, 2])
        officer = interaction(10, officer=True)
        await self.view.assign.callback(officer)
        officer.followup.send.assert_awaited_once_with(
            "At least three players are required to assign tables.", ephemeral=True
        )
        self.assertFalse(self.view.closed)

    async def test_creator_can_assign_without_officer_role(self):
        set_players(self.view, [1, 2, 3])
        creator = interaction(42)
        await self.view.assign.callback(creator)
        self.assertTrue(self.view.closed)
        self.assertIn("**Table 1**", creator.channel.send.await_args.args[0])

    async def test_lobbies_have_independent_rosters_and_closing(self):
        other = LobbyView("Mahjong Lobby", "Officer", 123, creator_id=42, score_service=self.score_service)
        await asyncio.gather(
            self.view.join.callback(interaction(1)),
            other.join.callback(interaction(1)),
        )
        await self.view.join.callback(interaction(2))
        await self.view.join.callback(interaction(3))
        self.assertEqual(list(self.view.players), [1, 2, 3])
        self.assertEqual(list(other.players), [1])

        await self.view.assign.callback(interaction(10, officer=True))
        await other.join.callback(interaction(4))
        self.assertTrue(self.view.closed)
        self.assertFalse(other.closed)
        self.assertEqual(list(other.players), [1, 4])

    async def test_assign_closes_lobby_and_announces_seats_and_sit_out(self):
        set_players(self.view, [1, 2, 3, 4, 5])
        officer = interaction(10, officer=True)
        sent = MagicMock(spec=discord.Message)
        officer.channel.send.side_effect = None
        officer.channel.send.return_value = sent
        with patch("ext.Utilities.lobby.assign_tables", return_value=([[4, 3, 2, 1]], [5])):
            await self.view.assign.callback(officer)
        self.assertTrue(self.view.closed)
        self.assertTrue(all(child.disabled for child in controls(self.view)))
        self.assertIn("(closed)", officer.message.edit.await_args.kwargs["view"].roster_display.content)
        officer.followup.send.assert_not_awaited()
        announcement = officer.channel.send.await_args.args[0]
        self.assertIn("[Mahjong Lobby](<https://discord.com/channels/1/2/3>)", announcement)
        self.assertIn("**Table 1**\nEast: <@4>\nSouth: <@3>\nWest: <@2>\nNorth: <@1>", announcement)
        self.assertIn("**Sitting out:** <@5>", announcement)
        self.assertTrue(officer.channel.send.await_args.kwargs["allowed_mentions"].users)
        selector_view = officer.channel.send.await_args.kwargs["view"]
        self.assertEqual(selector_view.timeout, 86400)
        self.assertEqual(selector_view.tables[1].players, [4, 3, 2, 1])
        self.assertIs(selector_view.message, sent)
        self.assertEqual(selector_view.content(), announcement)

        late_join = interaction(6)
        await self.view.join.callback(late_join)
        late_join.followup.send.assert_awaited_once_with("This lobby is closed.", ephemeral=True)

    async def test_all_announcements_are_sent_before_closing(self):
        set_players(self.view, range(10**18, 10**18 + 80))
        officer = interaction(10, officer=True)

        async def send(*args, **kwargs):
            self.assertFalse(self.view.closed)
            officer.message.edit.assert_not_awaited()

        officer.channel.send.side_effect = send
        await self.view.assign.callback(officer)
        self.assertGreater(officer.channel.send.await_count, 1)
        officer.message.edit.assert_awaited_once()
        self.assertTrue(self.view.closed)

    async def test_failed_announcement_keeps_lobby_open_and_warns_of_partial_posts(self):
        set_players(self.view, range(10**18, 10**18 + 80))
        officer = interaction(10, officer=True)
        error = RuntimeError("announcement failed")
        officer.channel.send.side_effect = [MagicMock(spec=discord.Message), error]
        with self.assertRaisesRegex(RuntimeError, "announcement failed"):
            await self.view.assign.callback(officer)
        self.assertEqual(officer.channel.send.await_count, 2)
        officer.message.edit.assert_not_awaited()
        self.assertFalse(self.view.closed)
        self.assertFalse(self.view.is_finished())
        self.assertTrue(all(not child.disabled for child in controls(self.view)))
        officer.response.is_done = MagicMock(return_value=True)
        with self.assertLogs(level="ERROR"):
            await self.view.on_error(officer, error, self.view.assign)
        self.assertIn("already", officer.followup.send.await_args.args[0])
        self.assertTrue(officer.followup.send.await_args.kwargs["ephemeral"])

    async def test_join_waits_for_assignment_announcement_and_close(self):
        set_players(self.view, [1, 2, 3])
        officer, joining = interaction(10, officer=True), interaction(4)
        started, resume = asyncio.Event(), asyncio.Event()

        async def send(*args, **kwargs):
            started.set()
            await resume.wait()

        officer.channel.send.side_effect = send
        assignment = asyncio.create_task(self.view.assign.callback(officer))
        await started.wait()
        join = asyncio.create_task(self.view.join.callback(joining))
        await asyncio.sleep(0)
        self.assertNotIn(4, self.view.players)
        self.assertFalse(join.done())
        resume.set()
        await asyncio.gather(assignment, join)
        self.assertNotIn(4, self.view.players)
        joining.followup.send.assert_awaited_once_with("This lobby is closed.", ephemeral=True)

    async def test_creator_or_officer_can_close_without_assigning(self):
        unauthorized = interaction(1)
        await self.view.close.callback(unauthorized)
        self.assertFalse(self.view.closed)
        self.assertTrue(unauthorized.followup.send.await_args.kwargs["ephemeral"])

        for user_id, officer in ((42, False), (10, True)):
            with self.subTest(user_id=user_id):
                view = LobbyView("Games", "Officer", 123, creator_id=42, score_service=self.score_service)
                user_interaction = interaction(user_id, officer=officer)
                await view.close.callback(user_interaction)
                self.assertTrue(view.closed)
                self.assertTrue(all(child.disabled for child in controls(view)))
                self.assertIn("(closed)", user_interaction.message.edit.await_args.kwargs["view"].roster_display.content)
                user_interaction.followup.send.assert_not_awaited()

    async def test_concurrent_duplicate_joins_only_add_once(self):
        first, second = interaction(1), interaction(1)
        await asyncio.gather(self.view.join.callback(first), self.view.join.callback(second))
        self.assertEqual(list(self.view.players), [1])
        self.assertEqual(first.message.edit.await_count + second.message.edit.await_count, 1)

    async def test_failed_roster_edits_restore_lobby_state(self):
        joining = interaction(1)
        joining.message.edit.side_effect = RuntimeError("edit failed")
        with self.assertRaises(RuntimeError):
            await self.view.join.callback(joining)
        self.assertEqual(list(self.view.players), [])

        set_players(self.view, [1, 2, 3])
        leaving = interaction(2)
        leaving.message.edit.side_effect = RuntimeError("edit failed")
        with self.assertRaises(RuntimeError):
            await self.view.leave.callback(leaving)
        self.assertEqual(list(self.view.players), [1, 2, 3])

        officer = interaction(10, officer=True)
        officer.message.edit.side_effect = RuntimeError("edit failed")
        with self.assertRaises(RuntimeError):
            await self.view.assign.callback(officer)
        self.assertFalse(self.view.closed)
        self.assertTrue(all(not child.disabled for child in controls(self.view)))
        self.assertEqual(self.view.roster_display.content, "**Lobby: Mahjong Lobby**\n**Players: 0**\nNo players yet.")
        officer.channel.send.assert_awaited_once()
        self.assertIn("**Table 1**", officer.channel.send.await_args.args[0])

        creator = interaction(42)
        creator.message.edit.side_effect = RuntimeError("edit failed")
        with self.assertRaises(RuntimeError):
            await self.view.close.callback(creator)
        self.assertFalse(self.view.closed)
        self.assertTrue(all(not child.disabled for child in controls(self.view)))

    async def test_concurrent_assignments_publish_only_once(self):
        set_players(self.view, [1, 2, 3])
        first, second = interaction(10, officer=True), interaction(11, officer=True)
        await asyncio.gather(self.view.assign.callback(first), self.view.assign.callback(second))
        self.assertEqual(first.channel.send.await_count + second.channel.send.await_count, 1)
        messages = [first.followup.send.await_args, second.followup.send.await_args]
        self.assertEqual([call.args[0] for call in messages if call], ["This lobby is closed."])

    async def test_large_announcement_is_split_on_table_boundaries(self):
        self.view.name = "x" * 100
        set_players(self.view, range(10**18, 10**18 + 80))
        officer = interaction(1, officer=True)
        await self.view.assign.callback(officer)
        calls = officer.channel.send.await_args_list
        messages = [call.args[0] for call in calls]
        self.assertGreater(len(messages), 1)
        self.assertTrue(all(f"[{'x' * 100}](<https://discord.com/channels/1/2/3>)" in message
                            for message in messages))
        for number in range(1, 21):
            self.assertEqual(sum(f"**Table {number}**" in message for message in messages), 1)
        selectable = {}
        for call in calls:
            view = call.kwargs["view"]
            for number in view.tables:
                view.tables[number].status = "recorded"
                view.tables[number].report_url = "https://discord.com/channels/" + "9" * 19 + "/" + "9" * 19 + "/" + "9" * 19
            self.assertLessEqual(len(view.content()), MESSAGE_LIMIT)
            selectable.update({number: state.players for number, state in view.tables.items()})
        self.assertEqual(set(selectable), set(range(1, 21)))
        self.assertCountEqual([player for table in selectable.values() for player in table], self.view.players)

    async def test_assignment_link_escapes_lobby_name_markdown(self):
        self.view.name = r"Club [Friday] \ *Games*"
        set_players(self.view, [1, 2, 3])
        officer = interaction(42)
        await self.view.assign.callback(officer)
        self.assertIn(r"[Club \[Friday\] \\ \*Games\*](<https://discord.com/channels/1/2/3>)",
                      officer.channel.send.await_args.args[0])

    async def test_lobby_rejects_join_when_roster_would_be_too_long(self):
        set_players(self.view, range(10**18, 10**18 + 100))
        new_player = interaction(42)
        await self.view.join.callback(new_player)
        self.assertNotIn(42, self.view.players)
        self.assertIn("lobby is full", new_player.followup.send.await_args.args[0])
        new_player.message.edit.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
