"""Tests for event threads (threads.py). Run with: pytest"""

import asyncio
import logging
from types import SimpleNamespace as NS

import discord
from conftest import (
    CUSTOM, EVENT, HTTP_ERROR, SHIELD, VISIBLE, FakeChannel, FakeThread, client_for, edit, fake_message, lists,
    send,
)

from haskhabot.threads import AUTO_ARCHIVE_MINUTES, DEFAULT_THREAD_NAME, THREAD_NAME_LIMIT, thread_name

FORWARD = NS(type=discord.MessageReferenceType.forward, jump_url="https://discord.test/orig")


# --- naming ---

def test_thread_name_is_the_first_line_as_plain_text():
    assert thread_name(f"## **Raid** <t:1790000000:F> {CUSTOM} with <@1>\n{SHIELD} tank") == "Raid :tank: with"
    assert thread_name("<t:1790000000:F>\n<@&5>\n__Dungeon__ - ") == "Dungeon"  # skips lines with nothing to say
    assert thread_name("<t:1790000000:F>") == DEFAULT_THREAD_NAME
    long = thread_name("x" * 500)
    assert len(long) == THREAD_NAME_LIMIT and long.endswith("…")


# --- opening a thread on a new event post ---

def test_new_event_post_gets_a_thread_with_its_poster_added():
    client, _ = client_for((1, 2))
    post = fake_message(f"Raid night <t:1790000000:F>\n{SHIELD}", mid=5)
    send(client, post)
    thread, = post.threads
    assert thread.name == "Raid night" and thread.auto_archive_duration == AUTO_ARCHIVE_MINUTES
    assert thread.added == [7]
    assert post.calls == [SHIELD]  # signup reactions still added


def test_on_fill_post_gets_a_thread():
    client, _ = client_for((1, 2))
    post = fake_message("Dungeon on fill")
    send(client, post)
    assert len(post.threads) == 1


def test_chat_forwards_and_edits_get_no_thread():
    client, _ = client_for((1, 2))
    chat, forward = fake_message("hello"), fake_message(EVENT, reference=FORWARD, mid=2)
    send(client, chat)
    send(client, forward)
    assert chat.threads == [] and forward.threads == []
    assert 2 in lists(client)[2].entries  # the forward is still listed

    edited = fake_message(EVENT, mid=3)
    edit(client, edited)  # a chat message edited into an event: only new posts get threads
    assert edited.threads == []


def test_an_event_bots_post_gets_a_thread_but_nobody_is_added():
    client, _ = client_for((1, 2))
    post = fake_message(EVENT, author_bot=True)
    send(client, post)
    assert post.threads[0].added == []


def test_only_source_channels_get_threads():
    client, _ = client_for((1, 2), reaction_channels=(9,))
    post = fake_message(f"{EVENT} {SHIELD}", channel_id=9)
    send(client, post)
    assert post.threads == [] and post.calls == [SHIELD]  # a reaction-only channel: reactions, no thread


def test_a_thread_that_cant_be_opened_is_logged_and_skipped(caplog):
    client, _ = client_for((1, 2))
    post = fake_message(f"{EVENT} {SHIELD}", thread_fails=True)
    with caplog.at_level(logging.WARNING, logger="haskhabot"):
        send(client, post)
    assert "Couldn't open a thread" in caplog.text
    assert post.calls == [SHIELD] and 1 in lists(client)[2].entries  # everything else carries on


def test_without_thread_permissions_posts_are_listed_with_one_warning(caplog):
    client, channels = client_for((1, 2), threads=False)
    with caplog.at_level(logging.WARNING, logger="haskhabot"):
        for mid in (1, 2):
            send(client, fake_message(EVENT, mid=mid))
    warnings = [r for r in caplog.records if "Create Public Threads" in r.getMessage()]
    assert len(warnings) == 1 and set(lists(client)[2].entries) == {1, 2}

    channels[1] = FakeChannel("src1", **VISIBLE, create_public_threads=True, send_messages_in_threads=True)
    with caplog.at_level(logging.INFO, logger="haskhabot"):
        post = fake_message(EVENT, mid=3)
        send(client, post)
    assert "Event threads are back on" in caplog.text and len(post.threads) == 1


def test_startup_logs_where_threads_are_opened(caplog):
    client, _ = client_for((1, 2), (3, 2), (1, 4))
    client.mappings = []  # no rescans: just the log
    with caplog.at_level(logging.INFO, logger="haskhabot"):
        asyncio.run(client.on_ready())
    assert "Opening event threads in: #src1, #src3" in caplog.text


# --- adding whoever reacts ---

def react(client, post_id=5, user_id=8, bot=False, channel_id=1):
    payload = NS(channel_id=channel_id, message_id=post_id, user_id=user_id, member=NS(id=user_id, bot=bot))
    asyncio.run(client.on_raw_reaction_add(payload))


def listed_post_with_thread(**thread_options):
    """A client whose source 1 has listed post 5, and that post's thread (cached in the client)."""
    client, channels = client_for((1, 2))
    lists(client)[2].ingest(fake_message(EVENT, mid=5))
    channels[5] = thread = FakeThread(5, 1, **thread_options)
    return client, channels, thread


def test_reacting_to_a_listed_post_joins_its_thread():
    client, _, thread = listed_post_with_thread()
    react(client, user_id=8)
    react(client, user_id=99)  # the bot's own signup reactions
    react(client, user_id=6, bot=True)  # another bot
    assert thread.added == [8]


def test_reacting_to_a_post_that_isnt_listed_joins_nothing():
    client, channels, thread = listed_post_with_thread()
    channels[6] = other = FakeThread(6, 1)
    react(client, post_id=6)  # a thread on a chat message
    react(client, channel_id=2)  # the list channel
    assert other.added == [] and thread.added == []


def test_reacting_unarchives_an_old_thread():
    client, channels, _ = listed_post_with_thread()
    archived = FakeThread(5, 1, archived=True)
    del channels[5]  # archived threads aren't cached: fetched instead

    async def fetch_channel(channel_id):
        return archived

    client.fetch_channel = fetch_channel
    react(client)
    assert not archived.archived and archived.added == [8]


def test_reacting_to_a_listed_post_without_a_thread_does_nothing(caplog):
    client, channels, _ = listed_post_with_thread()
    del channels[5]

    async def fetch_channel(channel_id):
        raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Channel")

    client.fetch_channel = fetch_channel
    with caplog.at_level(logging.WARNING, logger="haskhabot"):
        react(client)
    assert caplog.text == ""


def test_a_failure_to_add_someone_is_logged(caplog):
    client, _, thread = listed_post_with_thread()

    async def locked(user):
        raise discord.Forbidden(HTTP_ERROR, "Thread is locked")

    thread.add_user = locked
    with caplog.at_level(logging.WARNING, logger="haskhabot"):
        react(client)
    assert "Couldn't add 8 to the thread 5" in caplog.text
