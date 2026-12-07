"""Tests for pats: a happy noise when someone reacts to the bot's message with the pat emote. Run with: pytest"""

import asyncio
import logging
from types import SimpleNamespace as NS

import discord
import pytest
from conftest import HTTP_ERROR, client_for

from haskhabot import pats
from haskhabot.bot import HaskhaBot
from haskhabot.pats import NOISES, TOAD, Pats
from haskhabot.settings import Config


class Replies:
    """Stands in for client.get_partial_messageable: records (channel id, message id, text) for each reply."""

    def __init__(self, fail=False):
        self.sent, self.fail = [], fail

    def __call__(self, channel_id):
        def get_partial_message(message_id):
            async def reply(text):
                if self.fail:
                    raise discord.Forbidden(HTTP_ERROR, "Missing Permissions")
                self.sent.append((channel_id, message_id, text))

            return NS(reply=reply)

        return NS(get_partial_message=get_partial_message)


@pytest.fixture
def clock(monkeypatch):
    """A clock for the cooldown that only moves when a test moves it."""
    now = NS(t=1000.0)
    monkeypatch.setattr(pats.time, "monotonic", lambda: now.t)
    return now


def bot_client(**options):
    """A client listing channel 1 in list channel 2 (no threads), whose replies are recorded."""
    client, _ = client_for((1, 2), threads=False, thread_channels=(), **options)
    client.get_partial_messageable = replies = Replies()
    return client, replies


def pat(client, emote="ToadPat", channel_id=1, message_id=5, user_id=8, author_id=99, bot=False):
    payload = NS(channel_id=channel_id, message_id=message_id, user_id=user_id, member=NS(id=user_id, bot=bot),
                 emoji=NS(name=emote), message_author_id=author_id)
    asyncio.run(client.on_raw_reaction_add(payload))


def test_patting_the_bots_message_gets_a_happy_noise(clock):
    client, replies = bot_client()
    pat(client)
    [(channel_id, message_id, text)] = replies.sent
    assert (channel_id, message_id) == (1, 5)
    noise, toad = text.rsplit(" ", 1)
    assert noise in NOISES and toad == TOAD


def test_the_emote_name_is_matched_whatever_the_case(clock):
    client, replies = bot_client()
    pat(client, emote="toadpat")
    assert len(replies.sent) == 1


THUMBS_UP, HEART = "👍", "❤️"


@pytest.mark.parametrize("configured, reacted", [
    (":ToadPat:", "ToadPat"),
    ("<:ToadPat:123>", "ToadPat"),  # copied from Discord as \:ToadPat:
    (":thumbsup:", THUMBS_UP),  # a shortcode, as typed in Discord
    ("thumbsup", THUMBS_UP),
    (THUMBS_UP, THUMBS_UP),
    (THUMBS_UP, THUMBS_UP + "🏽"),  # with a skin tone
    (":heart:", HEART),
    (":heart:", "❤"),  # without the emoji-style selector
])
def test_configured_emotes_match_their_reactions(configured, reacted):
    assert Pats(None, ["Other", configured]).is_pat(NS(emoji=NS(name=reacted)))


@pytest.mark.parametrize("configured, reacted", [
    (":thumbsup:", "👎"),  # thumbs down
    ("ToadPat", "ToadPats"),
])
def test_other_emotes_dont_match(configured, reacted):
    assert not Pats(None, [configured]).is_pat(NS(emoji=NS(name=reacted)))


def test_every_listed_emote_is_a_pat(clock):
    client, _ = client_for((1, 2), threads=False, thread_channels=())
    client.config = Config(token="x", channels=client.config.channels, pat_emotes=("ToadPat", ":thumbsup:"))
    client.build()
    client.get_partial_messageable = replies = Replies()
    pat(client, emote=THUMBS_UP, channel_id=3)
    pat(client, emote="ToadPat", channel_id=4)
    assert [c for c, _, _ in replies.sent] == [3, 4]


@pytest.mark.parametrize("kwargs", [
    dict(emote="tank"),  # another emote
    dict(emote=None),  # a deleted custom emote has no name
    dict(author_id=7),  # someone else's message
    dict(user_id=99),  # the bot itself
    dict(bot=True),  # another bot
    dict(channel_id=2),  # a list channel: a reply there would be taken for a page of the list
])
def test_other_reactions_get_no_answer(clock, kwargs):
    client, replies = bot_client()
    pat(client, **kwargs)
    assert replies.sent == []


def test_one_answer_per_channel_per_cooldown(clock):
    client, replies = bot_client()
    pat(client)
    pat(client, user_id=9)  # a second pat right away
    pat(client, channel_id=3)  # another channel has its own cooldown
    clock.t += pats.COOLDOWN_SECONDS
    pat(client)
    assert [(c, m) for c, m, _ in replies.sent] == [(1, 5), (3, 5), (1, 5)]


def test_pats_are_answered_in_threads_and_unconfigured_channels(clock):
    client, replies = bot_client()
    pat(client, channel_id=123)  # e.g. a /pingchosen reply in an event thread
    assert [c for c, _, _ in replies.sent] == [123]


def test_an_empty_pat_emotes_list_turns_it_off(clock):
    client = HaskhaBot(Config(token="x", channels=(), pat_emotes=()))
    client._connection.user = NS(id=99)
    client.build()
    client.get_partial_messageable = replies = Replies()
    pat(client)
    pat(client, emote="")
    assert replies.sent == []


def test_a_reply_that_fails_is_logged(clock, caplog):
    client, _ = bot_client()
    client.get_partial_messageable = Replies(fail=True)
    with caplog.at_level(logging.WARNING, logger="haskhabot"):
        pat(client)
    assert "[1] Couldn't answer a pat on message 5" in caplog.text
