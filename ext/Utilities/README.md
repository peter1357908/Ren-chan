# Utilities

The [cog](./cog.py) registers the utility commands and delegates lobby
interactions to [lobby.py](./lobby.py) and table assignment to
[lobby_assignments.py](./lobby_assignments.py).

## Lobby

Use `/lobby` to create a lobby, optionally specifying a name (default:
`Mahjong Lobby`). `Join` and `Leave` update the shared roster; if an action
does not apply to you, the bot replies privately. The lobby creator or an
officer can use `Add Others` to add another user or `Remove Others` to remove
a player. Both menus show server users; removing someone not in the lobby is
rejected. Each menu has a label above it. The creator or
an officer can also use `Assign Tables` to announce randomized tables and
seats, mentioning the players, then close the lobby. Each assignment message
links back to the original lobby through its name. Three-player tables use East,
South, and West; four-player tables also use North.

`Join` adds a player without a game-mode preference. `Join Sanma` and
`Join Yonma` join with that preference or change an existing player's
preference. Players added by a manager start without a preference and can
choose one themselves.

Assignment first maximizes the number of four-player (yonma) tables, then
places players at tables matching their preferences where possible. Any
remaining players fill the remaining seats, even if those seats do not match
their preference. Players and seats are randomized; if preferences need to be
strictly respected, use separate lobbies.

The lobby creator or an officer can close it without assigning tables. A lobby
also expires after one hour without any button interaction. Its roster and
buttons remain visible, but the buttons no longer work.

At least three players are needed. With five players, four are assigned to a
yonma table and one player sits out; yonma preferences are prioritized and
ties are randomized. Otherwise, tables contain
three or four players, maximizing the number of four-player tables.

Every number of players greater than five can be partitioned into threes and
fours.
<details>
<summary>Proof by Induction</summary>
6 = 3 + 3, 7 = 3 + 4, and 8 = 4 + 4. By induction, for any number
of at least 9, subtracting 3 leaves a number of at least 6 that can already
be partitioned; adding a table of 3 gives a partition for the original number.
</details>

Lobbies are held in memory. After the bot restarts, create a new lobby; buttons
on old lobby messages no longer work. Discord's message-size limit also limits
the number of players that fit in a lobby. If an announcement fails, the lobby
stays open; check the channel for partially posted assignments before retrying.
If closing the lobby fails after announcements are sent, it may also remain open.
Assignments can span multiple messages to fit Discord's content and select-menu
limits; each message owns the selector and score state for its own tables.

## Entering scores from assigned tables

Each assignment announcement has a table selector that anyone can use. Select
a table and enter its scores and game length; score fields show the seat and
the player's server display name, shortened to 20 characters. A private review
shows the assigned players, scores, chombo counts, and leftover points, with
buttons to edit any of them or submit the scores. Anyone can submit to the
Friendly leaderboard; only officers and elders can submit to the Club
leaderboard. Chombo and leftover points default to zero. Game mode is inferred
from whether a North player is selected; East, South, and West are required.

The review shows score-total discrepancies, including how many points are
short or over, and disables submission until validation errors are corrected.
Scores and chombo remain attached to their seats when players change. If North
is removed, clear any North score and chombo before submitting a sanma game.
Errors are private.

A successful submission is reported as a reply to the assignment message,
showing the table number and who entered the scores; the table's players are
mentioned. The assignment message is then updated with a `Recorded` link to the
report, and the selector shows that table as recorded. Several people may open
the same table at once. Only one submission can run for that table at a time;
after it succeeds, later selections and submissions are rejected. A submission
rejected by score validation leaves the table open.

If the score-writing operation raises an exception, the table is marked
`Check required` and can no longer be entered from the selector. The bot cannot
determine whether a failed Sheets request was applied: the game row and score
rows are separate, non-atomic writes. Check both worksheets and resolve any
partial entry before retrying with a score-entry command. If the score write
succeeds but the report fails, the table remains recorded without a report
link. The bot needs permission to send messages and read message history in the
lobby channel to post and update these messages.

The selector remains active for 24 hours after its last interaction while the
bot is running. Its table statuses and duplicate-submission protection are
in-memory only and do not survive a bot restart or selector expiry. The existing
`/enter_game_result` command remains available for games without an assignment.

## Entering scores without a lobby

Use `/enter_game_result` to select players and seats, then use the private
`Enter scores` button to open the scores and game-length form. The private
prompt is replaced by the review after the form is submitted. East, South, and
West are required; North is optional. The same review, editing controls,
validation, and leaderboard permissions used by lobby entries apply. On
success, the bot posts a report in the channel showing who entered the scores
and mentioning the players.

The reusable forms and per-message table state live in
[score_entry.py](./score_entry.py). A table is reserved only during submission,
not while a draft is being edited. Score validation and spreadsheet writes
continue through `_submit_scores` and `_enter_scores` in [cog.py](./cog.py).

Runtime Sheets operations use [sheets.py](./sheets.py) to serialize access to
the shared client and run blocking calls in a worker thread. The client in
[config.py](./config.py) uses 10-second connect and 30-second read timeouts per
request, not a deadline for the entire multi-request operation. Cancellation
does not stop a request already running in a thread: the lock remains held
until that operation finishes. If a submission task is cancelled, the table
can remain reserved until the selector expires; check both worksheets before
entering that game's scores another way. Client initialization still runs
during startup.

Future work: allow other members to submit Club scores for officer/elder approval.

Run the utility tests from the repository root with
`python -m unittest discover -s ext/Utilities/tests`.
