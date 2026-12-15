import importlib.util
import inspect
import sys
import unittest
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import AsyncMock, mock_open, patch

from discord import app_commands
from discord.ext import commands


ROOT = Path(__file__).resolve().parents[1]


def load_module(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class CommandDescriptionTests(unittest.TestCase):
    def test_all_cog_command_descriptions_fit_discord_limit(self):
        config = ModuleType("ext.Utilities.config")
        config.OFFICER_ROLE = "Officer"
        config.ELDER_ROLE = "Elder"
        config.BOT_MAINTAINER_ID = 123
        config.MAX_NAME_LEN = 30
        config.SANMA_STARTING_POINTS = 35000
        config.YONMA_STARTING_POINTS = 25000
        helpers = ModuleType("ext.Utilities.helpers")
        global_stuff = ModuleType("global_stuff")
        global_stuff.assert_getenv = lambda name: {"guild_id": "123", "officer_role": "Officer"}[name]

        checked = 0
        with patch.dict(sys.modules, {
            "ext.Utilities.config": config,
            "ext.Utilities.helpers": helpers,
            "global_stuff": global_stuff,
        }):
            for path in sorted((ROOT / "ext").glob("*/cog.py")):
                module = load_module(f"ext.{path.parent.name}._test_description_cog", path)
                for _, cog in inspect.getmembers(module, inspect.isclass):
                    if cog.__module__ != module.__name__ or not issubclass(cog, commands.Cog):
                        continue
                    for command in cog.__cog_app_commands__:
                        descendants = command.walk_commands() if isinstance(command, app_commands.Group) else ()
                        for item in (command, *descendants):
                            with self.subTest(command=item.qualified_name):
                                self.assertLessEqual(len(item.description), 100)
                                checked += 1
        self.assertGreater(checked, 0)


class CommandErrorTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        global_stuff = ModuleType("global_stuff")
        global_stuff.assert_getenv = lambda name: {
            "bot_token": "test",
            "extensions_file": "extensions",
            "command_prefix": "rc/",
            "bot_maintainer_id": "123",
            "bot_test_channel_id": "456",
        }[name]
        with patch.dict(sys.modules, {"global_stuff": global_stuff}), \
             patch("builtins.open", mock_open(read_data="")), \
             patch.object(commands.Bot, "run"):
            self.module = load_module("_test_bot", ROOT / "bot.py")

    async def test_not_owner_replies_without_ping_and_reraises(self):
        ctx = SimpleNamespace(reply=AsyncMock())
        error = commands.NotOwner("Not the owner")
        with self.assertRaises(commands.NotOwner) as caught:
            await self.module.on_command_error(ctx, error)
        self.assertIs(caught.exception, error)
        ctx.reply.assert_awaited_once()
        message = ctx.reply.await_args.args[0]
        self.assertIn("rc/", message)
        self.assertIn("owner", message)
        self.assertFalse(ctx.reply.await_args.kwargs["allowed_mentions"].replied_user)

    async def test_other_errors_reply_and_reraise(self):
        for error, command, expected in (
            (commands.CommandInvokeError(RuntimeError("sync failed")), self.module.bot.get_command("sync"), "rc/sync"),
            (commands.CommandNotFound("not found"), None, "rc/"),
        ):
            with self.subTest(error=error):
                ctx = SimpleNamespace(reply=AsyncMock(), command=command)
                with self.assertRaises(type(error)) as caught:
                    await self.module.on_command_error(ctx, error)
                self.assertIs(caught.exception, error)
                ctx.reply.assert_awaited_once()
                self.assertIn(expected, ctx.reply.await_args.args[0])
                self.assertNotIn(str(error), ctx.reply.await_args.args[0])
                allowed_mentions = ctx.reply.await_args.kwargs["allowed_mentions"]
                self.assertFalse(allowed_mentions.everyone)
                self.assertFalse(allowed_mentions.replied_user)

    async def test_original_error_is_reraised_if_reply_fails(self):
        ctx = SimpleNamespace(
            reply=AsyncMock(side_effect=RuntimeError("send failed")),
            command=self.module.bot.get_command("sync"),
        )
        error = commands.CommandInvokeError(RuntimeError("sync failed"))
        with self.assertRaises(commands.CommandInvokeError) as caught:
            await self.module.on_command_error(ctx, error)
        self.assertIs(caught.exception, error)
        self.assertEqual(str(caught.exception.__context__), "send failed")

    async def test_long_unknown_command_has_a_reply_within_discord_limit(self):
        ctx = SimpleNamespace(reply=AsyncMock(), command=None, invoked_with="*" * 1900, prefix="rc/")
        with self.assertRaises(commands.CommandNotFound):
            await self.module.on_command_error(ctx, commands.CommandNotFound("not found"))
        message = ctx.reply.await_args.args[0]
        self.assertLessEqual(len(message), 2000)
        self.assertIn("`rc/`", message)
