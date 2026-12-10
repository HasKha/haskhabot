"""Past forwards: in a channel with "delete_past_forwards" on, a forwarded event post is deleted some hours (the
key's value, 2 by default) after the event starts, so the channel keeps only the forwards still worth reading. Two
hours is when the event list drops events by default (KEEP_AFTER_START_HOURS), so a forward doesn't leave the list
sooner than the channel's own posts.

Only forwards with a fixed start time: an "on fill" forward has none to count from, and the channel's own event
posts (with their threads and signups) are left alone. A forward is a frozen copy nobody can edit, so the start
time read when it arrives holds: edits needn't be followed.
"""

from __future__ import annotations

import asyncio
import logging
import time

import aiohttp
import discord

from .events import extract_entry, forwarded_from

log = logging.getLogger("toadbot")

# Read Message History for the startup scan, Manage Messages to delete other people's posts.
DELETE_PERMISSIONS = ("view_channel", "read_message_history", "manage_messages")
RETRY_SECONDS = 60  # while the bot can't delete here, how often it looks again
# After a Discord server error (5xx) or a network error, both of which discord.py has already retried a few
# times, when to try that post again.
RETRY_LATER_SECONDS = 300
# What a delete fails with when the trouble is Discord's or the network's, not the post's. A dropped connection is
# an aiohttp.ClientError but not always an OSError (ServerDisconnectedError), a slow one an asyncio.TimeoutError.
TRANSIENT_ERRORS = (discord.DiscordServerError, aiohttp.ClientError, OSError, asyncio.TimeoutError)
MAX_WAIT_SECONDS = 3600  # look at least hourly, as a safety net


def delete_at(message: discord.Message, after_seconds: float) -> float | None:
    """When to delete a post: `after_seconds` after its start if it's a forward of an event with a fixed start, else
    None."""
    if forwarded_from(message) is None:
        return None
    entry = extract_entry(message, 1)
    if entry is None or entry.on_fill:
        return None
    return entry.timestamp + after_seconds


class ForwardCleanup:
    """Deleting past forwards in one channel: the forwards waiting for their time, and the task that deletes them."""

    def __init__(self, client: discord.Client, channel_id: int, after_hours: float, history_limit: int | None = None):
        self.client = client
        self.channel_id = channel_id
        self.after_hours = after_hours  # after the event starts
        self.history_limit = history_limit
        self.label = str(channel_id)
        self.state = "ok"  # last known state: "ok", "no permission" or "not found"
        self.scanned = False  # the startup scan has run (it waits for the permissions)
        self.due: dict[int, float] = {}  # forwarded post id -> when to delete it
        self.changed = asyncio.Event()  # a forward was added: wakes run(), in case it's due sooner

    def where(self) -> str:
        """'#name' for logs, or the ID if the channel can't be found."""
        channel = self.client.get_channel(self.channel_id)
        return f"#{channel.name}" if isinstance(channel, discord.abc.GuildChannel) else self.label

    def check(self) -> bool:
        """Whether the bot may read and delete posts in this channel; warns when that changes.

        Optional: without it forwards just stay, and everything else keeps working.
        """
        channel = self.client.get_channel(self.channel_id)
        if not isinstance(channel, discord.abc.GuildChannel) or not isinstance(channel, discord.abc.Messageable):
            state = "not found"
        elif all(getattr(channel.permissions_for(channel.guild.me), name) for name in DELETE_PERMISSIONS):
            state = "ok"
        else:
            state = "no permission"
        if state != "ok":
            # Without View Channel or Read Message History the bot misses the forwards posted meanwhile: scan
            # again once it's back (watch_access() rescans while this is False).
            self.scanned = False
        if state != self.state:
            if state == "ok":
                log.info("[%s] Deleting past forwards is back on", self.where())
            elif state == "not found":
                log.warning("[%s] Channel not found (wrong ID in config.json, or the bot isn't in that server): "
                            "past forwards there won't be deleted. Everything else keeps working.", self.label)
            else:
                log.warning("[%s] Missing Manage Messages or Read Message History: past forwards won't be deleted "
                            "until they're granted. Everything else keeps working.", self.where())
        self.state = state
        return state == "ok"

    def track(self, message: discord.Message) -> bool:
        """Remember the post if it's a forward to delete some day. Returns whether it is."""
        at = delete_at(message, self.after_hours * 3600)
        if at is None:
            return False
        self.due[message.id] = at
        self.changed.set()
        return True

    def forget(self, message_ids: set[int]) -> None:
        for i in message_ids:
            self.due.pop(i, None)

    async def rescan(self) -> None:
        """Find the forwards already in the channel, including any whose time passed while the bot was off."""
        if not self.check():
            return  # watch_access() calls this again until it can
        self.scanned = True  # now, not after: a long scan mustn't be started again meanwhile
        channel = self.client.get_channel(self.channel_id)
        found = 0
        async for message in channel.history(limit=self.history_limit):
            found += self.track(message)
        log.info("[%s] Found %d forwarded event posts to delete %g hours after they start", self.where(), found,
                 self.after_hours)

    async def rescan_logged(self) -> None:
        """rescan(), logging failures so they can't affect the other features."""
        try:
            await self.rescan()
        except Exception:
            self.scanned = False  # try again on the next access check
            log.exception("[%s] Scanning for forwards failed", self.label)

    def seconds_until_next(self) -> float:
        if self.state != "ok":
            return RETRY_SECONDS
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
                await self.delete_due()
            except Exception:
                log.exception("[%s] Failed to delete past forwards", self.label)

    async def delete_due(self) -> None:
        """Delete the forwards whose time has come. Without the permission they're kept for when it's back."""
        now = time.time()
        for message_id in [i for i, at in self.due.items() if at <= now]:
            if not self.check():
                return
            # Dropped before deleting, so a post that can't be deleted isn't tried again every loop: the next
            # rescan (a restart, a reconnect or access coming back) picks it up again.
            if self.due.pop(message_id, None) is None:
                continue  # deleted by someone else meanwhile
            try:
                await self.client.get_channel(self.channel_id).get_partial_message(message_id).delete()
            except discord.NotFound:
                continue
            except TRANSIENT_ERRORS as e:
                # Not the post's fault: try again later rather than keep it until a restart.
                self.due[message_id] = time.time() + RETRY_LATER_SECONDS
                log.warning("[%s] Couldn't delete the past forward %s, trying again in %d minutes: %r",
                            self.label, message_id, RETRY_LATER_SECONDS // 60, e)
                continue
            except discord.HTTPException as e:
                log.warning("[%s] Couldn't delete the past forward %s: %s", self.label, message_id, e)
                continue
            log.info("[%s] Deleted the forward %s: its event started over %g hours ago", self.where(), message_id,
                     self.after_hours)
