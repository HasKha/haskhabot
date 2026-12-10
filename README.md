# toadbot

A Discord bot for organizing events posted in a channel. Most features are turned on per channel in
[`config.json`](#configuration). It has no database: on startup it rescans its channels, then follows new,
edited and deleted posts.

An *event post* is a post with a Discord timestamp (`<t:1760000000:F>`) or "on fill" in it; the features
below work on those.

| Feature | What it does |
|---|---|
| [Event list](#event-list) | Keeps a sorted list of upcoming events (posts with a Discord timestamp) in another channel. |
| [Event threads](#event-threads) | Opens a thread on each new event post, with the poster and everyone who reacts added to it. |
| [Signup reactions](#signup-reactions) | Reacts to each new event post with the emotes in it, so people can click one to sign up for that role. |
| [Past forwards](#past-forwards) | Deletes forwarded event posts some hours (2 by default) after the event starts. |
| [Past threads](#past-threads) | Closes the thread on each event post some hours (4 by default) after the event starts. |
| [`/listsignups`](#listsignups) | In an event's thread: who signed up for each role. |
| [`/pingchosen`](#pingchosen) | In an event's thread: pings the people the host chose for each role. |
| [`/remind`](#remind) | In an event's thread: does the same some minutes before the event starts. |
| [`/remindme`](#remindme) | In an event's thread: DMs you some minutes before the event starts. |
| [Pats](#pats) | Reacting to one of the bot's messages with `:ToadPat:` (or other emotes you pick) gets a happy toad noise back. |

Setup: [create the bot in Discord](#create-the-bot-in-discord), [configure it](#configuration),
[run it](#run). Working on the code: [Development](#development).

## Features

### Event list

Turned on with `"list_in"`. Watches source channels for event posts and keeps a sorted list of them in a
list channel: time · author · first lines · link. Events drop off the list 2 hours after they start
(configurable). A source can feed several lists and a list can collect several sources. The bot edits its
own list messages in place.

What gets listed:

- **Timestamps** anywhere in a post: its text, embeds, or layout components (the newer message
  format some bots use). A post with several timestamps (e.g. start and end) is listed under the
  earliest.
- **"on fill"** (also "on-fill", "onfill", any case): the event starts as soon as enough people
  join. It's listed at the time it was posted and shown as *On fill*. If the post also has an
  earlier timestamp, that wins.
- **Forwards**: a post forwarded from another server is read from Discord's copy of the original,
  so the bot doesn't need to be in that server. The entry links to the original and shows
  *fwd by* the member who forwarded it. The copy is frozen: later edits to the original aren't seen.

Each entry starts with a random custom emoji from the server, which stays the same for that event.
Plain links to messages in other servers can't be read: the bot only sees servers it's in.

Each list channel works on its own: if one can't be reached (wrong ID, missing permissions in it or
in one of its sources), the bot logs it and keeps retrying while the other lists carry on.

### Event threads

Turned on with `"threads"`, in any channel, listed or not. When an event post is sent there, the bot opens
a thread on it, named after the post's first line and the event's date, e.g. "Raid night | Fri Dec 12",
and adds whoever posted it. The date is the start the event list shows, in the [`"timezone"`](#configuration)
setting's time zone, the US west coast's by default; a post listed as "on fill" gets no date, and changing the
setting doesn't rename existing threads. Forwards don't get a thread, nor do posts that existed before the bot started or that only
become event posts when edited. If the poster is a bot (an event bot), the thread is opened but nobody is
added. The thread archives after a week without activity, Discord's longest.

When someone reacts to an event post in that channel that has a thread, with any emote, the bot adds them
to the thread, whoever opened it. A thread archived for inactivity is reopened to add them, unless the channel
closes [past threads](#past-threads) and the time to close it has passed. The bot's own reactions and other bots'
don't count.

This needs the **Create Public Threads** and **Send Messages in Threads** permissions in each of these
channels. Without them the bot logs one warning, doesn't open threads or add anyone, and keeps everything
else working; it notices within a minute when they're granted.

### Signup reactions

Turned on with `"signup_reactions"`, in any channel, listed or not. When an event post is sent there, the
bot adds each emote in it, custom
or unicode, as a reaction, so people can click one to sign up for that role. When the post is edited,
only emotes the edit added get a reaction. Each emote is tried once per post, so an emote the bot can't
use (e.g. a custom one from another server) is skipped with one warning in the log, and a bot that keeps
editing its own post triggers nothing. Forwards never get reactions, and neither do posts that existed
before the bot started: the first edit the bot sees of such a post only records its emotes.

This needs the **Add Reactions** permission in each of these channels. Without it the bot logs one warning,
doesn't react, and keeps the list and the commands working; it notices within a minute when the
permission is granted.

### Past forwards

Turned on with `"delete_past_forwards"`, in any channel, listed or not: its value is the number of hours,
like `2` (or `1.5`), and `true` means 2. A forwarded event post there is deleted that many hours after the event
starts (its earliest timestamp, as in the [event list](#event-list)), so the channel keeps only the forwards
still worth reading. A forward of an event that started longer ago is deleted as soon as it's posted.

Only forwards with a timestamp are deleted: the channel's own posts, "on fill" forwards (no start time to
count from) and forwards that aren't event posts stay. On startup, and when it gets its permissions back,
the bot scans the channel (up to `HISTORY_LIMIT` messages) and deletes the forwards whose time passed
while it was off or couldn't see them. A deleted forward also leaves the event list then: with 2 hours and the
default `KEEP_AFTER_START_HOURS` of 2, that's when the list drops it anyway. A longer `KEEP_AFTER_START_HOURS`
doesn't keep deleted forwards listed.

This needs the **Manage Messages** permission in each of these channels (to delete other people's posts).
Without it the bot logs one warning, deletes nothing, and keeps everything else working; it notices within a
minute when it's granted, and deletes what's due then.

### Past threads

Turned on with `"close_past_threads"`, in any channel, listed or not: its value is the number of hours, like
`4` (or `4.5`), and `true` means 4. The thread on an event post there is closed (archived) that many hours after
the event starts (its earliest timestamp, as in the [event list](#event-list)), so the channel's list of threads
keeps only the events still to come. Usually that's the thread the bot opened with
[event threads](#event-threads) on.

Anyone can still read a closed thread, and a message in it reopens it as usual: the bot leaves a thread opened or
reopened after its closing time alone. A new start time edited into the post moves the closing with it. Forwards'
threads and "on fill" events (no start time to count from) are left open: they archive after a week without
activity, like any other thread. On startup, the bot closes the open threads whose time passed while it was off.

The bot closes the threads it opened. Threads someone else opened on an event post (another bot, or a person on a
post from before the bot started) are closed too if it has **Manage Threads** in the channel; otherwise they're
left open, with a line in the log.

### Commands

The commands run in the thread started from an event post, in a channel with any feature on. Anywhere else
they tell you to run them in an event's thread.

#### /listsignups

Replies with one line per signup emote: the count and who reacted. Only the bot's own emotes are listed,
and the bot itself isn't counted. A small line at the bottom gives the number of players: everyone
signed up, counted once however many emotes they picked, plus the host (the post's author). When a bot posted
the event there's no host, and the line doesn't mention one.

#### /pingchosen

Reactions are only how people sign up. The people *chosen* for each role are the ones the host writes
into the post: edit it so the line for a role has the emote followed by @mentions.

```
:tank: @name1 @name2
:heal: @name2 @name3
:dps:  @name4 @name5
```

`/pingchosen` replies with those lines and pings everyone on them, plus the host (whoever made the post,
unless it was a bot).

`/pingchosen name:Toad Commander` also adds the squad-join command in a code block, for the chosen to copy into
GW2's chat. The name can be a character or an account name (`Name.1234`):

```
/sqjoin Toad Commander
```

A line counts if it has an emote and at least one user mention; an emote with no names is an open role and
is skipped. Someone mentioned on a line without an emote has no role (they're mentioned for another reason),
so they aren't pinged as chosen. Names must be real mentions (not plain text or role mentions).

#### /remind

`/remind minutes:30` does what `/pingchosen` does, 30 minutes before the post's start time.

A reminder follows the post: it reads it again whenever it's edited, so you can set it before anyone is
chosen, and picks or a new start time added later are used. If the time comes, or has already passed, with
no one chosen, it goes out as soon as an edit chooses someone. It's sent once, and dropped once the event
starts. Setting a reminder again with the same `minutes` replaces it; different `minutes` give separate
reminders, but ones that come due together ping only once. Reminders are kept in memory only: restarting
the bot drops any that are pending. `/remind` refuses, with an error, "on fill" posts and posts without a
timestamp (the same case: no fixed start time to count back from), and events that have already started;
a reminder whose post becomes one of those is dropped.

#### /remindme

`/remindme minutes:30` DMs you 30 minutes before the post's start time, whether or not you're chosen: the
post's first line, its start time (shown in your own time zone, and how long from now), and a link back to
the post. Only you see the command's replies, so nothing is posted in the thread.

It follows the post like `/remind` does: a new start time moves it, it's sent once, and it's dropped once the
event starts, loses its start time, or is deleted. The same `minutes` set again replaces yours; other
people's `/remindme` and the thread's `/remind` are separate. It refuses the same posts `/remind` does, and
is lost on restart like it. If your DMs are closed to the bot (Discord's *Direct Messages* privacy setting for
the server), it pings you with the reminder in the thread instead.

### Pats

On in every channel: when someone reacts to one of the bot's own messages (a command reply, a reminder, ...)
with a pat emote, the bot replies to that message with a happy noise, like *happy toad noises* 🐸. Reactions
on other people's messages, and emotes typed in a message, don't count.

The pat emotes are `"pat_emotes"` in [`config.json`](#configuration), `["ToadPat"]` if it's left out. Each is
a custom emote's name (`"ToadPat"`, `":ToadPat:"`, any case), an emoji (`"👍"`) or its Discord shortcode
(`":thumbsup:"`). Any skin tone of an emoji counts. `"pat_emotes": []` turns pats off.

To keep it from flooding a channel, the bot answers at most one pat per channel every 15 seconds. It doesn't
answer pats in list channels (it would mistake its answer for part of the list), nor pats from bots. It needs
**Send Messages** (or **Send Messages in Threads**) where the patted message is; without it, it logs a warning.

## Create the bot in Discord

1. Go to <https://discord.com/developers/applications> → **New Application**.
2. **Bot** tab:
   - **Reset Token** → copy it (shown once) into `.env` as `DISCORD_TOKEN`.
   - Enable **Message Content Intent** (required to read the posts).
   - Optionally turn off **Public Bot** so only you can invite it.
3. **OAuth2** tab → copy the **Client ID**, then open this URL (replace `CLIENT_ID`) and pick your server:
   `https://discord.com/oauth2/authorize?client_id=CLIENT_ID&scope=bot%20applications.commands&permissions=309237738560`
   (View Channels, Send Messages, Manage Messages, Embed Links, Read Message History, Add Reactions,
   Create Public Threads, Send Messages in Threads.)
   Already invited the bot? Open the new URL again to re-invite it: the slash commands, the reactions,
   the threads and deleting past forwards need the extra scope and permissions. The commands register
   when the bot starts and should show up right away; if they don't, reload Discord (Ctrl+R) and check
   the bot's log for "Couldn't register".
4. In Discord: **User Settings → Advanced → Developer Mode** on, then right-click each channel →
   **Copy Channel ID** for each channel you'll put in `config.json`.

Use a dedicated list channel where only the bot can post: deny **Send Messages** for `@everyone`
and allow it for the bot.

## Configuration

Copy `.env.example` to `.env` and fill in the token; real environment variables override it. With
Docker, pass the same file via `--env-file` or a compose `env_file:`. Copy `config.example.json` to
`config.json` (git-ignored) and give each channel the bot works in an entry under `channels`:

```json
{
  "channels": [
    {"id": 111111111111111111, "name": "scheduling", "list_in": [222222222222222222, 444444444444444444],
     "signup_reactions": true, "threads": true, "delete_past_forwards": 2, "close_past_threads": 4},
    {"id": 333333333333333333, "name": "partner-events", "list_in": [444444444444444444]},
    {"id": 555555555555555555, "name": "fills", "signup_reactions": true, "threads": true}
  ],
  "pat_emotes": ["ToadPat", ":thumbsup:"],
  "timezone": "America/Los_Angeles"
}
```

| Key | |
|---|---|
| `id` | Required. The channel's ID. |
| `name` | Optional. A note for whoever reads the file; the bot doesn't use it. |
| `list_in` | List channels to list this channel's event posts in ([Event list](#event-list)). |
| `signup_reactions` | `true` to react to event posts with their emotes ([Signup reactions](#signup-reactions)). |
| `threads` | `true` to open a thread on each event post ([Event threads](#event-threads)). |
| `delete_past_forwards` | Hours after the event starts to delete forwarded event posts, like `2`; `true` means 2 ([Past forwards](#past-forwards)). |
| `close_past_threads` | Hours after the event starts to close the thread on an event post, like `4`; `true` means 4 ([Past threads](#past-threads)). |

Every channel feature is off unless the entry turns it on, and an entry must turn at least one on. Above,
`scheduling` is listed in two lists, gets reactions and threads, has its past forwards deleted after 2 hours
and its threads closed after 4;
`partner-events` is only listed, in the second list, which combines both channels; `fills` isn't listed
anywhere but gets reactions and threads.

List channels don't get an entry of their own (the bot would act on its own list posts), and each channel
has one entry. IDs are plain numbers (no quotes). Unknown keys are rejected, so a misspelled setting
stops the bot with an error instead of being ignored. After editing `config.json`, restart the bot.

Next to `channels`, settings for the whole bot, all optional:

| Key | |
|---|---|
| `pat_emotes` | Emotes that get a happy noise when reacted on the bot's messages ([Pats](#pats)). Default `["ToadPat"]`; `[]` turns it off. |
| `timezone` | The time zone of the dates in thread names ([Event threads](#event-threads)), by its [tz database name](https://en.wikipedia.org/wiki/List_of_tz_database_time_zones), like `"Europe/London"` or `"UTC"`. Default `"America/Los_Angeles"` (US west coast). |

Upgrading from the old format with `"mappings"` and `"reaction_channels"`: the bot refuses it with an error.
Give each source channel an entry whose `list_in` holds the lists its pairs pointed to, with
`"signup_reactions": true` (the old default) unless `reaction_channels` left it out, and add `"threads": true`
where you want threads. A channel that was only in `reaction_channels` gets an entry with just
`"signup_reactions": true`.

The settings below apply to every channel. `.env` and relative paths, like the default `config.json`,
are looked up in the working directory: run the bot from the folder that holds them.

| Variable | |
|---|---|
| `DISCORD_TOKEN` | Bot token (required) |
| `CONFIG_FILE` | Path to the config file (default: `config.json`) |
| `PREVIEW_LINES` | Lines of each post shown in the list (default 3) |
| `HISTORY_LIMIT` | Messages to scan on startup (default: whole channel) |
| `KEEP_AFTER_START_HOURS` | How long an event stays listed after it starts (default 2) |

## Run

With Python 3.9+:

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Windows; .venv/bin/pip on Linux
.venv/Scripts/python -m toadbot
```

With Docker (the image holds only the code; mount the config file so it can change without a rebuild):

```bash
docker build -t toadbot .
docker run -d --name toadbot --env-file .env -v ./config.json:/app/config.json:ro --restart unless-stopped toadbot
```

Create `config.json` before starting: if it's missing, Docker mounts an empty directory in its
place and the bot exits with "Can't read /app/config.json". With Compose, the same mount is
`volumes: ["./config.json:/app/config.json:ro"]`.

## Development

### Tests

```bash
.venv/Scripts/pip install -r requirements-dev.txt   # Windows; .venv/bin/pip on Linux
.venv/Scripts/python -m pytest
```

### Code layout

Everything is in the `toadbot/` package; run it with `python -m toadbot`. Each feature has its own
module and its own test file; `bot.py` only builds the features and routes Discord events to them.

| Feature | Module | Tests |
|---|---|---|
| Event list | `events.py` (reading a post into an entry, rendering the list), `mapping.py` (one list channel and its sources: scanning, syncing, permission checks) | `test_event_list.py` |
| Event threads | `threads.py` (opening a thread on a new event post, adding the people who react) | `test_threads.py` |
| Signup reactions, `/listsignups` | `signups.py` (signup emotes, reacting, the tally) | `test_signups.py` |
| Past forwards | `forwards.py` (forwards waiting for their time, deleting them) | `test_forwards.py` |
| Past threads | `closing.py` (event posts waiting for their time, closing their threads) | `test_closing.py` |
| `/pingchosen` | `chosen.py` (who the host chose, read from the post) | `test_chosen.py` |
| `/remind`, `/remindme` | `reminders.py` (pending reminders and when they fire) | `test_reminders.py` |
| Pats | `pats.py` (answering a pat on the bot's messages) | `test_pats.py` |
| Slash commands | `commands.py` (registers the commands; each handler replies and calls its feature's module) | with the feature |
| Client | `bot.py` (builds the features, routes events, retries access) | `test_bot.py` |
| Settings | `settings.py` (`config.json` and `.env` loading) | `test_settings.py` |

`tests/conftest.py` holds the fakes the tests share (`fake_message`, `FakeThread`, `client_for`, `run_command`, ...).

### Adding a feature

1. Put its logic in a new module (or the feature's existing one), not in `bot.py`. If it needs Discord
   events, add a method on the feature and call it from the matching `on_...` handler in `bot.py`.
2. A slash command goes in `commands.py`: register it in `register()`, and keep the handler to reading
   the interaction and replying.
3. A feature that's turned on per channel gets a key in `config.json` channel entries: add it to
   `ChannelConfig` and `FEATURE_KEYS` in `settings.py` (validated in `read_channel`), build the feature in
   `ToadBot.build` from `config.channels_with(...)`, and add it to `config.example.json` and the
   [Configuration](#configuration) table. A setting for the whole bot instead goes at the top level of
   `config.json`, next to `channels`: add it to `CONFIG_KEYS`, read and validate it in `read_config_file` into
   `ConfigFile`, pass it on to `Config` in `load_config`, and add it to `config.example.json` and the second
   table there. A new permission goes in the invite URL's `permissions` number and the list after it.
4. Add `tests/test_<feature>.py`, and a section under [Features](#features) plus a row in the tables at
   the top and in [Code layout](#code-layout).
