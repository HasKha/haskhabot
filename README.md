# haskhabot

A Discord bot for organizing events posted in a channel. It has no database: on startup it rescans its
channels, then follows new, edited and deleted posts.

| Feature | What it does |
|---|---|
| [Event list](#event-list) | Keeps a sorted list of upcoming events (posts with a Discord timestamp) in another channel. |
| [Event threads](#event-threads) | Opens a thread on each new event post, with the poster and everyone who reacts added to it. |
| [Signup reactions](#signup-reactions) | Reacts to each new event post with the emotes in it, so people can click one to sign up for that role. |
| [`/listsignups`](#listsignups) | In an event's thread: who signed up for each role. |
| [`/pingchosen`](#pingchosen) | In an event's thread: pings the people the host chose for each role. |
| [`/remind`](#remind) | In an event's thread: does the same some minutes before the event starts. |

Setup: [create the bot in Discord](#create-the-bot-in-discord), [configure it](#configuration),
[run it](#run). Working on the code: [Development](#development).

## Features

### Event list

Watches source channels for posts containing Discord timestamps (`<t:1760000000:F>`) and keeps a sorted
list of them in a list channel: time · author · first lines · link. Events drop off the list 4 hours after
they start (configurable). Set up as many source → list channel pairs as you like, sharing sources and
lists between them (see [Configuration](#configuration)). The bot edits its own list messages in place.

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

When an event post (one with a time, or "on fill") is sent in a source channel, the bot opens a thread on it,
named after the post's first line, and adds whoever posted it. Forwards don't get a thread, nor do posts
that existed before the bot started or that only become event posts when edited. If the poster is a bot
(an event bot), the thread is opened but nobody is added. The thread archives after a week without
activity, Discord's longest.

When someone reacts to a listed post that has a thread, with any emote, the bot adds them to the thread,
whoever opened it. A thread archived for inactivity is reopened to add them. The bot's own reactions and
other bots' don't count.

This needs the **Create Public Threads** and **Send Messages in Threads** permissions in each source
channel. Without them the bot logs one warning, doesn't open threads or add anyone, and keeps everything
else working; it notices within a minute when they're granted.

### Signup reactions

When a post with a time (or "on fill") is sent in a reaction channel, the bot adds each emote in it, custom
or unicode, as a reaction, so people can click one to sign up for that role. When the post is edited,
only emotes the edit added get a reaction. Each emote is tried once per post, so an emote the bot can't
use (e.g. a custom one from another server) is skipped with one warning in the log, and a bot that keeps
editing its own post triggers nothing. Forwards never get reactions, and neither do posts that existed
before the bot started: the first edit the bot sees of such a post only records its emotes.

The reaction channels are the source channels unless `reaction_channels` in `config.json` says otherwise.
It is separate from `mappings`: list a channel there to react in it without listing its posts, or leave
a source out to list its posts without reacting (`"reaction_channels": []` turns reactions off). A list
channel can't be a reaction channel.

This needs the **Add Reactions** permission in each reaction channel. Without it the bot logs one warning,
doesn't react, and keeps the list and the commands working; it notices within a minute when the
permission is granted.

### Commands

The commands run in the thread started from an event post: a listed post, or a post the bot reacted to
in a reaction channel. Anywhere else they tell you to run them in an event's thread.

#### /listsignups

Replies with one line per signup emote: the count and who reacted. Only the bot's own emotes are listed,
and the bot itself isn't counted.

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

## Create the bot in Discord

1. Go to <https://discord.com/developers/applications> → **New Application**.
2. **Bot** tab:
   - **Reset Token** → copy it (shown once) into `.env` as `DISCORD_TOKEN`.
   - Enable **Message Content Intent** (required to read the posts).
   - Optionally turn off **Public Bot** so only you can invite it.
3. **OAuth2** tab → copy the **Client ID**, then open this URL (replace `CLIENT_ID`) and pick your server:
   `https://discord.com/oauth2/authorize?client_id=CLIENT_ID&scope=bot%20applications.commands&permissions=309237730368`
   (View Channels, Send Messages, Embed Links, Read Message History, Add Reactions, Create Public Threads,
   Send Messages in Threads.)
   Already invited the bot? Open the new URL again to re-invite it: the slash commands, the reactions and
   the threads need the extra scope and permissions. The commands register when the bot starts and should show
   up right away; if they don't, reload Discord (Ctrl+R) and check the bot's log for "Couldn't register".
4. In Discord: **User Settings → Advanced → Developer Mode** on, then right-click each channel →
   **Copy Channel ID** for each source and list channel you'll put in `config.json`.

Use a dedicated list channel where only the bot can post: deny **Send Messages** for `@everyone`
and allow it for the bot.

## Configuration

Copy `.env.example` to `.env` and fill in the token; real environment variables override it. With
Docker, pass the same file via `--env-file` or a compose `env_file:`. Copy `config.example.json` to
`config.json` (git-ignored) and list your channel pairs under `mappings`:

```json
{
  "mappings": [
    {"source": 111111111111111111, "list": 222222222222222222},
    {"source": 111111111111111111, "list": 444444444444444444},
    {"source": 333333333333333333, "list": 444444444444444444}
  ],
  "reaction_channels": [111111111111111111]
}
```

| Key | |
|---|---|
| `mappings` | Required. Each pair sends one source channel's events to one list channel ([Event list](#event-list)). |
| `reaction_channels` | Optional. Where to add [signup reactions](#signup-reactions) (default: every source channel). |

A source can feed several lists and a list can collect several sources: above, the first source's events
appear in both lists, and the second list combines both sources into one list. A channel can't be both a
source and a list. IDs are plain numbers (no quotes). Unknown keys are rejected, so a misspelled setting
stops the bot with an error instead of being ignored. After editing `config.json`, restart the bot.

The settings below apply to every pair. `.env` and relative paths, like the default `config.json`,
are looked up in the working directory: run the bot from the folder that holds them.

| Variable | |
|---|---|
| `DISCORD_TOKEN` | Bot token (required) |
| `CONFIG_FILE` | Path to the config file (default: `config.json`) |
| `PREVIEW_LINES` | Lines of each post shown in the list (default 3) |
| `HISTORY_LIMIT` | Messages to scan on startup (default: whole channel) |
| `KEEP_AFTER_START_HOURS` | How long an event stays listed after it starts (default 4) |

## Run

With Python 3.9+:

```bash
python -m venv .venv
.venv/Scripts/pip install -r requirements.txt   # Windows; .venv/bin/pip on Linux
.venv/Scripts/python -m haskhabot
```

With Docker (the image holds only the code; mount the config file so it can change without a rebuild):

```bash
docker build -t haskhabot .
docker run -d --name haskhabot --env-file .env -v ./config.json:/app/config.json:ro --restart unless-stopped haskhabot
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

Everything is in the `haskhabot/` package; run it with `python -m haskhabot`. Each feature has its own
module and its own test file; `bot.py` only builds the features and routes Discord events to them.

| Feature | Module | Tests |
|---|---|---|
| Event list | `events.py` (reading a post into an entry, rendering the list), `mapping.py` (one list channel and its sources: scanning, syncing, permission checks) | `test_event_list.py` |
| Event threads | `threads.py` (opening a thread on a new event post, adding the people who react) | `test_threads.py` |
| Signup reactions, `/listsignups` | `signups.py` (signup emotes, reacting, the tally) | `test_signups.py` |
| `/pingchosen` | `chosen.py` (who the host chose, read from the post) | `test_chosen.py` |
| `/remind` | `reminders.py` (pending reminders and when they fire) | `test_reminders.py` |
| Slash commands | `commands.py` (registers the commands; each handler replies and calls its feature's module) | with the feature |
| Client | `bot.py` (builds the features, routes events, retries access) | `test_bot.py` |
| Settings | `settings.py` (`config.json` and `.env` loading) | `test_settings.py` |

`tests/conftest.py` holds the fakes the tests share (`fake_message`, `FakeThread`, `client_for`, `run_command`, ...).

### Adding a feature

1. Put its logic in a new module (or the feature's existing one), not in `bot.py`. If it needs Discord
   events, add a method on the feature and call it from the matching `on_...` handler in `bot.py`.
2. A slash command goes in `commands.py`: register it in `register()`, and keep the handler to reading
   the interaction and replying.
3. A new `config.json` key goes in `settings.py` (`CONFIG_KEYS`, validated in `read_config_file`),
   `config.example.json` and the [Configuration](#configuration) table. A new permission goes in the
   invite URL's `permissions` number and the list after it.
4. Add `tests/test_<feature>.py`, and a section under [Features](#features) plus a row in the tables at
   the top and in [Code layout](#code-layout).
