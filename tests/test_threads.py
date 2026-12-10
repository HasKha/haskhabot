"""Tests for event threads (threads.py). Run with: pytest"""

import asyncio
import logging
from types import SimpleNamespace as NS
from zoneinfo import ZoneInfo

import discord
from conftest import (
    CUSTOM, EVENT, HTTP_ERROR, SHIELD, VISIBLE, FakeChannel, FakeThread, client_for, edit, fake_message, lists,
    send,
)

from toadbot import threads
from toadbot.settings import HOURS_DEFAULTS
from toadbot.threads import AUTO_ARCHIVE_MINUTES, DEFAULT_THREAD_NAME, THREAD_NAME_LIMIT, thread_name

FORWARD = NS(type=discord.MessageReferenceType.forward, jump_url="https://discord.test/orig")
START = 1790000000  # EVENT's start
AFTER_CLOSING = START + HOURS_DEFAULTS["close_past_threads"] * 3600 + 1  # just past when its thread is closed


# --- naming ---

PACIFIC = ZoneInfo("America/Los_Angeles")  # the default "timezone"


def name(text, zone=PACIFIC):
    return thread_name(fake_message(text), zone)  # posted 2026-10-04


def test_thread_name_is_the_first_line_as_plain_text_then_the_date():
    assert name(f"## **Raid** <t:1790000000:F> {CUSTOM} with <@1>\n{SHIELD} tank") == "Raid :tank: with | Mon Sep 21"
    assert name("<t:1790000000:F>\n<@&5>\n__Dungeon__ - ") == "Dungeon | Mon Sep 21"  # skips empty lines
    assert name("<t:1790000000:F> for 2 hours.\n\nRaid night") == "for 2 hours. | Mon Sep 21"
    assert name("<t:1790000000:F>") == f"{DEFAULT_THREAD_NAME} | Mon Sep 21"
    assert name("Raid on fill") == "Raid on fill"  # no timestamp, no date
    long = name("x" * 500 + " <t:1790000000>")
    assert len(long) == THREAD_NAME_LIMIT and long.endswith("… | Mon Sep 21")  # the title is cut, not the date


def test_thread_date_is_the_start_on_the_us_west_coast():
    # 2026-12-12 07:30 UTC is still the 11th in Pacific Standard Time (UTC-8), 08:30 UTC is the 12th.
    assert name("Raid <t:1797060600>") == "Raid | Fri Dec 11"
    assert name("Raid <t:1797064200>") == "Raid | Sat Dec 12"
    # In July it's Pacific Daylight Time (UTC-7): 06:30 UTC on the 4th is still the 3rd, 07:30 UTC is the 4th.
    assert name("Raid <t:1783146600>") == "Raid | Fri Jul 3"
    assert name("Raid <t:1783150200>") == "Raid | Sat Jul 4"
    # "<start> - <end>" goes by the start, whichever comes first in the post.
    assert name("Raid until <t:1797064200> from <t:1797060600>") == "Raid until from | Fri Dec 11"


def test_thread_date_is_the_one_the_list_shows():
    # An "on fill" post is listed as on fill unless a timestamp comes before it was posted (2026-10-04).
    assert name("Raid on fill, signups close <t:1797060600>") == "Raid on fill, signups close"
    assert name("Raid on fill, or <t:1790000000>") == "Raid on fill, or | Mon Sep 21"


def test_a_timestamp_python_cant_place_gets_no_date():
    assert name("Raid <t:999999999999>") == "Raid"  # past the year 9999, still a timestamp to Discord
    assert name("Raid <t:100000000000000000000>") == "Raid"


def test_thread_date_is_in_the_configured_timezone():
    # 2026-12-12 07:30 UTC: the 11th in California, the 12th in Rome (UTC+1) and in UTC.
    assert name("Raid <t:1797060600>", ZoneInfo("Europe/Rome")) == "Raid | Sat Dec 12"
    assert name("Raid <t:1797060600>", ZoneInfo("UTC")) == "Raid | Sat Dec 12"


# --- opening a thread on a new event post ---

def test_new_event_post_gets_a_thread_with_its_poster_added():
    client, _ = client_for((1, 2))
    post = fake_message(f"Raid night <t:1790000000:F>\n{SHIELD}", mid=5)
    send(client, post)
    thread, = post.threads
    assert thread.name == "Raid night | Mon Sep 21" and thread.auto_archive_duration == AUTO_ARCHIVE_MINUTES
    assert thread.added == [7]
    assert post.calls == [SHIELD]  # signup reactions still added


def test_the_thread_date_uses_the_configured_timezone():
    client, _ = client_for((1, 2), timezone=ZoneInfo("Europe/Rome"))
    post = fake_message("Raid night <t:1797060600:F>", mid=5)  # 2026-12-12 07:30 UTC, still the 11th in California
    send(client, post)
    thread, = post.threads
    assert thread.name == "Raid night | Sat Dec 12"


def test_a_post_with_a_far_off_timestamp_still_gets_its_thread_and_reactions():
    client, _ = client_for((1, 2))
    post = fake_message(f"Raid night <t:999999999999:F>\n{SHIELD}", mid=5)
    send(client, post)
    thread, = post.threads
    assert thread.name == "Raid night" and post.calls == [SHIELD]


def test_the_edit_from_opening_a_thread_doesnt_take_the_signup_reactions():
    """Discord sends an edit (the post's has-thread flag) while the thread is opening, before the reactions."""
    client, channels = client_for((1, 2))
    post = fake_message(f"Raid night <t:1790000000:F>\n{SHIELD}", mid=5)
    open_thread = post.create_thread

    async def fetch_message(message_id):
        return post

    async def create_thread_with_its_edit(**options):
        await client.on_raw_message_edit(NS(channel_id=1, message_id=5))
        return await open_thread(**options)

    channels[1].fetch_message = fetch_message
    post.create_thread = create_thread_with_its_edit
    send(client, post)
    assert post.calls == [SHIELD] and len(post.threads) == 1
    edit(client, post)  # a later edit doesn't react again
    assert post.calls == [SHIELD]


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


def test_a_thread_that_cant_be_opened_is_logged_and_skipped(caplog):
    client, _ = client_for((1, 2))
    post = fake_message(f"{EVENT} {SHIELD}", thread_fails=True)
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        send(client, post)
    assert "Couldn't open a thread" in caplog.text
    assert post.calls == [SHIELD] and 1 in lists(client)[2].entries  # everything else carries on


def test_without_thread_permissions_posts_are_listed_with_one_warning(caplog):
    client, channels = client_for((1, 2), threads=False)
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        for mid in (1, 2):
            send(client, fake_message(EVENT, mid=mid))
    warnings = [r for r in caplog.records if "Create Public Threads" in r.getMessage()]
    assert len(warnings) == 1 and set(lists(client)[2].entries) == {1, 2}

    channels[1] = FakeChannel("src1", **VISIBLE, create_public_threads=True, send_messages_in_threads=True)
    with caplog.at_level(logging.INFO, logger="toadbot"):
        post = fake_message(EVENT, mid=3)
        send(client, post)
    assert "Event threads are back on" in caplog.text and len(post.threads) == 1


def test_startup_logs_where_threads_are_opened(caplog):
    client, _ = client_for((1, 2), (3, 2), (1, 4))
    client.mappings = []  # no rescans: just the log
    with caplog.at_level(logging.INFO, logger="toadbot"):
        asyncio.run(client.on_ready())
    assert "Opening event threads in: #src1, #src3" in caplog.text


# --- channels whose posts aren't listed ---

def test_a_thread_channel_needn_t_be_listed():
    client, _ = client_for((1, 2), thread_channels=(1, 9))
    post = fake_message(f"{EVENT} {SHIELD}", channel_id=9)
    send(client, post)
    assert len(post.threads) == 1 and post.threads[0].added == [7]
    assert post.calls == [] and lists(client)[2].entries == {}  # threads only: no reactions, not listed


def test_a_listed_channel_can_have_threads_off():
    client, _ = client_for((1, 2), thread_channels=())
    post = fake_message(EVENT)
    send(client, post)
    assert post.threads == [] and 1 in lists(client)[2].entries


# --- adding whoever reacts ---

def react(client, post_id=5, user_id=8, bot=False, channel_id=1):
    payload = NS(channel_id=channel_id, message_id=post_id, user_id=user_id, member=NS(id=user_id, bot=bot),
                 emoji=NS(name="tank"), message_author_id=7)
    asyncio.run(client.on_raw_reaction_add(payload))


def post_with_thread(content=EVENT, channel_id=1, close=False, **thread_options):
    """A client with threads on in `channel_id` (and past threads closed if `close`), whose post 5 says `content` and
    has a thread, cached in the client.

    Returns the client, its channels, the thread, and the posts channel_id serves (delete one to simulate that).
    """
    client, channels = client_for((1, 2), thread_channels=(channel_id,), close_channels=(channel_id,) if close else ())
    posts = {5: fake_message(content, mid=5, channel_id=channel_id)}

    async def fetch_message(message_id):
        if message_id not in posts:
            raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")
        return posts[message_id]

    channels[channel_id].fetch_message = fetch_message
    channels[5] = thread = FakeThread(5, channel_id, **thread_options)
    return client, channels, thread, posts


def test_reacting_to_an_event_post_joins_its_thread():
    client, _, thread, _ = post_with_thread()
    react(client, user_id=8)
    react(client, user_id=99)  # the bot's own signup reactions
    react(client, user_id=6, bot=True)  # another bot
    assert thread.added == [8]


def test_reacting_in_a_channel_that_isnt_listed_joins_the_thread_too():
    client, _, thread, _ = post_with_thread(channel_id=9)
    react(client, channel_id=9)
    assert thread.added == [8]


def test_reacting_to_a_chat_message_or_elsewhere_joins_nothing():
    client, _, thread, posts = post_with_thread("chat with a thread someone opened")
    react(client)
    react(client, channel_id=2)  # the list channel: no threads there
    del posts[5]
    react(client)  # the post was deleted, leaving its thread
    assert thread.added == []


def test_reacting_unarchives_an_old_thread():
    client, channels, _, _ = post_with_thread()
    archived = FakeThread(5, 1, archived=True)
    del channels[5]  # archived threads aren't cached: fetched instead

    async def fetch_channel(channel_id):
        return archived

    client.fetch_channel = fetch_channel
    react(client)
    assert not archived.archived and archived.added == [8]


def test_a_post_without_a_thread_is_looked_up_once(caplog):
    client, channels, _, _ = post_with_thread()
    del channels[5]
    lookups = []

    async def fetch_channel(channel_id):
        lookups.append(channel_id)
        raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Channel")

    client.fetch_channel = fetch_channel
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        react(client)
        react(client, user_id=9)
    assert lookups == [5] and caplog.text == ""

    channels[5] = thread = FakeThread(5, 1)  # someone opens one later: it's in the cache
    react(client)
    assert thread.added == [8]


def test_a_failure_to_add_someone_is_logged(caplog):
    client, _, thread, _ = post_with_thread()

    async def locked(user):
        raise discord.Forbidden(HTTP_ERROR, "Thread is locked")

    thread.add_user = locked
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        react(client)
    assert "Couldn't add 8 to the thread 5" in caplog.text


def test_where_past_threads_are_closed_reacting_after_the_event_doesnt_reopen_it(monkeypatch):
    monkeypatch.setattr(threads.time, "time", lambda: AFTER_CLOSING)
    client, channels, open_thread, _ = post_with_thread(close=True)
    react(client)
    assert open_thread.added == [8]  # still open (someone talked in it since): joining it is harmless

    closed = FakeThread(5, 1, archived=True)
    del channels[5]

    async def fetch_channel(channel_id):
        return closed

    client.fetch_channel = fetch_channel
    react(client, user_id=9)
    assert closed.archived and closed.added == []
