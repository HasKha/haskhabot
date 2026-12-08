"""Chosen people: who the host picked for each role, read from the @mentions written beside the post's emotes.

Signups (reactions) are who wants a role; the host edits the post to say who got it. Used by /pingchosen and
/remind.

/pingchosen can also give the name to squad-join: GW2's `/sqjoin <character or account name>` chat command, put in a
code block for the chosen to copy.
"""

from __future__ import annotations

import re
from typing import Sequence

import discord

from .signups import find_emotes

MENTION_RE = re.compile(r"<@!?(\d+)>")  # a user mention; role mentions (<@&id>) don't match

Rows = Sequence[tuple[str, Sequence[int]]]  # (emote, user ids), one per role


def chosen_rows(text: str) -> list[tuple[str, list[int]]]:
    """(emote, user ids) for each line of a post with an emote and @mentions: the people the host picked per role.

    The host edits the post so a line like '<emote> @a @b' lists who got that role. A line with an emote and
    nobody beside it is a role still open. A line with several emotes counts under its first. Someone mentioned
    on a line without an emote has no role (they're mentioned for another reason, e.g. the host), so they
    aren't chosen.
    """
    rows = []
    for line in text.splitlines():
        emotes = find_emotes(line)
        users = list(dict.fromkeys(int(i) for i in MENTION_RE.findall(line)))
        if emotes and users:
            rows.append((emotes[0], users))
    return rows


def host_id(message: discord.Message) -> int | None:
    """Who to ping as the event's host along with the chosen: the post's author, unless it's a bot (event bots)."""
    return None if message.author.bot else message.author.id


def squad_join_text(name: str) -> str:
    """A code block with '/sqjoin <name>' to copy into GW2's chat.

    Backticks and line breaks are dropped (no GW2 name has them), so the name can't close the block early.
    """
    name = " ".join(name.replace("`", "").split())
    return f"```\n/sqjoin {name}\n```"


def chosen_text(rows: Rows, host: int | None = None) -> str:
    """One line per role: '<emote> <@a> <@b>', then the host's line if there is one."""
    lines = [f"{mark} " + " ".join(f"<@{u}>" for u in users) for mark, users in rows]
    if host is not None:
        lines.append(f"Host: <@{host}>")
    return "\n".join(lines)
