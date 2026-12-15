# note that `global_stuff` loads the `config.env` variables and configures logging
from global_stuff import assert_getenv

import discord
from discord import app_commands, Interaction
from discord.ext import commands
import logging
import traceback

DISCORD_TOKEN = assert_getenv("bot_token")
EXTENSIONS_FILE = assert_getenv("extensions_file")
COMMAND_PREFIX = assert_getenv("command_prefix")
BOT_MAINTAINER_ID = assert_getenv("bot_maintainer_id")
BOT_TEST_CHANNEL_ID = assert_getenv("bot_test_channel_id")

try:
    with open(EXTENSIONS_FILE, 'r') as f:
        EXTENSIONS = [l.strip('\n') for l in f.readlines()]
except FileNotFoundError:
    with open(EXTENSIONS_FILE, 'w') as f:
        EXTENSIONS = []

# initialize the bot.
intents = discord.Intents.default()
intents.members = True # necessary e.g., to get members of a role
intents.message_content = True # necessary for regular commands to work
bot = commands.Bot(
    command_prefix=COMMAND_PREFIX,
    intents=intents)

# bot commands (non-slash; only for the admin/owner)
# ====================
@bot.command(name='sync', hidden=True)
@commands.is_owner()
async def sync(ctx: commands.Context):
    # note that global commands need to be explicitly copied to the guild
    await bot.tree.sync(guild=ctx.guild)
    await ctx.send(f"Synced slash commands exclusive to this server ({ctx.guild.name}).")

@bot.command(name='sync_global', hidden=True)
@commands.is_owner()
async def sync_global(ctx: commands.Context):
    await bot.tree.sync()
    await ctx.send("Synced global slash commands.")

# Assuming we configured the service to restart the bot automatically,
# we only need to gracefully shut down the bot for the "restart" command.
@bot.command(name='restart', hidden=True)
@commands.is_owner()
async def restart(ctx: commands.Context): 
    await ctx.send("Shutting down and letting systemd handle restart.")
    await bot.close()

@bot.command(name='load', hidden=True)
@commands.is_owner()
async def load_extension(ctx: commands.Context, extension_name: str): 
    await bot.load_extension(extension_name)

    await ctx.send(f"Loaded extension: {extension_name}.")

@bot.command(name='unload', hidden=True)
@commands.is_owner()
async def unload_extension(ctx: commands.Context, extension_name: str): 
    await bot.unload_extension(extension_name)

    await ctx.send(f"Unloaded extension: {extension_name}.")

@bot.command(name='reload', hidden=True)
@commands.is_owner()
async def reload_extension(ctx: commands.Context, extension_name: str=""):
    if extension_name:
        await bot.reload_extension(extension_name)

        await ctx.send(f"Reloaded extension: {extension_name}.")
    else:
        for extension in EXTENSIONS:
            await bot.reload_extension(extension)
        
        await ctx.send(f"Reloaded all extensions: {EXTENSIONS}.")

# bot events
# ====================
@bot.event
async def on_ready():
    logging.info(f"{bot.user} is now online.")

    try:
        bot_test_channel = await bot.fetch_channel(BOT_TEST_CHANNEL_ID)
    except discord.NotFound:
        logging.warning("bot-test channel not found! Could not post successful start message.")
        return
    except discord.Forbidden:
        logging.warning("No permission to access the bot-test channel.")
        return
    
    await bot_test_channel.send("(Re-)started successfully!")

# official way to handle all regular command errors
@bot.event
async def on_command_error(ctx: commands.Context, error: commands.CommandError):
    try:
        if isinstance(error, commands.errors.NotOwner):
            message = f"`{COMMAND_PREFIX}` commands are exclusive to this bot's owner."
        elif isinstance(error, commands.CommandNotFound):
            message = f"Unknown `{COMMAND_PREFIX}` command."
        else:
            message = f"Command `{COMMAND_PREFIX}{ctx.command or ''}` failed. Please check the bot log for details."
        await ctx.reply(message, allowed_mentions=discord.AllowedMentions.none())
    finally:
        raise error

# somewhat unofficial way to handle all slash command errors
# https://stackoverflow.com/a/75815621/21452015
# also see here: https://discordpy.readthedocs.io/en/stable/ext/commands/api.html#discord.ext.commands.Cog.cog_app_command_error
async def on_app_command_error(interaction: Interaction, error: app_commands.AppCommandError):
    if isinstance(error, app_commands.errors.MissingRole):
        await interaction.response.send_message(f"You do not have the required role ({error.missing_role}) to use this command.", ephemeral=True)
    elif isinstance(error, app_commands.errors.MissingAnyRole):
        await interaction.response.send_message(f"You do not have any of the required roles ({error.missing_roles}) to use this command.", ephemeral=True)
    elif isinstance(error, app_commands.errors.CommandInvokeError):
        # here it's especially important so the bot isn't stuck "thinking" (e.g., from `defer()`)
        # meanwhile, the user also gets an idea of what they might have done wrong.
        error_message = f"Ah oh an error occurred! This is likely due to a bug in the code... <@{BOT_MAINTAINER_ID}> -- come fix this!"
        if interaction.response.is_done():
            # NOTE: `ephemeral` here only works if `defer()` was called with `ephemeral=True`
            await interaction.followup.send(error_message)
        else:
            await interaction.response.send_message(error_message)
        # do NOT `raise error` here; this somehow results in the error being
        # sent here again (TOTHINK: but only once! Intriguing...)
        logging.warning(''.join(traceback.format_exception(error))) # log the command error as a warning
    else:
        raise error
bot.tree.on_error = on_app_command_error

async def setup_hook():
    # note that extensions should be loaded before the slash commands
    # are synched. Here we ensure that by only allowing manual synching
    # once the bot finishes loading (i.e., `setup_hook()` has been called)
    for extension in EXTENSIONS:
        await bot.load_extension(extension)
bot.setup_hook = setup_hook
bot.remove_command('help')  # not bothering with a help command

# `log_handler=None` will make the bot respect any existing logging configuration. 
bot.run(DISCORD_TOKEN, log_handler=None)
