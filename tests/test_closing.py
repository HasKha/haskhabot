"""Tests for closing past threads (closing.py). Run with: pytest"""

import asyncio
import logging
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import discord
from conftest import EVENT, HTTP_ERROR, FakeThread, client_for, edit, fake_message, send

from toadbot import closing
from toadbot.closing import MAX_WAIT_SECONDS, close_at
from toadbot.forwards import RETRY_LATER_SECONDS
from toadbot.settings import HOURS_DEFAULTS

FORWARD = NS(type=discord.MessageReferenceType.forward, jump_url="https://discord.test/orig")
CLOSE_AFTER_SECONDS = HOURS_DEFAULTS["close_past_threads"] * 3600
START = 1790000000
NOW = START + CLOSE_AFTER_SECONDS + 1  # just past the time to close an event starting at START


def closing_client(monkeypatch, now=NOW, **options):
    """A client with threads on and past threads closed in channel 1, at time `now`; returns it and its channels."""
    monkeypatch.setattr(closing.time, "time", lambda: now)
    return client_for(thread_channels=(1,), close_channels=(1,), **options)


def event(mid, start=START, **options):
    return fake_message(f"Raid <t:{start}:F>", mid=mid, **options)


def test_close_at_is_some_time_after_an_event_posts_start():
    def at(message):
        return close_at(message, CLOSE_AFTER_SECONDS)

    assert at(event(1)) == START + CLOSE_AFTER_SECONDS
    two_stamps = fake_message(f"Raid <t:{START + 7200}:t> to <t:{START}:t>")
    assert at(two_stamps) == START + CLOSE_AFTER_SECONDS  # the earliest
    assert at(fake_message(EVENT, reference=FORWARD)) is None  # a forward gets no thread
    assert at(fake_message("Dungeon on fill")) is None  # no start time to count from
    assert at(fake_message("hello")) is None


def test_a_past_events_thread_is_closed_and_the_rest_wait(monkeypatch):
    client, channels = closing_client(monkeypatch)
    past, future = event(10), event(11, start=NOW)
    for post in (past, future, fake_message("Dungeon on fill", mid=12)):
        send(client, post)
        channels[post.id] = post.threads[0]  # opened threads are cached
    closer = client.past_threads[1]
    assert closer.due == {10: START + CLOSE_AFTER_SECONDS, 11: NOW + CLOSE_AFTER_SECONDS}

    asyncio.run(closer.close_due())
    assert past.threads[0].archived and not future.threads[0].archived
    assert list(closer.due) == [11]
    assert closer.seconds_until_next() == min(CLOSE_AFTER_SECONDS, MAX_WAIT_SECONDS)


def test_a_new_post_wakes_the_closer():
    client, _ = client_for(close_channels=(1,))
    send(client, event(10))
    assert client.past_threads[1].changed.is_set()


def test_an_edit_moves_the_closing_time(monkeypatch):
    client, channels = closing_client(monkeypatch)
    post = event(10)
    send(client, post)
    channels[10] = thread = post.threads[0]
    edit(client, event(10, start=NOW))  # postponed
    asyncio.run(client.past_threads[1].close_due())
    assert not thread.archived and client.past_threads[1].due == {10: NOW + CLOSE_AFTER_SECONDS}
    edit(client, fake_message("Raid, date to be decided", mid=10))
    assert client.past_threads[1].due == {}


def test_an_edit_while_closing_another_thread_is_kept(monkeypatch):
    client, channels = closing_client(monkeypatch)
    closer = client.past_threads[1]
    for mid in (10, 11):
        send(client, event(mid))
    channels[10] = first = FakeThread(10, 1)
    channels[11] = postponed = FakeThread(11, 1)
    close_first = first.edit

    async def edit_while_closing(**options):
        closer.track(event(11, start=NOW))  # what an edit event does, arriving while 10 is being closed
        return await close_first(**options)

    first.edit = edit_while_closing
    asyncio.run(closer.close_due())
    assert first.archived and not postponed.archived
    assert closer.due == {11: NOW + CLOSE_AFTER_SECONDS}


def test_a_post_without_an_open_thread_closes_nothing(monkeypatch):
    client, channels = closing_client(monkeypatch, threads=False)
    send(client, event(10))  # no permission: no thread opened
    send(client, event(11))
    channels[11] = closed = FakeThread(11, 1, archived=True)
    asyncio.run(client.past_threads[1].close_due())
    assert client.past_threads[1].due == {} and closed.archived


def test_a_thread_opened_or_reopened_after_the_event_is_left_open(monkeypatch):
    client, channels = closing_client(monkeypatch)
    send(client, event(10))
    reopened = datetime.fromtimestamp(START + CLOSE_AFTER_SECONDS + 1, timezone.utc)
    channels[10] = thread = FakeThread(10, 1, archive_timestamp=reopened)
    asyncio.run(client.past_threads[1].close_due())
    assert not thread.archived and client.past_threads[1].due == {}


def test_someone_elses_thread_needs_manage_threads(monkeypatch, caplog):
    client, channels = closing_client(monkeypatch)
    for mid in (10, 11):
        send(client, event(mid))
    channels[10] = theirs = FakeThread(10, 1, owner_id=6)
    with caplog.at_level(logging.INFO, logger="toadbot"):
        asyncio.run(client.past_threads[1].close_due())
    assert not theirs.archived and "closing it needs Manage Threads" in caplog.text

    channels[1]._permissions.manage_threads = True
    send(client, event(11))
    channels[11] = also_theirs = FakeThread(11, 1, owner_id=6)
    asyncio.run(client.past_threads[1].close_due())
    assert also_theirs.archived


def test_a_thread_that_cant_be_closed_is_logged_and_dropped(monkeypatch, caplog):
    client, channels = closing_client(monkeypatch)
    send(client, event(10))
    channels[10] = thread = FakeThread(10, 1)

    async def fail(**options):
        raise discord.Forbidden(HTTP_ERROR, "Missing Access")

    thread.edit = fail
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        asyncio.run(client.past_threads[1].close_due())
    assert "Couldn't close the thread 10" in caplog.text and client.past_threads[1].due == {}


def test_a_server_error_is_retried_later(monkeypatch):
    client, channels = closing_client(monkeypatch)
    send(client, event(10))
    channels[10] = thread = FakeThread(10, 1)

    async def fail(**options):
        raise discord.DiscordServerError(NS(status=503, reason="Service Unavailable"), "")

    thread.edit = fail
    asyncio.run(client.past_threads[1].close_due())
    assert client.past_threads[1].due == {10: NOW + RETRY_LATER_SECONDS}


def test_the_startup_scan_closes_threads_whose_event_ended_meanwhile(monkeypatch):
    client, channels = closing_client(monkeypatch)
    cached, fetched, future = event(10), event(11), event(12, start=NOW)
    posts = {11: fetched, 12: future}

    async def fetch_message(message_id):
        if message_id not in posts:
            raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")
        return posts[message_id]

    channels[1].fetch_message = fetch_message
    open_threads = [FakeThread(10, 1, starter_message=cached), FakeThread(11, 1), FakeThread(12, 1),
                    FakeThread(13, 1)]  # 13: its post was deleted
    channels[1].threads = open_threads
    channels.update((t.id, t) for t in open_threads)
    asyncio.run(client.past_threads[1].rescan_logged())
    asyncio.run(client.past_threads[1].close_due())
    assert [t.archived for t in open_threads] == [True, True, False, False]


def test_a_thread_opened_or_reopened_on_an_older_post_is_followed(monkeypatch):
    client, channels = closing_client(monkeypatch)
    opened = FakeThread(10, 1, starter_message=event(10))
    channels[10] = opened
    asyncio.run(client.on_thread_create(opened))
    reopened = FakeThread(11, 1, starter_message=event(11))
    channels[11] = reopened
    asyncio.run(client.on_thread_join(reopened))  # how discord.py reports a reopened thread
    asyncio.run(client.on_thread_create(FakeThread(20, 9, starter_message=event(20))))  # not a thread channel
    assert set(client.past_threads[1].due) == {10, 11}
    asyncio.run(client.past_threads[1].close_due())
    assert opened.archived and reopened.archived
