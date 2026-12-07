"""Fakes shared by the tests: just enough of discord.py's objects for the code under test.

Import them with `from conftest import ...`.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS

import discord

# Make the haskhabot package importable from the tests.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from haskhabot.bot import HaskhaBot  # noqa: E402 (needs the path above)
from haskhabot.settings import Config, MappingConfig  # noqa: E402

SHIELD = "\U0001f6e1️"
HEART = "\U0001f49a"
CUSTOM = "<:tank:111>"
EVENT = "Raid <t:1790000000:F>"
CONFIG = Config(token="x", mappings=(), preview_lines=3, history_limit=None, keep_seconds=0)
VISIBLE = dict(view_channel=True, read_message_history=True)


class FakeChannel(discord.abc.GuildChannel, discord.abc.Messageable):
    """A guild text channel that grants exactly the given permissions to everyone."""

    def __init__(self, name, **permissions):
        self.name, self.guild = name, NS(me=object())
        self._permissions = discord.Permissions(**permissions)

    def permissions_for(self, member):
        return self._permissions


def fake_message(content, *, reference=None, reactions=(), fail=(), channel_id=1, mid=1):
    """Just enough of discord.Message for extract_entry and add_reactions; `calls` records reactions added."""
    calls = []

    async def add_reaction(mark):
        if mark in fail:
            raise discord.HTTPException(NS(status=400, reason="Bad Request"), "Unknown Emoji")
        calls.append(mark)

    return NS(
        id=mid, content=content, components=[], embeds=[], message_snapshots=[], reference=reference,
        created_at=datetime(2026, 10, 4, tzinfo=timezone.utc), author=NS(id=7, bot=False),
        jump_url="https://discord.test/m", channel=NS(id=channel_id),
        reactions=list(reactions), add_reaction=add_reaction, calls=calls,
    )


def client_for(*pairs, add_reactions=True, reaction_channels=None):
    """A built HaskhaBot for (source, list) pairs whose source channels do or don't grant Add Reactions.

    Returns the client and its channels dict, which tests can change to simulate permission changes.
    """
    channels = {s: FakeChannel(f"src{s}", **VISIBLE, add_reactions=add_reactions) for s, _ in pairs}
    for c in reaction_channels or ():
        channels.setdefault(c, FakeChannel(f"react{c}", **VISIBLE, add_reactions=add_reactions))
    config = Config(token="x", mappings=tuple(MappingConfig(s, l) for s, l in pairs), preview_lines=3,
                    history_limit=None, keep_seconds=0, reaction_channels=reaction_channels)
    client = HaskhaBot(config)
    client.get_channel = channels.get
    client.build()
    return client, channels


def lists(client):
    """list channel id -> its Mapping"""
    return {m.list_id: m for m in client.mappings}


def send(client, message):
    asyncio.run(client.on_message(message))


def edit(client, message):
    """Deliver an edit: the client fetches `message` (the new version) from its channel."""

    async def fetch_message(message_id):
        return message

    client.get_channel(message.channel.id).fetch_message = fetch_message
    asyncio.run(client.on_raw_message_edit(NS(channel_id=message.channel.id, message_id=message.id)))


def reaction(mark, user_ids, me=True):
    async def users():
        for user_id in user_ids:
            yield NS(id=user_id)

    return NS(emoji=mark, me=me, users=users)


def run_command(client, command, thread, post, *args):
    """Run a slash command handler from haskhabot.commands in `thread`, whose starter post is `post`.

    Returns what the bot replied, as (text or embed description, kwargs) pairs.
    """
    replies = []

    async def reply(content=None, *, embed=None, **kwargs):
        replies.append((embed.description if embed else content, kwargs))

    async def defer():
        pass

    async def fetch_message(message_id):
        return post

    client._connection.user = NS(id=99)
    if (source := client.get_channel(thread.parent_id)) is not None:
        source.fetch_message = fetch_message
    interaction = NS(channel=thread, response=NS(send_message=reply, defer=defer), followup=NS(send=reply))
    asyncio.run(command(client, interaction, *args))
    return replies
