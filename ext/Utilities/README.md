# Utilities

The [cog](./cog.py) registers the utility commands and delegates lobby
interactions to [lobby.py](./lobby.py) and table assignment to
[lobby_assignments.py](./lobby_assignments.py).

## Lobby

Use `/lobby` to create a lobby, optionally specifying a name (default:
`Leaderboard Games`). `Join` and `Leave` update the shared roster; if an action
does not apply to you, the bot replies privately. The lobby creator or an
officer can use `Add Others` to add another user or `Remove Others` to remove
a player. Both menus show server users; removing someone not in the lobby is
rejected. Each menu has a label above it. The creator or
an officer can also use `Assign Tables` to announce randomized tables and
seats, mentioning the players, then close the lobby. Three-player tables use East, South, and
West; four-player tables also use North.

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

## Entering scores from assigned tables

Each assignment announcement has a table selector for officers and elders.
Select a table and enter its scores and game length. A private review shows
the assigned players, scores, chombo counts, and leftover points, with buttons
to edit any of them or submit to the Club or Friendly leaderboard. Chombo and
leftover points default to zero. Game mode is inferred from whether a North
player is selected; East, South, and West are required.

The review shows score-total discrepancies, including how many points are
short or over, and disables submission until validation errors are corrected.
Scores and chombo remain attached to their seats when players change. If North
is removed, clear any North score and chombo before submitting a sanma game.
Errors are private; a successful score announcement is public.

Each selection starts a separate entry, so coordinate with other officers to
avoid recording the same game twice. If a submission reports a possible
failure, check both leaderboard worksheets before retrying: the two writes
are not atomic.

The selector remains active for 24 hours after its last interaction while the
bot is running. Like lobbies, it does not survive bot restarts. The existing
score-entry slash commands remain available.

Future work: reuse the score-entry forms for games without lobby assignments,
and allow other members to submit scores for officer/elder approval.

Run the utility tests from the repository root with
`python -m unittest discover -s ext/Utilities/tests`.
