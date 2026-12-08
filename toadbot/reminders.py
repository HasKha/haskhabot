"""Reminders: ping an event's chosen people (/remind), or DM one person (/remindme), some minutes before it starts.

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

log = logging.getLogger("toadbot")


def refusal(entry: Entry | None) -> str | None:
    """Why a post can't get a reminder, or None if it can: it needs a fixed start time still in the future."""
    if entry is None or entry.on_fill:
        return "This post has no fixed start time (no timestamp, or \"on fill\"), so there's nothing to remind before."
    if entry.timestamp <= time.time():
        return "This event has already started."
    return None


def confirmation(entry: Entry, minutes: int, replaced: bool, dm: bool = False) -> str:
    """The reply to /remind or /remindme (dm) once the reminder is set."""
    fire_at = entry.timestamp - minutes * 60
    due = fire_at <= time.time()
    if dm:
        what, when = "DM you", "right away" if due else f"at <t:{fire_at}:t> (<t:{fire_at}:R>)"
    else:
        what = "ping the chosen people"
        when = "as soon as someone is chosen"
        if not due:
            when = f"at <t:{fire_at}:t> (<t:{fire_at}:R>), or {when}"
    note = f" This replaces the {minutes}-minute reminder already set." if replaced else ""
    return f"Reminder set: I'll {what} {when}.{note}"


def reminder_text(timestamp: int, rows: Rows, host: int | None = None) -> str:
    return f"⏰ Starting <t:{timestamp}:R>!\n" + chosen_text(rows, host)


def dm_text(entry: Entry, post_url: str) -> str:
    """A /remindme DM: its start from now and in the reader's own time zone, the event, and a link to the post.

    The post's first line goes in as is, not bolded: it often has markdown of its own, which wrapping would break.
    """
    return f"⏰ Starting <t:{entry.timestamp}:R> (<t:{entry.timestamp}:F>): {entry.preview}\n{post_url}"


class Reminders:
    """The pending reminders, one task each, and the edit signals that wake them."""

    def __init__(self) -> None:
        # Post id -> key -> its task (held so it isn't garbage-collected). The key is the minutes before the
        # start for a /remind, (user id, minutes) for a /remindme.
        self.pending: dict[int, dict[int | tuple[int, int], asyncio.Task]] = {}
        self.edits: dict[int, asyncio.Event] = {}  # post id -> set on its next edit, to wake its reminders
        # Post id -> who was reminded (None: the thread, else a user id) -> when, so reminders due together send once.
        self.pinged: dict[int, dict[int | None, float]] = {}
        # Post id -> the fetch of it in flight, shared by its reminders woken by the same edit: one request per
        # edit, not one per reminder.
        self.reads: dict[int, asyncio.Task] = {}

    def set(self, thread: discord.Thread, source: discord.abc.Messageable, minutes: int,
            user: discord.abc.User | None = None) -> bool:
        """Start a reminder for the post this thread was started from, in the thread, or DMed to `user`.
        Returns whether it replaced one.

        The same `minutes` set twice (by the same user, for a DM) replaces the first, which would otherwise send twice.
        """
        # ponytail: in-memory only, so a restart drops pending reminders; persist if that bites.
        key = minutes if user is None else (user.id, minutes)
        posts = self.pending.setdefault(thread.id, {})
        # A new reminder sends even if an earlier one already reminded them: that one is done, and this one was
        # asked for since (otherwise it would say it's set, then stay silent).
        self.pinged.get(thread.id, {}).pop(None if user is None else user.id, None)
        replaced = posts.pop(key, None)
        if replaced is not None:
            replaced.cancel()
        task = asyncio.create_task(self.run(thread, source, minutes, user))
        posts[key] = task
        task.add_done_callback(lambda t: self.done(thread.id, key, t))
        return replaced is not None

    def post_edited(self, post_id: int) -> None:
        """Wake the post's pending reminders so they read it again."""
        self.reads.pop(post_id, None)  # a read begun before the edit may return the old post: don't share it
        edited = self.edits.pop(post_id, None)
        if edited is not None:
            edited.set()

    def cancel(self, post_ids: set[int]) -> None:
        """Drop the reminders for these posts (deleted)."""
        for i in post_ids:
            for task in self.pending.get(i, {}).values():
                task.cancel()  # its done callback cleans up

    def done(self, post_id: int, key, task: asyncio.Task) -> None:
        posts = self.pending.get(post_id)
        if posts is not None and posts.get(key) is task:  # not a replaced one, whose successor is there now
            del posts[key]
        if not posts:
            self.pending.pop(post_id, None)
            self.edits.pop(post_id, None)
            self.pinged.pop(post_id, None)
            self.reads.pop(post_id, None)
        if not task.cancelled() and task.exception() is not None:
            log.error("Reminder for %s failed", post_id, exc_info=task.exception())

    async def run(self, thread: discord.Thread, source: discord.abc.Messageable, minutes: int,
                  user: discord.abc.User | None = None) -> None:
        """Ping the post's chosen people, or DM `user`, `minutes` before it starts.

        The post is read again whenever it's edited, so a new start time moves the reminder and picks made
        since /remind are pinged. Due with no one chosen, a /remind waits for an edit that chooses someone. It's
        dropped once the event starts or loses its start time, and ends quietly if the post or thread is deleted.
        """
        post_id = thread.id
        who = None if user is None else user.id
        said_waiting = False
        try:
            while True:
                edited = self.edits.setdefault(post_id, asyncio.Event())  # before reading: no edit slips past
                message = await self.read(source, post_id)
                entry = extract_entry(message, 1)
                now = time.time()
                if entry is None or entry.on_fill or entry.timestamp <= now:
                    log.info("[%s] Dropping the reminder for %s: the event has started or has no start time",
                             source.id, post_id)
                    return
                fire_at = entry.timestamp - minutes * 60
                if fire_at <= now:
                    pinged = self.pinged.setdefault(post_id, {})
                    if pinged.get(who, 0) >= fire_at:
                        return  # another reminder for this post already pinged them since this one came due
                    if user is not None:
                        pinged[who] = now
                        await self.send_dm(thread, source, user, dm_text(entry, message.jump_url))
                        return
                    rows = chosen_rows(message_text(message))
                    if rows:
                        pinged[who] = now  # before sending: reminders woken by this same edit skip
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

    async def read(self, source: discord.abc.Messageable, post_id: int) -> discord.Message:
        """Fetch the post, joining a fetch of it already in flight."""
        read = self.reads.get(post_id)
        if read is None:
            read = self.reads[post_id] = asyncio.create_task(source.fetch_message(post_id))
            read.add_done_callback(lambda t: self.reads.pop(post_id) if self.reads.get(post_id) is t else None)
        return await asyncio.shield(read)  # shielded: a reminder cancelled while waiting mustn't cancel the others'

    async def send_dm(self, thread: discord.Thread, source: discord.abc.Messageable, user: discord.abc.User,
                      text: str) -> None:
        """DM `text` to `user`; if their DMs are closed to the bot, ping them with it in the thread instead."""
        try:
            await user.send(text)
        except discord.Forbidden:
            log.info("[%s] Couldn't DM %s their reminder for %s: pinging them in the thread", source.id, user.id,
                     thread.id)
            await thread.send(f"<@{user.id}> I couldn't DM you this reminder (your DMs are closed to me):\n{text}",
                              allowed_mentions=discord.AllowedMentions(users=[user]))  # not names in the post's line
