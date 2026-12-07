# haskhabot

A Discord bot (discord.py) that lists timestamped event posts, opens a thread on each, adds signup
reactions, and has slash commands for an event's thread. User docs, code layout and the checklist for
adding a feature are in [README.md](README.md) (Features, Development).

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
- **Logs** go to `logging.getLogger("haskhabot")`, prefixed with the channel: `"[%s] ..."`.
- **Docs are part of the change.** A user-visible change updates its README section; a new feature adds
  one (see "Adding a feature" in the README). Keep the README written for the people running the bot.

## Commands

```bash
.venv/Scripts/python -m pytest   # tests (Windows; .venv/bin/python on Linux)
.venv/Scripts/python -m haskhabot   # run (needs .env and config.json)
```
