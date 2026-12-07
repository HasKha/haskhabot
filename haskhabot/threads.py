"""Event threads: a thread for each new event post in a source channel, with the people who join in added to it.

The bot opens the thread when the post is sent and adds the poster. Whoever reacts to a listed post later (to
sign up, or any other reaction) is added to its thread, whoever opened it.
"""

from __future__ import annotations

import logging
import re

import discord

from .events import TIMESTAMP_RE, extract_entry, forwarded_from, make_preview, message_text

log = logging.getLogger("haskhabot")

# Optional, in each source channel: only event threads need them.
THREAD_PERMISSIONS = ("create_public_threads", "send_messages_in_threads")
AUTO_ARCHIVE_MINUTES = 10080  # a week, Discord's longest: events are often posted days ahead
THREAD_NAME_LIMIT = 100  # Discord's limit
DEFAULT_THREAD_NAME = "Event"
CUSTOM_EMOTE_NAME_RE = re.compile(r"<a?:(\w+):\d+>")
MENTION_MARKUP_RE = re.compile(r"<(?:@[!&]?|#)\d+>")
MARKDOWN_RE = re.compile(r"[*_~`|]")
TRIM = " \t-–—·|:,"


def thread_name(text: str) -> str:
    """The thread's name: the post's first line that says something, as plain text (thread names show markup raw).

    Timestamps and mentions are dropped, custom emotes become :name:, and markdown symbols go.
    """
    for line in make_preview(text, max_lines=10, width=1000).splitlines():
        line = TIMESTAMP_RE.sub("", line)
        line = MENTION_MARKUP_RE.sub("", line)
        line = CUSTOM_EMOTE_NAME_RE.sub(r":\1:", line)
        line = " ".join(MARKDOWN_RE.sub("", line).split()).strip(TRIM)
        if line:
            return line if len(line) <= THREAD_NAME_LIMIT else line[: THREAD_NAME_LIMIT - 1] + "…"
    return DEFAULT_THREAD_NAME


def opens_thread(message: discord.Message) -> bool:
    """Whether a new post gets a thread: an event post (a timestamp or "on fill") that isn't a forward."""
    return forwarded_from(message) is None and extract_entry(message, 1) is not None


class ThreadChannel:
    """Event threads in one source channel. One per channel, however many lists it feeds."""

    def __init__(self, client: discord.Client, channel_id: int):
        self.client = client
        self.channel_id = channel_id
        self.label = str(channel_id)
        self.state = "ok"  # last known state: "ok", "no permission" or "not found"

    def where(self) -> str:
        """'#name' for logs, or the ID if the channel can't be found."""
        channel = self.client.get_channel(self.channel_id)
        return f"#{channel.name}" if isinstance(channel, discord.abc.GuildChannel) else self.label

    def check(self) -> bool:
        """Whether the bot may open threads and add people to them here; warns when that changes.

        Optional: without it the bot just doesn't open threads, and everything else keeps working. A channel
        that can't be found isn't reported here: its list already logs that.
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
            elif state == "no permission":
                log.warning("[%s] Missing Create Public Threads or Send Messages in Threads: new posts won't get "
                            "event threads until they're granted. Everything else keeps working.", self.where())
        self.state = state
        return state == "ok"

    async def open_thread(self, message: discord.Message) -> None:
        """A post was sent: open a thread on it if it's an event post, and add whoever posted it."""
        if not opens_thread(message) or not self.check():
            return
        try:
            thread = await message.create_thread(name=thread_name(message_text(message)),
                                                 auto_archive_duration=AUTO_ARCHIVE_MINUTES)
        except discord.HTTPException as e:  # e.g. someone, or another bot, opened one first
            log.warning("[%s] Couldn't open a thread on %s: %s", self.label, message.jump_url, e)
            return
        if not message.author.bot:  # an event bot's post: nobody to add
            await self.add(thread, message.author)

    async def add_to_thread(self, post_id: int, user: discord.abc.Snowflake) -> None:
        """Add `user` to the thread started from post `post_id`, if it has one."""
        if not self.check():
            return
        thread = self.client.get_channel(post_id)  # a thread started from a message shares its id
        if thread is None:  # not cached: archived, or there's no thread
            try:
                thread = await self.client.fetch_channel(post_id)
            except discord.NotFound:
                return  # the post has no thread
            except discord.HTTPException as e:
                log.warning("[%s] Couldn't look up the thread of %s: %s", self.label, post_id, e)
                return
        if getattr(thread, "parent_id", None) == self.channel_id:
            await self.add(thread, user)

    async def add(self, thread: discord.Thread, user: discord.abc.Snowflake) -> None:
        try:
            if thread.archived:  # people can't be added to an archived thread
                thread = await thread.edit(archived=False)
            await thread.add_user(user)
        except discord.HTTPException as e:  # e.g. the thread was locked
            log.warning("[%s] Couldn't add %s to the thread %s: %s", self.label, user.id, thread.id, e)
