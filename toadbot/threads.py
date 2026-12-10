"""Event threads: a thread for each new event post in a channel with "threads" on, with the people who join in
added to it.

The bot opens the thread when the post is sent and adds the poster. Whoever reacts to an event post later (to
sign up, or any other reaction) is added to its thread, whoever opened it. The channel needn't be listed anywhere.

Where past threads are closed too (closing.py), reacting after the event doesn't reopen its closed thread.
"""

from __future__ import annotations

import collections
import datetime
import logging
import re
import time

import discord

from .closing import close_at
from .events import TIMESTAMP_RE, extract_entry, forwarded_from, make_preview, message_text

log = logging.getLogger("toadbot")

# Optional, in each thread channel: only event threads need them.
THREAD_PERMISSIONS = ("create_public_threads", "send_messages_in_threads")
AUTO_ARCHIVE_MINUTES = 10080  # a week, Discord's longest: events are often posted days ahead
THREAD_NAME_LIMIT = 100  # Discord's limit
DEFAULT_THREAD_NAME = "Event"
CUSTOM_EMOTE_NAME_RE = re.compile(r"<a?:(\w+):\d+>")
MENTION_MARKUP_RE = re.compile(r"<(?:@[!&]?|#)\d+>")
MARKDOWN_RE = re.compile(r"[*_~`|]")
TRIM = " \t-–—·|:,"
DATE_SEPARATOR = " | "
NO_THREAD_MEMORY = 1000  # posts known to have no thread, so reactions to chat messages cost one lookup each


def thread_name(message: discord.Message, zone: datetime.tzinfo) -> str:
    """The thread's name: the post's first line that says something, as plain text (thread names show markup raw),
    then the event's date, e.g. "Raid night | Fri Dec 12".

    Timestamps and mentions are dropped, custom emotes become :name:, and markdown symbols go. The date is the
    start the list shows, in `zone`: an "on fill" post, listed as such even if it has a timestamp, gets no date.
    """
    text = message_text(message)
    entry = extract_entry(message, 1)
    date = event_date(entry.timestamp, zone) if entry is not None and not entry.on_fill else None
    suffix = DATE_SEPARATOR + date if date else ""
    title = DEFAULT_THREAD_NAME
    for line in make_preview(text, max_lines=10, width=1000).splitlines():
        line = TIMESTAMP_RE.sub("", line)
        line = MENTION_MARKUP_RE.sub("", line)
        line = CUSTOM_EMOTE_NAME_RE.sub(r":\1:", line)
        line = " ".join(MARKDOWN_RE.sub("", line).split()).strip(TRIM)
        if line:
            title = line
            break
    room = THREAD_NAME_LIMIT - len(suffix)  # the date is kept whole: the title is cut to make room
    if len(title) > room:
        title = title[: room - 1] + "…"
    return title + suffix


def event_date(timestamp: int, zone: datetime.tzinfo) -> str | None:
    """'Fri Dec 12': the day in `zone`, with no zero padding. None for a timestamp Python can't place: Discord takes
    `<t:...>` far past the year 9999 (ValueError), past the platform's time_t (OverflowError), and Windows refuses
    some (OSError)."""
    try:
        when = datetime.datetime.fromtimestamp(timestamp, zone)
    except (ValueError, OverflowError, OSError):
        return None
    return f"{when:%a %b} {when.day}"


def opens_thread(message: discord.Message) -> bool:
    """Whether a new post gets a thread: an event post (a timestamp or "on fill") that isn't a forward."""
    return forwarded_from(message) is None and extract_entry(message, 1) is not None


class ThreadChannel:
    """Event threads in one channel. One per channel, however many lists it feeds."""

    def __init__(self, client: discord.Client, channel_id: int, zone: datetime.tzinfo,
                 close_after_hours: float | None = None):
        self.client = client
        self.channel_id = channel_id
        self.zone = zone  # "timezone" in config.json, for the date in thread names
        self.close_after_hours = close_after_hours  # "close_past_threads" in this channel, None when off
        self.label = str(channel_id)
        self.state = "ok"  # last known state: "ok", "no permission" or "not found"
        # Posts whose thread lookup found none, most recent last. A thread opened later is in the client's cache,
        # which is looked at first, so this never hides one.
        self.no_thread: collections.OrderedDict[int, None] = collections.OrderedDict()

    def where(self) -> str:
        """'#name' for logs, or the ID if the channel can't be found."""
        channel = self.client.get_channel(self.channel_id)
        return f"#{channel.name}" if isinstance(channel, discord.abc.GuildChannel) else self.label

    def check(self) -> bool:
        """Whether the bot may open threads and add people to them here; warns when that changes.

        Optional: without it the bot just doesn't open threads, and everything else keeps working.
        """
        channel = self.client.get_channel(self.channel_id)
        if not isinstance(channel, discord.abc.GuildChannel):
            state = "not found"
        elif all(getattr(channel.permissions_for(channel.guild.me), name) for name in THREAD_PERMISSIONS):
            state = "ok"
        else:
            state = "no permission"
        if state != self.state:
            if state == "ok":
                log.info("[%s] Event threads are back on", self.where())
            elif state == "not found":
                log.warning("[%s] Thread channel not found (wrong ID in config.json, or the bot isn't in that "
                            "server): no event threads there. Everything else keeps working.", self.label)
            else:
                log.warning("[%s] Missing Create Public Threads or Send Messages in Threads: new posts won't get "
                            "event threads until they're granted. Everything else keeps working.", self.where())
        self.state = state
        return state == "ok"

    async def open_thread(self, message: discord.Message) -> None:
        """A post was sent: open a thread on it if it's an event post, and add whoever posted it."""
        if not opens_thread(message) or not self.check():
            return
        try:
            thread = await message.create_thread(name=thread_name(message, self.zone),
                                                 auto_archive_duration=AUTO_ARCHIVE_MINUTES)
        except discord.HTTPException as e:  # e.g. someone, or another bot, opened one first
            log.warning("[%s] Couldn't open a thread on %s: %s", self.label, message.jump_url, e)
            return
        if not message.author.bot:  # an event bot's post: nobody to add
            await self.add(thread, message.author)

    async def add_reactor(self, post_id: int, user: discord.abc.Snowflake) -> None:
        """Someone reacted to post `post_id`: add them to its thread, if it's an event post with one."""
        if not self.check():
            return
        thread = self.client.get_channel(post_id)  # a thread started from a message shares its id
        if thread is None:  # not cached: archived, or there's no thread
            if post_id in self.no_thread:
                return
            try:
                thread = await self.client.fetch_channel(post_id)
            except discord.NotFound:
                self.no_thread[post_id] = None
                while len(self.no_thread) > NO_THREAD_MEMORY:
                    self.no_thread.popitem(last=False)
                return
            except discord.HTTPException as e:
                log.warning("[%s] Couldn't look up the thread of %s: %s", self.label, post_id, e)
                return
        if getattr(thread, "parent_id", None) != self.channel_id:
            return
        try:
            post = await self.client.get_channel(self.channel_id).fetch_message(post_id)
        except discord.NotFound:
            return  # the post was deleted, leaving its thread
        except discord.HTTPException as e:
            log.warning("[%s] Couldn't read %s: %s", self.label, post_id, e)
            return
        if extract_entry(post, 1) is None:  # a thread someone opened on a chat message
            return
        if thread.archived and self.close_after_hours is not None:
            at = close_at(post, self.close_after_hours * 3600)
            if at is not None and at <= time.time():
                return  # the event is over: its thread stays closed
        await self.add(thread, user)

    async def add(self, thread: discord.Thread, user: discord.abc.Snowflake) -> None:
        try:
            if thread.archived:  # people can't be added to an archived thread
                thread = await thread.edit(archived=False)
            await thread.add_user(user)
        except discord.HTTPException as e:  # e.g. the thread was locked
            log.warning("[%s] Couldn't add %s to the thread %s: %s", self.label, user.id, thread.id, e)
