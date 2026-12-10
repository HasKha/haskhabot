"""Past threads: in a channel with "close_past_threads" on, the thread on an event post is closed (archived) some
hours (the key's value, 4 by default) after the event starts, so the channel's list of threads keeps the events still
to come.

Only event posts with a fixed start time: an "on fill" event has none to count from, and forwards are someone else's
events. A thread opened or reopened after that time (someone wants to talk about the event) is left open. The bot can
close the threads it opened (event threads, threads.py), and with Manage Threads anyone's.
"""

from __future__ import annotations

import asyncio
import logging
import time

import discord

from .events import extract_entry, forwarded_from
from .forwards import RETRY_LATER_SECONDS, TRANSIENT_ERRORS

log = logging.getLogger("toadbot")

MAX_WAIT_SECONDS = 3600  # look at least hourly, as a safety net


def close_at(message: discord.Message, after_seconds: float) -> float | None:
    """When to close the thread on a post: `after_seconds` after its start if it's an event post with a fixed start
    that isn't a forward, else None."""
    if forwarded_from(message) is not None:
        return None
    entry = extract_entry(message, 1)
    if entry is None or entry.on_fill:
        return None
    return entry.timestamp + after_seconds


class ThreadCloser:
    """Closing past threads in one channel: the event posts waiting for their time, and the task that closes their
    threads."""

    def __init__(self, client: discord.Client, channel_id: int, after_hours: float):
        self.client = client
        self.channel_id = channel_id
        self.after_hours = after_hours  # after the event starts
        self.label = str(channel_id)
        # Event post id (= its thread's id) -> when to close its thread. Posts are kept even without a thread, or
        # once deleted (the thread outlives its post): at that time, only a thread that's open is closed.
        self.due: dict[int, float] = {}
        self.changed = asyncio.Event()  # a post was added: wakes run(), in case it's due sooner

    def where(self) -> str:
        """'#name' for logs, or the ID if the channel can't be found."""
        channel = self.client.get_channel(self.channel_id)
        return f"#{channel.name}" if isinstance(channel, discord.abc.GuildChannel) else self.label

    def track(self, post: discord.Message) -> None:
        """Remember when to close the thread on this post (new or edited); forget it if it's no longer an event."""
        at = close_at(post, self.after_hours * 3600)
        if at is None:
            self.due.pop(post.id, None)
            return
        self.due[post.id] = at
        self.changed.set()

    async def starter_post(self, thread: discord.Thread) -> discord.Message | None:
        """The post a thread here was started from, or None (deleted, or a thread not started from a post)."""
        if thread.starter_message is not None:  # the client's message cache: no request
            return thread.starter_message
        try:
            return await self.client.get_channel(self.channel_id).fetch_message(thread.id)
        except discord.NotFound:
            return None
        except discord.HTTPException as e:
            log.warning("[%s] Couldn't read the post of the thread %s: %s", self.label, thread.id, e)
            return None

    async def follow(self, thread: discord.Thread) -> None:
        """A thread here became active (opened, or unarchived): close it once its event is over.

        Mostly for threads on posts from before the bot started; the ones on newer posts are already followed.
        """
        if thread.id in self.due or thread.archived:
            return
        post = await self.starter_post(thread)
        if post is not None:
            self.track(post)

    async def rescan(self) -> None:
        """Follow the threads open here, including any whose event ended while the bot was off.

        The active threads come with the guild when the bot connects, so only their posts are fetched (if not cached).
        """
        channel = self.client.get_channel(self.channel_id)
        if channel is None:
            log.warning("[%s] Channel not found (wrong ID in config.json, or the bot isn't in that server): past "
                        "threads there won't be closed. Everything else keeps working.", self.label)
            return
        for thread in list(getattr(channel, "threads", ())):  # text channels have threads, other channels don't
            await self.follow(thread)

    async def rescan_logged(self) -> None:
        """rescan(), logging failures so they can't affect the other features."""
        try:
            await self.rescan()
        except Exception:
            log.exception("[%s] Scanning for open event threads failed", self.label)

    def seconds_until_next(self) -> float:
        if not self.due:
            return MAX_WAIT_SECONDS
        return min(max(min(self.due.values()) - time.time(), 0), MAX_WAIT_SECONDS)

    async def run(self) -> None:
        await self.client.wait_until_ready()
        while not self.client.is_closed():
            try:
                await asyncio.wait_for(self.changed.wait(), timeout=self.seconds_until_next())
            except asyncio.TimeoutError:
                pass
            self.changed.clear()
            try:
                await self.close_due()
            except Exception:
                log.exception("[%s] Failed to close past event threads", self.label)

    def may_close(self, thread: discord.Thread) -> bool:
        """Whether the bot may archive this thread: one it opened, or any with Manage Threads."""
        if thread.owner_id == self.client.user.id:
            return True
        channel = self.client.get_channel(self.channel_id)
        if not isinstance(channel, discord.abc.GuildChannel):
            return False
        return channel.permissions_for(channel.guild.me).manage_threads

    async def close_due(self) -> None:
        """Close the threads whose event is over. Each is dropped once its time comes, closed or not: an edit (a new
        start time) or the thread opening again follows it again."""
        now = time.time()
        for post_id in [i for i, at in self.due.items() if at <= now]:
            # Looked up again: while an earlier thread was being closed, an edit may have moved this one's time.
            at = self.due.get(post_id)
            if at is None or at > now:
                continue
            del self.due[post_id]
            # Active threads are all cached (they come with the guild and its updates): one that isn't is closed
            # already, or there's none.
            thread = self.client.get_channel(post_id)
            if getattr(thread, "parent_id", None) != self.channel_id or thread.archived:
                continue
            if thread.archive_timestamp.timestamp() >= at:
                continue  # opened or reopened since the event ended: someone wants it open
            if not self.may_close(thread):
                log.info("[%s] Not closing the thread %s: someone else opened it, and closing it needs Manage "
                         "Threads", self.where(), post_id)
                continue
            try:
                await thread.edit(archived=True)
            except discord.NotFound:
                continue
            except TRANSIENT_ERRORS as e:
                # Not the thread's fault: try again later rather than leave it open.
                self.due[post_id] = time.time() + RETRY_LATER_SECONDS
                log.warning("[%s] Couldn't close the thread %s, trying again in %d minutes: %r", self.label, post_id,
                            RETRY_LATER_SECONDS // 60, e)
                continue
            except discord.HTTPException as e:
                log.warning("[%s] Couldn't close the thread %s: %s", self.label, post_id, e)
                continue
            log.info("[%s] Closed the thread %s: its event started over %g hours ago", self.where(), post_id,
                     self.after_hours)
