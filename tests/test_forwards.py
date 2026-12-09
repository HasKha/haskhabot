"""Tests for deleting past forwards (forwards.py). Run with: pytest"""

import asyncio
from types import SimpleNamespace as NS

import discord
from conftest import HTTP_ERROR, client_for, fake_message, send

from toadbot import forwards
from toadbot.forwards import DELETE_AFTER_SECONDS, MAX_WAIT_SECONDS, RETRY_SECONDS, delete_at

FORWARD = NS(type=discord.MessageReferenceType.forward, jump_url="https://discord.test/orig")
START = 1790000000
NOW = START + DELETE_AFTER_SECONDS + 1  # just past the time to delete an event starting at START


def forward(mid, start=START, text="Raid"):
    return fake_message(f"{text} <t:{start}:F>", reference=FORWARD, mid=mid)


def cleanup_client(monkeypatch, now=NOW, history=(), fail=(), **options):
    """A client deleting past forwards in channel 1 at time `now`; channel 1's history is `history`. Returns the
    client, its channels and the ids of the posts it deleted; deleting an id in `fail` raises that error."""
    monkeypatch.setattr(forwards.time, "time", lambda: now)
    client, channels = client_for(forward_channels=(1,), **options)
    deleted = []

    def get_partial_message(message_id):
        async def delete():
            if message_id in fail:
                raise fail[message_id]
            deleted.append(message_id)
        return NS(delete=delete)

    async def history_of(limit=None):
        for message in history:
            yield message

    channels[1].get_partial_message = get_partial_message
    channels[1].history = history_of
    return client, channels, deleted


def test_delete_at_is_half_an_hour_after_a_forwards_start():
    assert delete_at(forward(1)) == START + DELETE_AFTER_SECONDS
    assert delete_at(forward(1, text=f"Raid <t:{START + 7200}:t> to")) == START + DELETE_AFTER_SECONDS  # the earliest
    assert delete_at(fake_message(f"Raid <t:{START}:F>")) is None  # the channel's own posts are kept
    assert delete_at(fake_message("Dungeon on fill", reference=FORWARD)) is None  # no start time to count from
    assert delete_at(fake_message("look at this", reference=FORWARD)) is None  # not an event


def test_a_past_forward_is_deleted_and_the_rest_wait(monkeypatch):
    client, _, deleted = cleanup_client(monkeypatch)
    for message in (forward(10), forward(11, start=NOW), fake_message(f"Raid <t:{START}:F>", mid=12)):
        send(client, message)
    cleanup = client.forwards[1]
    assert cleanup.due == {10: START + DELETE_AFTER_SECONDS, 11: NOW + DELETE_AFTER_SECONDS}

    asyncio.run(cleanup.delete_due())
    assert deleted == [10]
    assert list(cleanup.due) == [11]
    # Wakes when the next one is due, or after the hourly safety net if that's sooner.
    assert cleanup.seconds_until_next() == min(DELETE_AFTER_SECONDS, MAX_WAIT_SECONDS)
    monkeypatch.setattr(forwards.time, "time", lambda: NOW + DELETE_AFTER_SECONDS - 60)
    assert cleanup.seconds_until_next() == 60


def test_a_new_forward_wakes_the_deleter():
    client, _ = client_for(forward_channels=(1,))
    send(client, forward(10))
    assert client.forwards[1].changed.is_set()


def test_the_startup_scan_finds_forwards_the_bot_missed(monkeypatch):
    history = [forward(10), forward(11, start=NOW), fake_message("chat", mid=12)]
    client, _, deleted = cleanup_client(monkeypatch, history=history)
    cleanup = client.forwards[1]
    asyncio.run(cleanup.rescan_logged())
    assert cleanup.scanned and set(cleanup.due) == {10, 11}
    asyncio.run(cleanup.delete_due())
    assert deleted == [10]


def test_without_permission_forwards_are_kept_until_its_granted(monkeypatch):
    client, channels, deleted = cleanup_client(monkeypatch, manage_messages=False, history=[forward(10)])
    cleanup = client.forwards[1]
    asyncio.run(cleanup.rescan_logged())
    assert not cleanup.scanned  # the access check scans once it can
    send(client, forward(11))
    asyncio.run(cleanup.delete_due())
    assert deleted == [] and list(cleanup.due) == [11]
    assert cleanup.seconds_until_next() == RETRY_SECONDS

    channels[1]._permissions.manage_messages = True
    asyncio.run(cleanup.rescan_logged())
    asyncio.run(cleanup.delete_due())
    assert sorted(deleted) == [10, 11]


def test_a_post_that_cant_be_deleted_is_dropped_not_retried(monkeypatch):
    errors = {10: discord.HTTPException(HTTP_ERROR, "nope"), 11: discord.NotFound(NS(status=404, reason=""), "")}
    client, _, deleted = cleanup_client(monkeypatch, fail=errors)
    for mid in (10, 11, 12):
        send(client, forward(mid))
    asyncio.run(client.forwards[1].delete_due())
    assert deleted == [12] and client.forwards[1].due == {}
    assert client.forwards[1].seconds_until_next() == MAX_WAIT_SECONDS


def test_a_deleted_forward_is_forgotten(monkeypatch):
    client, _, deleted = cleanup_client(monkeypatch)
    send(client, forward(10))
    asyncio.run(client.on_raw_message_delete(NS(message_id=10, channel_id=1)))
    asyncio.run(client.forwards[1].delete_due())
    assert deleted == [] and client.forwards[1].due == {}


def test_other_channels_are_left_alone():
    client, _ = client_for((2, 3), forward_channels=(1,))
    send(client, fake_message(f"Raid <t:{START}:F>", reference=FORWARD, channel_id=2, mid=10))
    assert client.forwards[1].due == {} and set(client.forwards) == {1}
