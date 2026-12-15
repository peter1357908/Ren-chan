# Ren-chan

Ren-chan is a Discord bot for riichi club management, using Google Sheets for data store. Ren-chan is based on [Ronhorn](https://github.com/Longhorn-Riichi/Ronhorn), as an effort to:
1. isolate the club management commands from the mahjong analysis commands (e.g., `/injustice`)
1. eventually create an end-to-end club management bot with minimal setup

See [Running the bot](#running-the-bot) section on a "quick" start guide.

## Highlighted Functionalities
1. manages recurring events
    - syncs the next occurrence of each Google Calendar series and upcoming one-off events to Discord
    - optionally posts a configurable reminder for each series or individual event.
1. manages club memberships through the `register` slash commands
    - supports self-registration and registration by admin.
1. enables score tracking through the `enter_scores` slash commands
    - supports entering scores for multiple game modes
    - supports entering scores into multiple leaderboards
    - validates the score entry before pushing it to the database).

## Setting up the bot
First, `cp config.template.env config.env`.

### Discord Stuff
1. set up a bot account on Discord's [developer portal](https://discord.com/developers/applications) (`New Application`).
    - (SETTINGS → Bot) Privileged Gateway Intents: `SERVER MEMBERS INTENT` AND `MESSAGE CONTENT INTENT`
1. invite the bot to the respective servers. You can use the developer portal's OAuth2 URL Generator (SETTINGS → OAuth2 → URL Generator):
    - Scopes: bot
    - Bot Permissions:
        * General Permissions: Manage Roles, View Channels, Manage Events, Create Events
        * Text Permissions: Send Messages, Create Public Threads, Send Messages in Threads, Manage Messages, Manage Threads, Use External Emojis
    - Current Bot Invite URLs (private; only usable by owners):
        - [PROD](https://discord.com/oauth2/authorize?client_id=1264000694369910834&permissions=17927462202368&integration_type=0&scope=bot)
        - [TEST](https://discord.com/oauth2/authorize?client_id=1578223948917772439&permissions=17927462202368&integration_type=0&scope=bot)
1. fill in the `Discord Stuff` section of [config.env](config.env). The bot token can be obtained through (SETTINGS → Bot \[→ Reset Token\])

### Google Sheets Stuff
1. set up a [Google Cloud project](https://console.cloud.google.com/). [Enable Google Sheets API access](https://console.cloud.google.com/apis/library/sheets.googleapis.com), and "Create Credentials" for a service account (no need to give it access to the project). Generate a JSON key for that service account and save it as `gs_service_account.json` in the [root directory]
1. make a suitable Google Spreadsheet ([example](https://docs.google.com/spreadsheets/d/1EWBqfQw-873ebhF8npP0Njab9dgSlpn8rOGoRSANOIQ)).
    - optionally, make the sheets publicly viewable but disable downloading/copying for non-editors.
1. share the Spreadsheet with that service account.
1. fill in the `Google Sheets Stuff` section of [config.env](config.env)

### Ruleset Stuff
1. fill in the `Ruleset Stuff` section of [config.env](config.env) -- should be pretty straightforward.

### Recurring Events
EventPoster syncs Google Calendar events to Discord and requires Python 3.11 or newer.

1. In the Google Cloud project containing the service account, [enable the Google Calendar API](https://console.cloud.google.com/apis/library/calendar-json.googleapis.com).
1. In Google Calendar **Settings** → **Settings for my calendars** → **Shared with**, share the calendar with the service account email with **See event details** access. In **Integrate calendar**, copy the Calendar ID.
1. Copy `event_poster.template.toml` to `event_poster.toml` and set `calendar_id`. EventPoster uses the same `gs_service_account.json` as Google Sheets. The service account needs read access only.
1. Review `excluded_names` before starting the bot: all non-private calendar events within the lookahead are eligible by default. List exact, case-sensitive Google Calendar event names to exclude matching occurrences and one-off events. Events explicitly marked private are not posted.
1. Configure or remove the template's `[[reminders]]` entries, including their Discord channel IDs.

See the [EventPoster README](./ext/EventPoster/README.md) for configuration, sync behavior and recovery.

### OPTIONAL: Continuous Deployment
This repo does contain a GitHub Actions workflow that automates deployment to a server via SSH. Follow the below stops to enable this CD pipeline.

1. ensure that you have the repo at `~/Ren-chan` ([`deploy.yml`](./.github/workflows/deploy.yml) assumes this) and you have finish the previous setup steps.
1. generate your SSH key pair. Note that you should replace the `username` part with the target username on the server.
    ```bash
    ssh-keygen -t ed25519 -C "username" -f ~/.ssh/github_deploy_key
    ```
1. if you can manually manage `~/.ssh/authorized_keys` on your server, then append the content of `~/.ssh/github_deploy_key.pub` into that file. HOWEVER, if you are not supposed to manually manage that file -- for example, you are using a Google Cloud VM -- then you should follow your cloud platform's instructions.
    - For Google Cloud VM, you want to add the SSH public key to the VM instance [like so](https://cloud.google.com/compute/docs/connect/add-ssh-keys#after-vm-creation). Note that if you are pasting the content of your public key to Google Cloud console's SSH box, you need to ensure that it ends with the target username (hence the note in the previous step).
1. ensure that your target user has passwordless `sudo` access. Check with `sudo ls /root`. If password is required, changing the setting with `sudo visudo`, and add the following to the end of the file:
    ```
    username ALL=(ALL) NOPASSWD:ALL
    ```
1. finally, you should configure the repository with the following Actions secrets ([`deploy.yml`](./.github/workflows/deploy.yml) depends on them):
    - `SERVER_IP`: the external IP of your server
    - `SERVER_SSH_KEY`: the content of `~/.ssh/github_deploy_key`
    - `SERVER_USER`: the same username as you configured earlier

#### Using continuous deployment
1. Commit and push changes to `main`, or merge them into `main`. The [deployment workflow](./.github/workflows/deploy.yml) runs automatically, except when only the root `README.md` changes.
1. Check the GitHub Actions run for success. The workflow runs [`deploy.sh`](./deploy/deploy.sh) on the server, which pulls the server checkout's configured branch, installs dependencies, and restarts the service.
1. If slash commands or their permissions were added or changed, the bot owner must send the regular Discord command `rc/sync` after deployment.

The regular command `rc/restart` restarts the bot but does not pull changes; see [bot.py](./bot.py) for the admin commands. Regular command failures are logged and receive a reply if the bot can send messages in the channel, including for unrecognized prefixed commands and unauthorized attempts.

## Running the bot

### Production service
The deployment scripts require a Linux host running systemd, Git, Python and Pipenv available to the service's login shell, and sudo access to install and manage the service. Run them as an existing deployment user, with the checkout at `/home/<user>/Ren-chan`, and the configured credentials and resources accessible to that user. The systemd unit uses that path for its working directory and logs; it does not use the script's checkout path if that differs.

1. ensure you complete all steps in [the setup](#setting-up-the-bot).
1. run `./deploy/deploy.sh` (see [repo structure](#repository-structure) for a breakdown of `deploy.sh`).
1. **IF** this is your first time deploying the bot to a server, **OR IF** you made a change to the I/O of any slash commands, then you need to run the `rc/sync` regular command to sync the slash commands (just post this as a message in the server and ensure it's visible to the bot).
    - `rc/restart` is another convenient admin command to restart the bot. For all bot admin commands, check [bot.py](bot.py).

The bot writes application logs to `logs/bot.log`, rotating at 5 MB with one backup. Service stdout and stderr go to the systemd journal, whose retention is managed by the host. View them with `journalctl -u "ren-chan@$(whoami).service" -f`.

### Testing locally
For temporary testing, use a separate checkout and follow [Setting up the bot](#setting-up-the-bot) to configure a separate Discord bot, server, Google Sheets and Google Calendar. Run the test bot in the foreground rather than as a systemd service.

From the test checkout's root, with Python and Pipenv installed:
```bash
pipenv install --deploy --ignore-pipfile
pipenv run python bot.py
```

Then, run `rc/sync` where applicable -- same as production usage.


## Repository Structure:
- `bot.py`: entry point of the Discord bot. Does the following:
    1. imports `global_stuff.py`, which does the following:
        1. load all the environment variabels from `config.env`
    1. set up the non-slash Discord commands
    1. set up command error handlers (both slash and non-slash)
- `deploy/`: deployment-related scripts and service units.
    - `ren-chan@.service`: template for the system-wide service (it cannot be a user-level service because it would die with the user session).
        - The input specifier determines the user running the service.
        - Restarts the bot automatically 5 seconds after it dies.
    - `deploy.sh`: deploys the bot as a system-wide service, under the current user.
        1. pulls from remote
        1. installs latest depdendencies according to `Pipfile.lock`
        1. sets up the service according to `ren-chan@.service` under the current user.
    - `start_service.sh`: installs dependencies and starts or restarts the same service without pulling from remote.
    - `stop_service.sh`: stops the service (i.e., shuts down the bot)
    - `undeploy.sh`: stops and deletes the service, uninstalls the pip environment, and removes the log files.
- `/ext/`: Discord bot extensions (each extension is a suite of slash commands and their helper functions)
    - [`EventPoster`](./ext/EventPoster/README.md): automates posting regular events and reminders for those events.
    - [`Utilities`](./ext/Utilities/README.md): various utilities, including recording in-person games, managing club membership, etc.

## Relevant Links / References
- [Ronhorn](https://github.com/Longhorn-Riichi/Ronhorn)
- [Ronnie](https://github.com/RiichiNomi/ronnie)

[root directory]: /
