"""Fakes shared by the tests: just enough of discord.py's objects for the code under test.

Import them with `from conftest import ...`.
"""

import asyncio
import sys
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import discord

# Make the toadbot package importable from the tests.
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from toadbot.bot import ToadBot  # noqa: E402 (needs the path above)
from toadbot.settings import DEFAULT_TIMEZONE, HOURS_DEFAULTS, ChannelConfig, Config  # noqa: E402

SHIELD = "\U0001f6e1\ufe0f"
HEART = "\U0001f49a"
CUSTOM = "<:tank:111>"
EVENT = "Raid <t:1790000000:F>"
CONFIG = Config(token="x", channels=(), keep_seconds=0)
VISIBLE = dict(view_channel=True, read_message_history=True)
THREADS = dict(create_public_threads=True, send_messages_in_threads=True)
HTTP_ERROR = NS(status=400, reason="Bad Request")
DELETED = "<the deferred reply, deleted>"  # what run_command records when a command deletes its deferred reply


class FakeChannel(discord.abc.GuildChannel, discord.abc.Messageable):
    """A guild text channel that grants exactly the given permissions to everyone."""

    def __init__(self, name, **permissions):
        self.name, self.guild = name, NS(me=object())
        self._permissions = discord.Permissions(**permissions)

    def permissions_for(self, member):
        return self._permissions


class FakeThread:
    """A thread started from post `id`; `added` records the user ids added to it.

    Opened by the bot (user id 99) unless `owner_id` says otherwise, and opened or last unarchived at
    `archive_timestamp`, by default long before any event in the tests.
    """

    def __init__(self, id, parent_id, *, archived=False, name="", auto_archive_duration=None, owner_id=99,
                 archive_timestamp=datetime(2026, 1, 1, tzinfo=timezone.utc), starter_message=None):
        self.id, self.parent_id, self.archived = id, parent_id, archived
        self.name, self.auto_archive_duration = name, auto_archive_duration
        self.owner_id, self.archive_timestamp, self.starter_message = owner_id, archive_timestamp, starter_message
        self.added = []

    async def add_user(self, user):
        if self.archived:
            raise discord.HTTPException(HTTP_ERROR, "Thread is archived")
        self.added.append(user.id)

    async def edit(self, *, archived):
        self.archived = archived
        return self


def fake_message(content, *, reference=None, reactions=(), fail=(), channel_id=1, mid=1, author_bot=False,
                 thread_fails=False):
    """Just enough of discord.Message for the features. `calls` records reactions added, `threads` threads opened."""
    calls, threads = [], []

    async def add_reaction(mark):
        if mark in fail:
            raise discord.HTTPException(HTTP_ERROR, "Unknown Emoji")
        calls.append(mark)

    async def create_thread(*, name, auto_archive_duration):
        if thread_fails:
            raise discord.HTTPException(HTTP_ERROR, "A thread has already been created for this message")
        threads.append(FakeThread(mid, channel_id, name=name, auto_archive_duration=auto_archive_duration))
        return threads[-1]

    return NS(
        id=mid, content=content, components=[], embeds=[], message_snapshots=[], reference=reference,
        created_at=datetime(2026, 10, 4, tzinfo=timezone.utc), author=NS(id=7, bot=author_bot),
        jump_url="https://discord.test/m", channel=NS(id=channel_id),
        reactions=list(reactions), add_reaction=add_reaction, calls=calls,
        create_thread=create_thread, threads=threads,
    )


def client_for(*pairs, add_reactions=True, threads=True, reaction_channels=None, thread_channels=None,
               pat_emotes=("ToadPat",), forward_channels=(), close_channels=(), manage_messages=True,
               timezone=ZoneInfo(DEFAULT_TIMEZONE)):
    """A built ToadBot for (source, list) pairs, configured as in config.json.

    Signup reactions and threads are on in `reaction_channels` and `thread_channels`, or in every source when
    those are None; past forwards are deleted in `forward_channels` and past threads closed in `close_channels`,
    after the default hours; `pat_emotes` and `timezone` are config.json's top-level keys. Every channel grants Add
    Reactions, the thread permissions and Manage Messages, or doesn't (each on its own). Returns the client and its
    channels dict, which tests can change to simulate permission changes; the client's own user id is 99.
    """
    sources = tuple(dict.fromkeys(s for s, _ in pairs))
    react_in = sources if reaction_channels is None else reaction_channels
    thread_in = sources if thread_channels is None else thread_channels
    config = Config(token="x", keep_seconds=0, pat_emotes=tuple(pat_emotes), timezone=timezone, channels=tuple(
        ChannelConfig(c, list_in=tuple(l for s, l in pairs if s == c), signup_reactions=c in react_in,
                      threads=c in thread_in,
                      delete_past_forwards=HOURS_DEFAULTS["delete_past_forwards"] if c in forward_channels else None,
                      close_past_threads=HOURS_DEFAULTS["close_past_threads"] if c in close_channels else None)
        for c in dict.fromkeys((*sources, *react_in, *thread_in, *forward_channels, *close_channels))
    ))
    permissions = {**VISIBLE, **(THREADS if threads else {}), "add_reactions": add_reactions,
                   "manage_messages": manage_messages}
    channels = {c.id: FakeChannel(f"src{c.id}" if c.list_in else f"chan{c.id}", **permissions)
                for c in config.channels}
    client = ToadBot(config)
    client.get_channel = channels.get
    client._connection.user = NS(id=99)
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
    """Run a slash command handler from toadbot.commands in `thread`, whose starter post is `post`.

    Returns what the bot replied, as (text or embed description, kwargs) pairs; (DELETED, {}) where it deleted
    its deferred reply.
    """
    replies = []

    async def reply(content=None, *, embed=None, **kwargs):
        replies.append((embed.description if embed else content, kwargs))

    async def defer(**kwargs):
        pass

    async def fetch_message(message_id):
        return post

    async def delete_original_response():
        replies.append((DELETED, {}))

    client._connection.user = NS(id=99)
    if (source := client.get_channel(thread.parent_id)) is not None:
        source.fetch_message = fetch_message
    interaction = NS(channel=thread, response=NS(send_message=reply, defer=defer), followup=NS(send=reply),
                     delete_original_response=delete_original_response)
    asyncio.run(command(client, interaction, *args))
    return replies
