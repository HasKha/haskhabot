"""The Discord client: builds each feature from the config and routes Discord events to them.

Features live in their own modules, most turned on per channel in config.json; this file only wires them together:
- the event list (events.py, mapping.py): event posts in source channels ("list_in"), listed in list channels;
- event threads (threads.py) on new event posts ("threads");
- signup reactions (signups.py) on new event posts ("signup_reactions");
- deleting forwarded event posts some hours after they start (forwards.py, "delete_past_forwards");
- closing the threads on event posts some hours after they start (closing.py, "close_past_threads");
- reminders (reminders.py) set with /remind and /remindme;
- pats (pats.py): a happy noise for a pat emote (:ToadPat:) on the bot's own messages, in any channel but lists;
- slash commands (commands.py).
"""

from __future__ import annotations

import asyncio
import logging

import discord
from discord import app_commands

from . import commands
from .closing import ThreadCloser
from .forwards import ForwardCleanup
from .mapping import RETRY_SECONDS, Mapping
from .pats import Pats
from .reminders import Reminders
from .settings import Config, load_config
from .signups import ReactionChannel
from .threads import ThreadChannel

log = logging.getLogger("toadbot")


class ToadBot(discord.Client):
    """Holds every feature's state, built from the config, and hands each Discord event to the features it concerns."""

    def __init__(self, config: Config):
        intents = discord.Intents.default()
        intents.message_content = True  # privileged: must also be enabled in the Developer Portal
        super().__init__(intents=intents, allowed_mentions=discord.AllowedMentions.none())
        self.config = config
        self.mappings: list[Mapping] = []
        self.by_channel: dict[int, list[Mapping]] = {}  # source and list channel ids -> the lists using them
        self.reactions: dict[int, ReactionChannel] = {}  # reaction channel id -> its signup reactions
        self.threads: dict[int, ThreadChannel] = {}  # thread channel id -> its event threads
        self.forwards: dict[int, ForwardCleanup] = {}  # channel id -> its forwards waiting to be deleted
        self.past_threads: dict[int, ThreadCloser] = {}  # channel id -> its event threads waiting to be closed
        self.reminders = Reminders()
        self.pats = Pats(self, ())  # rebuilt by build()
        self.tree = app_commands.CommandTree(self)

    def build(self) -> None:
        """One Mapping per list channel, routing by channel id, and one ThreadChannel, ReactionChannel, ForwardCleanup
        and ThreadCloser per channel with threads, signup reactions, past forwards deleted or past threads closed;
        pats everywhere but list channels."""
        lists = self.config.lists()
        self.mappings = [Mapping(self, list_id, sources, self.config) for list_id, sources in lists.items()]
        self.by_channel = {}
        for m in self.mappings:
            for channel_id in (*m.source_ids, m.list_id):
                self.by_channel.setdefault(channel_id, []).append(m)
        closing = self.config.hours("close_past_threads")
        self.threads = {i: ThreadChannel(self, i, self.config.timezone, closing.get(i))
                        for i in self.config.channels_with("threads")}
        self.reactions = {i: ReactionChannel(self, i) for i in self.config.channels_with("signup_reactions")}
        self.forwards = {i: ForwardCleanup(self, i, hours, self.config.history_limit)
                         for i, hours in self.config.hours("delete_past_forwards").items()}
        self.past_threads = {i: ThreadCloser(self, i, hours) for i, hours in closing.items()}
        self.pats = Pats(self, self.config.pat_emotes, skip_channels=[m.list_id for m in self.mappings])

    async def setup_hook(self) -> None:
        # Built here, not in __init__: asyncio.Lock/Event need the running loop on older Pythons.
        self.build()
        self.updaters = [asyncio.create_task(m.run_updater()) for m in self.mappings]
        self.deleters = [asyncio.create_task(f.run()) for f in self.forwards.values()]
        self.closers = [asyncio.create_task(t.run()) for t in self.past_threads.values()]
        self.watcher = asyncio.create_task(self.watch_access())
        commands.register(self)
        try:
            await self.tree.sync()
        except Exception:  # any failure, not just HTTP: exiting here would only restart-loop the bot
            log.exception("Couldn't register the slash commands; the list itself keeps working")

    async def on_ready(self) -> None:
        # Fires again after a full reconnect, so rescanning here also catches anything missed offline.
        log.info("Logged in as %s", self.user)
        reacting = [r.where() for r in self.reactions.values() if r.check()]  # check() warns about the rest
        log.info("Adding signup reactions in: %s", ", ".join(reacting) or "no channels")
        threading = [t.where() for t in self.threads.values() if t.check()]  # check() warns about the rest
        log.info("Opening event threads in: %s", ", ".join(threading) or "no channels")
        deleting = [f.where() for f in self.forwards.values()]  # rescan_logged() below warns if it can't
        log.info("Deleting past forwards in: %s", ", ".join(deleting) or "no channels")
        closing = [t.where() for t in self.past_threads.values()]
        log.info("Closing past threads in: %s", ", ".join(closing) or "no channels")
        # Concurrently, so a big channel's history scan doesn't delay the other lists.
        await asyncio.gather(*(m.rescan_logged() for m in self.mappings),
                             *(f.rescan_logged() for f in self.forwards.values()),
                             *(t.rescan_logged() for t in self.past_threads.values()))

    async def watch_access(self) -> None:
        # Stay connected and retry rather than exiting: a restart loop would burn through Discord's
        # login limit. Polling also picks up permission changes, which the bot gets no event for:
        # losing access (e.g. a channel re-synced with its category) stops message events silently.
        # Each list is handled on its own, so one with a problem doesn't hold up the others.
        await self.wait_until_ready()
        while not self.is_closed():
            await asyncio.sleep(RETRY_SECONDS)
            for optional in (*self.reactions.values(), *self.threads.values(), *self.forwards.values()):
                optional.check()  # warns if an optional permission was removed or granted since last time
            await asyncio.gather(*(m.recheck_access() for m in self.mappings),
                                 *(f.rescan_logged() for f in self.forwards.values() if not f.scanned))

    def event_source(self, thread) -> discord.abc.Messageable | None:
        """The channel holding the event post this thread was started from, or None if it isn't one."""
        parent_id = getattr(thread, "parent_id", None)
        found = [m for m in self.by_channel.get(parent_id, []) if m.event_in_thread(thread) is not None]
        # A channel with any other feature on needn't be a source, so its posts may not be listed anywhere: there,
        # any thread counts. Usually that's one on an event post (the bot reacts to and opens threads on those
        # only), though in a channel that only deletes past forwards or closes past threads it's whatever post someone
        # opened it on.
        event_channel = found or any(parent_id in d
                                     for d in (self.reactions, self.threads, self.forwards, self.past_threads))
        return self.get_channel(parent_id) if event_channel else None

    async def on_message(self, message: discord.Message) -> None:
        channel_id = message.channel.id
        for mapping in self.by_channel.get(channel_id, []):
            mapping.on_message(message)
        if channel_id in self.forwards:
            self.forwards[channel_id].track(message)
        if channel_id in self.past_threads:
            self.past_threads[channel_id].track(message)  # whoever opens its thread, close it once the event is over
        reactions = self.reactions.get(channel_id)
        # Claimed before any await: opening the thread sends an edit event, which would otherwise take them.
        emotes = reactions.claim(message) if reactions else []
        if channel_id in self.threads:  # before reacting, so people who react right away have a thread to join
            await self.threads[channel_id].open_thread(message)
        if reactions:
            await reactions.react(message, emotes)

    async def on_raw_message_edit(self, payload: discord.RawMessageUpdateEvent) -> None:
        self.reminders.post_edited(payload.message_id)
        channel_id = payload.channel_id
        # Watched as a source and reacted in are independent; list channels hold our own posts and are neither.
        watching = [m for m in self.by_channel.get(channel_id, []) if channel_id in m.source_ids]
        reactions = self.reactions.get(channel_id)
        closer = self.past_threads.get(channel_id)  # its start time may have moved
        if not watching and reactions is None and closer is None:
            return
        channel = self.get_channel(channel_id)
        if channel is None:
            return
        try:
            message = await channel.fetch_message(payload.message_id)  # once, for every list using this source
        except (discord.NotFound, discord.Forbidden):
            return
        for mapping in watching:
            mapping.on_message(message)
        if closer is not None:
            closer.track(message)
        if reactions is not None:
            await reactions.add_reactions(message, edited=True)  # only emotes the edit added

    async def on_raw_reaction_add(self, payload: discord.RawReactionActionEvent) -> None:
        """Someone reacted: answer a pat on the bot's message, and add them to the post's thread if it's an event
        post that has one."""
        if payload.user_id == self.user.id or (payload.member and payload.member.bot):
            return  # the bot's own signup reactions, and other bots, join nothing and get no answer
        await self.pats.on_reaction(payload)
        threads = self.threads.get(payload.channel_id)
        if threads is not None:
            await threads.add_reactor(payload.message_id, discord.Object(payload.user_id))

    async def on_thread_create(self, thread: discord.Thread) -> None:
        closer = self.past_threads.get(thread.parent_id)
        if closer is not None:
            await closer.follow(thread)

    async def on_thread_join(self, thread: discord.Thread) -> None:
        # discord.py drops archived threads from its cache, so one reopened (by a message, or the bot adding someone)
        # comes as a thread it didn't know: a join, not an update.
        await self.on_thread_create(thread)

    async def on_raw_message_delete(self, payload: discord.RawMessageDeleteEvent) -> None:
        self.forget({payload.message_id}, payload.channel_id)

    async def on_raw_bulk_message_delete(self, payload: discord.RawBulkMessageDeleteEvent) -> None:
        self.forget(set(payload.message_ids), payload.channel_id)

    def forget(self, message_ids: set[int], channel_id: int) -> None:
        self.reminders.cancel(message_ids)
        for mapping in self.by_channel.get(channel_id, []):
            mapping.forget(message_ids, channel_id)
        if channel_id in self.reactions:
            self.reactions[channel_id].forget(message_ids)
        if channel_id in self.forwards:
            self.forwards[channel_id].forget(message_ids)

    async def on_guild_emojis_update(self, guild: discord.Guild, before, after) -> None:
        for mapping in self.mappings:
            if mapping.target is not None and guild == mapping.target.guild:
                mapping.dirty.set()


def main() -> None:
    config = load_config()
    ToadBot(config).run(config.token, root_logger=True)

