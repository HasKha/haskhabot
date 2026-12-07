"""Reminders (/remind): ping an event's chosen people some minutes before it starts.

A reminder follows its post: it reads it again on every edit, so a new start time or new picks are used. It's
sent once, and dropped once the event starts or loses its start time. In memory only: a restart drops them.
"""

from __future__ import annotations

import asyncio
import logging
import time

import discord

from .chosen import Rows, chosen_rows, chosen_text, host_id
from .events import Entry, extract_entry, message_text

log = logging.getLogger("haskhabot")


def refusal(entry: Entry | None) -> str | None:
    """Why a post can't get a reminder, or None if it can: it needs a fixed start time still in the future."""
    if entry is None or entry.on_fill:
        return "This post has no fixed start time (no timestamp, or \"on fill\"), so there's nothing to remind before."
    if entry.timestamp <= time.time():
        return "This event has already started."
    return None


def confirmation(entry: Entry, minutes: int, replaced: bool) -> str:
    """The reply to /remind once the reminder is set."""
    fire_at = entry.timestamp - minutes * 60
    when = (f"at <t:{fire_at}:t> (<t:{fire_at}:R>), or as soon as someone is chosen"
            if fire_at > time.time() else "as soon as someone is chosen")
    note = f" This replaces the {minutes}-minute reminder already set." if replaced else ""
    return f"Reminder set: I'll ping the chosen people {when}.{note}"


def reminder_text(timestamp: int, rows: Rows, host: int | None = None) -> str:
    return f"⏰ Starting <t:{timestamp}:R>!\n" + chosen_text(rows, host)


class Reminders:
    """The pending reminders, one task each, and the edit signals that wake them."""

    def __init__(self) -> None:
        # Post id -> minutes before the start -> its task (held so it isn't garbage-collected).
        self.pending: dict[int, dict[int, asyncio.Task]] = {}
        self.edits: dict[int, asyncio.Event] = {}  # post id -> set on its next edit, to wake its reminders
        self.pinged: dict[int, float] = {}  # post id -> when a reminder last pinged, so due reminders send once

    def set(self, thread: discord.Thread, source: discord.abc.Messageable, minutes: int) -> bool:
        """Start a reminder for the post this thread was started from. Returns whether it replaced one.

        The same `minutes` set twice replaces the first, which would otherwise ping twice.
        """
        # ponytail: in-memory only, so a restart drops pending reminders; persist if that bites.
        posts = self.pending.setdefault(thread.id, {})
        replaced = posts.pop(minutes, None)
        if replaced is not None:
            replaced.cancel()
        task = asyncio.create_task(self.run(thread, source, minutes))
        posts[minutes] = task
        task.add_done_callback(lambda t: self.done(thread.id, minutes, t))
        return replaced is not None

    def post_edited(self, post_id: int) -> None:
        """Wake the post's pending reminders so they read it again."""
        edited = self.edits.pop(post_id, None)
        if edited is not None:
            edited.set()

    def cancel(self, post_ids: set[int]) -> None:
        """Drop the reminders for these posts (deleted)."""
        for i in post_ids:
            for task in self.pending.get(i, {}).values():
                task.cancel()  # its done callback cleans up

    def done(self, post_id: int, minutes: int, task: asyncio.Task) -> None:
        posts = self.pending.get(post_id)
        if posts is not None and posts.get(minutes) is task:  # not a replaced one, whose successor is there now
            del posts[minutes]
        if not posts:
            self.pending.pop(post_id, None)
            self.edits.pop(post_id, None)
            self.pinged.pop(post_id, None)
        if not task.cancelled() and task.exception() is not None:
            log.error("Reminder for %s failed", post_id, exc_info=task.exception())

    async def run(self, thread: discord.Thread, source: discord.abc.Messageable, minutes: int) -> None:
        """Ping the post's chosen people `minutes` before it starts.

        The post is read again whenever it's edited, so a new start time moves the reminder and picks made
        since /remind are pinged. Due with no one chosen, it waits for an edit that chooses someone. It's
        dropped once the event starts or loses its start time, and ends quietly if the post or thread is deleted.
        """
        post_id = thread.id
        said_waiting = False
        try:
            while True:
                edited = self.edits.setdefault(post_id, asyncio.Event())  # before reading: no edit slips past
                message = await source.fetch_message(post_id)
                entry = extract_entry(message, 1)
                now = time.time()
                if entry is None or entry.on_fill or entry.timestamp <= now:
                    log.info("[%s] Dropping the reminder for %s: the event has started or has no start time",
                             source.id, post_id)
                    return
                fire_at = entry.timestamp - minutes * 60
                if fire_at <= now:
                    if self.pinged.get(post_id, 0) >= fire_at:
                        return  # another reminder for this post already pinged since this one came due
                    rows = chosen_rows(message_text(message))
                    if rows:
                        self.pinged[post_id] = now  # before sending: reminders woken by this same edit skip
                        await thread.send(reminder_text(entry.timestamp, rows, host_id(message)),
                                          allowed_mentions=discord.AllowedMentions(users=True))
                        return
                    if not said_waiting:
                        log.info("[%s] Reminder for %s is due but no one is chosen: waiting for the post to be "
                                 "edited", source.id, post_id)
                        said_waiting = True
                # Not due yet, or due with no one chosen: wait for the time (or the start, to drop it) or an edit.
                wake_at = fire_at if fire_at > now else entry.timestamp
                try:
                    await asyncio.wait_for(edited.wait(), wake_at - now)
                except asyncio.TimeoutError:
                    pass
        except discord.NotFound:
            pass  # the post or its thread was deleted
        except discord.HTTPException:
            log.exception("[%s] Couldn't send the reminder for %s", source.id, post_id)
