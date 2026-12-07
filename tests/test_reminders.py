"""Tests for reminders (reminders.py) and /remind. Run with: pytest"""

import asyncio
from types import SimpleNamespace as NS

import discord
from conftest import HEART, SHIELD, client_for, fake_message

from haskhabot import commands, reminders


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
        self.sent, self.said = [], []

        async def fetch_message(message_id):
            if self.post is None:
                raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")
            return self.post

        async def send_to_thread(text, **kwargs):
            self.sent.append(text)

        async def defer():
            pass

        async def followup_send(text, **kwargs):
            self.said.append(text)

        self.source.fetch_message = fetch_message
        self.thread = NS(id=5, parent_id=1, send=send_to_thread)
        self.interaction = NS(channel=self.thread, response=NS(defer=defer), followup=NS(send=followup_send))

    async def remind(self, minutes):
        await commands.remind(self.client, self.interaction, minutes)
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

        async def defer():
            pass

        async def followup_send(text, **kwargs):
            said.append((text, kwargs))

        channels[1].fetch_message = fetch_message
        interaction = NS(channel=thread, response=NS(defer=defer), followup=NS(send=followup_send))

        async def go():
            await commands.remind(client, interaction, 30)
            return len(client.reminders.pending)  # a scheduled reminder is still sleeping; asyncio.run cancels it

        scheduled = asyncio.run(go())
        (text, kwargs), = said
        return text, kwargs, scheduled

    for content, expected in [
        ("Raid, no time given", "no fixed start time"),
        ("Raid on fill", "no fixed start time"),
        ("Raid <t:1000000000:F>", "already started"),  # 2001
    ]:
        text, kwargs, scheduled = run_remind(content)
        assert expected in text and kwargs == {"ephemeral": True} and scheduled == 0

    text, kwargs, scheduled = run_remind("Raid <t:4102444800:F>")
    assert "Reminder set" in text and "ephemeral" not in kwargs and scheduled == 1
