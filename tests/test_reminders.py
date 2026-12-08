"""Tests for reminders (reminders.py) and /remind. Run with: pytest"""

import asyncio
from types import SimpleNamespace as NS

import discord
from conftest import HEART, SHIELD, client_for, fake_message

from toadbot import commands, reminders


START = 1_000_000  # the event's start on ReminderEnv's fake clock


class ReminderEnv:
    """A client, an event post in source channel 1 with its thread (id 5), and a fake clock, for /remind.

    Everything runs in one event loop (see `run`): reminders wait on edits, which `edit` delivers.
    """

    def __init__(self, monkeypatch, post):
        self.client, channels = client_for((1, 2))
        self.source = channels[1]
        self.source.id = 1
        self.now = START - 3600
        monkeypatch.setattr(reminders, "time", NS(time=lambda: self.now))
        self.post = fake_message(post, mid=5)
        self.sent, self.said, self.private, self.dms = [], [], [], []
        self.sent_mentions = []  # the allowed_mentions of each message sent to the thread
        self.dms_closed = False
        self.fetches = 0

        async def fetch_message(message_id):
            self.fetches += 1
            await asyncio.sleep(0)  # a request takes a while: reminders woken together join it
            if self.post is None:
                raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")
            return self.post

        async def send_to_thread(text, **kwargs):
            self.sent.append(text)
            self.sent_mentions.append(kwargs.get("allowed_mentions"))

        async def defer(**kwargs):
            pass

        async def followup_send(text, **kwargs):
            self.said.append(text)
            self.private.append(kwargs.get("ephemeral", False))

        async def send_dm(text):
            if self.dms_closed:
                raise discord.Forbidden(NS(status=403, reason="Forbidden"), "Cannot send messages to this user")
            self.dms.append(text)

        self.source.fetch_message = fetch_message
        self.thread = NS(id=5, parent_id=1, send=send_to_thread)
        self.user = NS(id=3, send=send_dm)
        self.interaction = NS(channel=self.thread, response=NS(defer=defer), followup=NS(send=followup_send),
                              user=self.user)

    async def remind(self, minutes, dm=False, user=None):
        """Run /remind, or /remindme (dm) as `user` (default: user 3)."""
        self.interaction.user = user or self.user
        await commands.remind(self.client, self.interaction, minutes, dm=dm)
        await settle()

    async def edit(self, content):
        """Edit the post to `content` (None: delete it) and deliver the edit."""
        self.post = None if content is None else fake_message(content, mid=5)
        await self.client.on_raw_message_edit(NS(channel_id=1, message_id=5))
        await settle()

    def run(self, scenario):
        asyncio.run(scenario())


async def settle():
    """Let woken reminders run until they wait again."""
    for _ in range(20):
        await asyncio.sleep(0)


def test_reminder_due_before_anyone_is_chosen_waits_for_the_post_to_be_edited(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}\n{HEART}")
    env.now = START - 60  # a 30-minute reminder is already due

    async def scenario():
        await env.remind(30)
        assert env.sent == [] and "as soon as someone is chosen" in env.said[0]
        await env.edit(f"Raid <t:{START}:F>\n{SHIELD} <@1>\n{HEART}")
        assert len(env.sent) == 1 and f"{SHIELD} <@1>" in env.sent[0] and HEART not in env.sent[0]
        assert "Host: <@7>" in env.sent[0]  # the host is pinged too
        assert env.client.reminders.pending == {} and env.client.reminders.edits == {}  # done, and cleaned up
        await env.edit(f"Raid <t:{START}:F>\n{SHIELD} <@1> <@2>")
        assert len(env.sent) == 1  # sent once

    env.run(scenario)


def test_reminders_due_together_ping_once_and_the_same_one_set_twice_is_replaced(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}")
    env.now = START - 60

    async def scenario():
        await env.remind(30)
        await env.remind(30)
        await env.remind(45)
        assert "replaces" in env.said[1] and "replaces" not in env.said[2]
        assert sorted(env.client.reminders.pending[5]) == [30, 45]
        await env.edit(f"Raid <t:{START}:F>\n{SHIELD} <@1>")
        assert len(env.sent) == 1
        assert env.client.reminders.pending == {}

    env.run(scenario)


def test_reminder_follows_the_start_time_when_the_post_is_edited(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD} <@1>")  # now is START - 1h

    async def scenario():
        await env.remind(30)
        assert env.sent == []
        # Moved an hour later, then the old reminder time passes: not due yet.
        env.now = START - 1000
        await env.edit(f"Raid <t:{START + 3600}:F>\n{SHIELD} <@1>")
        assert env.sent == [] and 30 in env.client.reminders.pending[5]
        # Moved back to 10 minutes from now: due, and the ping shows the new time.
        await env.edit(f"Raid <t:{START - 400}:F>\n{SHIELD} <@1>")
        assert len(env.sent) == 1 and f"<t:{START - 400}:R>" in env.sent[0]

    env.run(scenario)


def test_reminder_is_dropped_when_the_event_starts_loses_its_time_or_is_deleted(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}")
    env.now = START - 60

    async def scenario():
        await env.remind(30)  # due, waiting for someone to be chosen
        env.now = START + 1
        await env.edit(f"Raid <t:{START}:F>\n{SHIELD} <@1>")
        assert env.sent == [] and env.client.reminders.pending == {}  # started: too late to remind

        env.now = START - 3600
        await env.edit(f"Raid <t:{START}:F>\n{SHIELD}")
        await env.remind(30)
        await env.edit(f"Raid on fill\n{SHIELD} <@1>")
        assert env.sent == [] and env.client.reminders.pending == {}

        await env.edit(f"Raid <t:{START}:F>\n{SHIELD}")
        await env.remind(30)
        env.client.forget({5}, 1)
        await settle()
        assert env.client.reminders.pending == {} and env.client.reminders.edits == {}

        await env.remind(30)
        await env.edit(None)  # gone when the reminder reads it again: it ends without an error
        assert env.client.reminders.pending == {}

    env.run(scenario)


def test_remind_errors_without_a_start_time():
    client, channels = client_for((1, 2))
    channels[1].id = 1
    thread = NS(id=5, parent_id=1)

    def run_remind(content):
        """Run /remind on a post with this content; returns what the bot replied and how many reminders it set."""
        said = []

        async def fetch_message(message_id):
            return fake_message(content, mid=5)

        async def defer(**kwargs):
            pass

        async def followup_send(text, **kwargs):
            said.append((text, kwargs))

        async def delete_original_response():
            said.append(("deleted", {}))

        channels[1].fetch_message = fetch_message
        interaction = NS(channel=thread, response=NS(defer=defer), followup=NS(send=followup_send),
                         delete_original_response=delete_original_response)

        async def go():
            await commands.remind(client, interaction, 30)
            return len(client.reminders.pending)  # a scheduled reminder is still sleeping; asyncio.run cancels it

        scheduled = asyncio.run(go())
        *deleted, (text, kwargs) = said
        return text, kwargs, scheduled, deleted

    for content, expected in [
        ("Raid, no time given", "no fixed start time"),
        ("Raid on fill", "no fixed start time"),
        ("Raid <t:1000000000:F>", "already started"),  # 2001
    ]:
        text, kwargs, scheduled, deleted = run_remind(content)
        # The public deferred reply is deleted first, or Discord would show the error to everyone.
        assert expected in text and kwargs == {"ephemeral": True} and scheduled == 0 and deleted == [("deleted", {})]

    text, kwargs, scheduled, deleted = run_remind("Raid <t:4102444800:F>")
    assert "Reminder set" in text and not kwargs.get("ephemeral") and scheduled == 1 and deleted == []


def test_remindme_dms_a_link_to_the_post_and_its_start_without_anyone_chosen(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}")  # now is START - 1h, no one chosen

    async def scenario():
        await env.remind(30, dm=True)
        await env.remind(30)  # a /remind on the same post and minutes is a separate reminder
        assert "DM you at" in env.said[0] and "ping the chosen" in env.said[1]
        assert env.private == [True, False]  # only the one who ran /remindme sees its reply
        assert sorted(env.client.reminders.pending[5], key=str) == [(3, 30), 30]
        # Moved to 10 minutes from now: due, so it's DMed with the new time; the /remind still waits for picks.
        await env.edit(f"Raid <t:{START - 3000}:F>\n{SHIELD}")
        assert env.sent == [] and len(env.dms) == 1
        assert f"<t:{START - 3000}:F>" in env.dms[0] and "https://discord.test/m" in env.dms[0]
        assert env.dms[0].startswith(f"⏰ Starting <t:{START - 3000}:R>") and "Raid" in env.dms[0]
        assert list(env.client.reminders.pending[5]) == [30]
        await env.edit(f"Raid <t:{START - 3000}:F>\n{SHIELD} <@1>")
        assert len(env.dms) == 1 and len(env.sent) == 1  # DMed once; the /remind pings on its own

    env.run(scenario)


def test_remindme_set_again_after_its_dm_sends_again(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}")
    env.now = START - 60

    async def scenario():
        await env.remind(30)  # waits for picks, so the post's reminders (and who got one) are kept
        await env.remind(30, dm=True)
        await env.remind(10, dm=True)  # due too, set after the first DM: said it'd DM right away, so it does
        assert "right away" in env.said[2] and len(env.dms) == 2

    env.run(scenario)


def test_reminders_woken_by_one_edit_read_the_post_once(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid <t:{START}:F>\n{SHIELD}")

    async def scenario():
        await env.remind(30)
        for user_id in (3, 4, 6):
            await env.remind(30, dm=True, user=NS(id=user_id, send=env.user.send))
        before = env.fetches
        await env.edit(f"Raid <t:{START + 600}:F>\n{SHIELD}")
        # One read for the list and reactions (bot.py), one shared by the 4 reminders (not one each).
        assert env.fetches == before + 2 and len(env.client.reminders.pending[5]) == 4
        assert env.client.reminders.reads == {}  # done reads aren't kept: the next edit fetches it fresh

    env.run(scenario)


def test_remindme_with_closed_dms_pings_them_in_the_thread(monkeypatch):
    env = ReminderEnv(monkeypatch, f"Raid with <@7> <t:{START}:F>")
    env.now = START - 60  # already due: sent right away
    env.dms_closed = True

    async def scenario():
        await env.remind(30, dm=True)
        assert "right away" in env.said[0]
        assert env.dms == [] and len(env.sent) == 1 and env.sent[0].startswith("<@3> I couldn't DM you")
        assert "<@7>" in env.sent[0] and env.sent_mentions[0].users == [env.user]  # the host isn't pinged
        assert env.client.reminders.pending == {}

    env.run(scenario)
