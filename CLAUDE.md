# toadbot

A Discord bot (discord.py) that lists timestamped event posts, opens a thread on each, adds signup
reactions, has slash commands for an event's thread, and replies to pats on its own messages. User docs,
code layout and the checklist for adding a feature are in [README.md](README.md) (Features, Development).

## Rules for every session

- **Never write to Claude's memory directory**: nothing under `~/.claude/.../memory/`, nothing outside
  this repo. What is worth remembering goes in the same change that taught it: context and the
  non-obvious, **never what the source already says plainly**. **A detail about a function, a constant or
  a Discord quirk is a comment beside it; the README holds what people running the bot need; `docs/`
  holds processes and how-tos for working on it.** A doc covers one area a task needs; an area that
  grows gets a doc of its own rather than widening another's. Read only the docs the task needs, from
  the index below.
- **The repo is public.** No tokens, LAN addresses or Discord server and channel IDs in it: say where
  such a value lives (a file on the Pi, `.env`) instead.

## Docs

| Doc | Read when |
|---|---|
| [README.md](README.md) | what a feature does, configuration, code layout, adding a feature |
| [deploying.md](docs/deploying.md) | deploying to the Pi, reading its logs, checking a live message, a crash loop |

## Conventions

- **One feature, one module.** `bot.py` only builds features and routes Discord events to them; slash
  commands live in `commands.py` and stay thin. Tests are `tests/test_<feature>.py`, sharing fakes from
  `tests/conftest.py` (no real Discord connection in tests).
- **Python 3.9+** (the README promises it): `from __future__ import annotations` in every module, no
  `match`, no async comprehension inside another comprehension (a test checks this).
- **No database.** State is in memory and rebuilt by rescanning channels on startup; reminders are lost
  on restart. Say so in the README when a feature has state that doesn't survive a restart.
- **Never exit on a runtime problem.** A restart loop burns Discord's daily login limit: log it and keep
  going (or retry), and keep one channel's problem from affecting the others. Only bad config exits, at
  startup, with a readable message.
- **The bot pings no one by default** (`AllowedMentions.none()`); pass `AllowedMentions(users=True)` only
  on messages meant to ping.
- **Logs** go to `logging.getLogger("toadbot")`, prefixed with the channel: `"[%s] ..."`.
- **Docs are part of the change.** A user-visible change updates its README section; a new feature adds
  one (see "Adding a feature" in the README). Keep the README written for the people running the bot.

## Commands

```bash
.venv/Scripts/python -m pytest   # tests (Windows; .venv/bin/python on Linux)
.venv/Scripts/python -m toadbot   # run (needs .env and config.json)
```
