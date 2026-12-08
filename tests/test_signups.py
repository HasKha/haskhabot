"""Tests for signup reactions and /listsignups (signups.py). Run with: pytest"""

import asyncio
import logging
from types import SimpleNamespace as NS

import discord
import pytest
from conftest import (
    CUSTOM, DELETED, EVENT, HEART, SHIELD, VISIBLE, FakeChannel, client_for, edit, fake_message,
    lists, reaction, run_command,
    send,
)

from toadbot import commands, signups
from toadbot.mapping import Mapping
from toadbot.settings import Config
from toadbot.signups import find_emotes, format_signups, players_line, signup_emojis, signup_rows

ANIMATED = "<a:wave:222>"
FORWARD = NS(type=discord.MessageReferenceType.forward, jump_url="https://discord.test/orig")


# --- finding emotes ---

def test_find_emotes_mixes_custom_and_unicode_in_order():
    assert find_emotes(f"{SHIELD} tank {CUSTOM} heal {HEART} {ANIMATED}") == [SHIELD, CUSTOM, HEART, ANIMATED]


def test_find_emotes_dedupes():
    assert find_emotes(f"{SHIELD} {CUSTOM} {SHIELD} {CUSTOM}") == [SHIELD, CUSTOM]


def test_find_emotes_caps_at_twenty():
    got = find_emotes(" ".join(f"<:e{i}:{i}>" for i in range(1, 30)))
    assert len(got) == 20 and got[0] == "<:e1:1>" and got[-1] == "<:e20:20>"


def test_find_emotes_compound_unicode():
    family = "\U0001f468‍\U0001f469‍\U0001f467"
    flag = "\U0001f1ef\U0001f1f5"
    thumbs = "\U0001f44d\U0001f3fd"
    keycap = "1\ufe0f\u20e3"
    assert find_emotes(f"{family} {flag} {thumbs} {keycap}") == [family, flag, thumbs, keycap]


def test_find_emotes_ignores_plain_text_symbols_and_markup():
    assert find_emotes("tank 1 vs 2 # * \xa9 ™ <@123> <@&5> <#9> <t:1790000000:F>") == []


def test_signup_emojis_for_an_event():
    assert signup_emojis(fake_message(f"{EVENT} {SHIELD} {HEART}")) == [SHIELD, HEART]


def test_signup_emojis_on_fill_counts_as_an_event():
    assert signup_emojis(fake_message(f"on fill {SHIELD}")) == [SHIELD]


def test_signup_emojis_none_without_a_timestamp():
    assert signup_emojis(fake_message(f"{SHIELD} just chatting")) == []


def test_signup_emojis_none_for_a_forward():
    assert signup_emojis(fake_message(f"{EVENT} {SHIELD}", reference=FORWARD)) == []


# --- reacting: when a post is sent, and to emotes an edit adds ---

def test_new_post_gets_its_emotes_in_order():
    client, _ = client_for((1, 2))
    message = fake_message(f"{EVENT} {SHIELD} {CUSTOM} {HEART}")
    send(client, message)
    assert message.calls == [SHIELD, CUSTOM, HEART]


def test_a_failed_reaction_is_skipped():
    client, _ = client_for((1, 2))
    message = fake_message(f"{EVENT} {SHIELD} {CUSTOM} {HEART}", fail=(CUSTOM,))
    send(client, message)
    assert message.calls == [SHIELD, HEART]


def test_only_posts_in_a_source_channel_get_reactions():
    client, _ = client_for((1, 2))
    in_list, unmapped = fake_message(f"{EVENT} {SHIELD}", channel_id=2), fake_message(f"{EVENT} {SHIELD}", channel_id=3)
    send(client, in_list)
    send(client, unmapped)
    assert in_list.calls == unmapped.calls == []


def test_forwarded_post_gets_no_reactions_but_is_listed():
    client, _ = client_for((1, 2))
    message = fake_message(f"{EVENT} {SHIELD}", reference=FORWARD)
    send(client, message)
    assert message.calls == [] and message.id in lists(client)[2].entries


def test_edit_reacts_only_with_emotes_it_added():
    client, _ = client_for((1, 2))
    send(client, sent := fake_message(f"{EVENT} {SHIELD}", mid=5))
    edit(client, edited := fake_message(f"{EVENT} {SHIELD} {HEART}", mid=5))
    assert sent.calls == [SHIELD] and edited.calls == [HEART]
    assert 5 in lists(client)[2].entries and lists(client)[2].dirty.is_set()  # the list is updated too


def test_repeated_edits_without_new_emotes_cost_nothing():
    # e.g. an LFG bot updating its signup count on every signup
    client, _ = client_for((1, 2))
    send(client, sent := fake_message(f"{EVENT} {SHIELD} {CUSTOM}", mid=5, fail=(CUSTOM,)))  # CUSTOM unusable
    edits = [fake_message(f"{EVENT} {SHIELD} {CUSTOM} ({n} signed up)", mid=5, fail=(CUSTOM,)) for n in range(5)]
    for e in edits:
        edit(client, e)
    assert sent.calls == [SHIELD]
    assert all(e.calls == [] for e in edits)  # the failed one isn't retried either


def test_renamed_custom_emote_and_variation_selector_are_the_same_emote():
    client, _ = client_for((1, 2))
    send(client, fake_message(f"{EVENT} <:tank:111> \u2694\ufe0f", mid=5))
    edit(client, edited := fake_message(f"{EVENT} <:tank_new:111> \u2694", mid=5))  # renamed, selector dropped
    assert edited.calls == []


def test_first_edit_of_a_post_from_before_startup_only_records_it():
    client, _ = client_for((1, 2))
    edit(client, first := fake_message(f"{EVENT} {SHIELD}", mid=5))  # sent before the bot started
    edit(client, second := fake_message(f"{EVENT} {SHIELD} {HEART}", mid=5))
    assert first.calls == []  # existing posts never get reactions
    assert second.calls == [HEART]  # but emotes added afterwards do


def test_editing_a_chat_message_into_an_event_reacts():
    client, _ = client_for((1, 2))
    send(client, sent := fake_message(f"raid tonight? {SHIELD}", mid=5))  # no time yet: not an event
    edit(client, edited := fake_message(f"{EVENT} {SHIELD}", mid=5))
    assert sent.calls == [] and edited.calls == [SHIELD]


def test_edited_forward_gets_no_reactions():
    client, _ = client_for((1, 2))
    send(client, sent := fake_message(f"{EVENT} {SHIELD}", mid=5, reference=FORWARD))
    edit(client, edited := fake_message(f"{EVENT} {SHIELD} {HEART}", mid=5, reference=FORWARD))
    assert sent.calls == edited.calls == []


def test_deleting_a_post_forgets_its_emotes():
    client, _ = client_for((1, 2))
    send(client, fake_message(f"{EVENT} {SHIELD}", mid=5))
    asyncio.run(client.on_raw_message_delete(NS(message_id=5, channel_id=1)))
    assert 5 not in client.reactions[1].seen_emotes and 5 not in lists(client)[2].entries


def test_emote_memory_is_bounded(monkeypatch):
    monkeypatch.setattr(signups, "REACTION_MEMORY", 3)
    client, _ = client_for((1, 2))
    for mid in range(1, 6):
        send(client, fake_message(f"{EVENT} {SHIELD}", mid=mid))
    assert list(client.reactions[1].seen_emotes) == [3, 4, 5]


def test_rescan_lists_existing_posts_but_never_reacts():
    existing = fake_message(f"{EVENT} {SHIELD}", mid=5)

    async def posts(**kwargs):
        yield existing

    async def nothing(**kwargs):
        return
        yield

    source = FakeChannel("src", **VISIBLE, add_reactions=True)
    source.history = posts
    target = NS(name="list", history=nothing)
    config = Config(token="x", channels=(), keep_seconds=1e12)
    m = Mapping(NS(get_channel={1: source, 2: target}.get, user=None), 2, (1,), config)
    m.check_channels = lambda: []
    asyncio.run(m.rescan())
    assert 5 in m.entries  # still listed
    assert existing.calls == []  # startup and rescans never add reactions


# --- several lists and sources ---

def test_shared_source_post_is_listed_everywhere_and_reacted_to_once():
    client, _ = client_for((1, 2), (1, 3))
    send(client, message := fake_message(f"{EVENT} {SHIELD}", mid=5))
    assert 5 in lists(client)[2].entries and 5 in lists(client)[3].entries
    assert message.calls == [SHIELD]  # once, not once per list


def test_edit_in_a_shared_source_updates_every_list():
    client, _ = client_for((1, 2), (1, 3))
    send(client, fake_message(f"chat {SHIELD}", mid=5))  # not an event yet
    edit(client, edited := fake_message(f"{EVENT} {SHIELD}", mid=5))
    assert 5 in lists(client)[2].entries and 5 in lists(client)[3].entries
    assert edited.calls == [SHIELD]


def test_missing_add_reactions_in_one_source_only_affects_that_source():
    client, channels = client_for((1, 3), (4, 3))
    channels[4] = FakeChannel("src4", **VISIBLE, add_reactions=False)
    send(client, a := fake_message(f"{EVENT} {SHIELD}", mid=5, channel_id=1))
    send(client, b := fake_message(f"{EVENT} {HEART}", mid=6, channel_id=4))
    assert a.calls == [SHIELD] and b.calls == []
    assert {5, 6} <= lists(client)[3].entries.keys()  # both still listed


# --- reaction channels are independent of watched sources ---

def test_reaction_channels_can_exclude_a_watched_source():
    client, _ = client_for((1, 2), reaction_channels=())
    send(client, message := fake_message(f"{EVENT} {SHIELD}", mid=5))
    assert message.calls == [] and 5 in lists(client)[2].entries  # listed, not reacted to
    edit(client, edited := fake_message(f"{EVENT} {SHIELD} {HEART}", mid=5))
    assert edited.calls == [] and lists(client)[2].entries[5].message_id == 5


def test_reaction_channels_can_include_an_unwatched_channel():
    client, _ = client_for((1, 2), reaction_channels=(9,))
    send(client, other := fake_message(f"{EVENT} {SHIELD}", channel_id=9))
    send(client, watched := fake_message(f"{EVENT} {SHIELD}", channel_id=1, mid=2))
    assert other.calls == [SHIELD] and watched.calls == []
    assert other.threads == []  # reactions only: no thread either
    assert lists(client)[2].entries.keys() == {2}  # channel 9's post isn't listed
    edit(client, edited := fake_message(f"{EVENT} {SHIELD} {HEART}", channel_id=9))
    assert edited.calls == [HEART]


@pytest.mark.parametrize("reaction_channels, logged", [((1, 9), "#src1, #chan9"), ((), "no channels")])
def test_startup_logs_where_reactions_are_added(caplog, reaction_channels, logged):
    client, _ = client_for((1, 2), reaction_channels=reaction_channels)
    client.mappings = []  # nothing to rescan
    with caplog.at_level(logging.INFO, logger="toadbot"):
        asyncio.run(client.on_ready())
    assert f"Adding signup reactions in: {logged}" in caplog.text


# --- the optional Add Reactions permission ---

def test_without_add_reactions_the_post_is_listed_with_one_warning(caplog):
    client, _ = client_for((1, 2), add_reactions=False)
    first, second = fake_message(f"{EVENT} {SHIELD}", mid=5), fake_message(f"{EVENT} {HEART}", mid=6)
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        send(client, first)
        send(client, second)
    assert first.calls == second.calls == []  # no doomed API calls
    assert {5, 6} <= lists(client)[2].entries.keys() and lists(client)[2].dirty.is_set()  # the list still updates
    warnings = [r for r in caplog.records if "Add Reactions" in r.getMessage()]
    assert len(warnings) == 1  # warned once, not per post or per emote


def test_regaining_add_reactions_is_logged_and_reacting_resumes(caplog):
    client, channels = client_for((1, 2), add_reactions=False)
    assert client.reactions[1].check() is False
    channels[1] = FakeChannel("src1", **VISIBLE, add_reactions=True)
    with caplog.at_level(logging.INFO, logger="toadbot"):
        assert client.reactions[1].check() is True
    assert any("back on" in r.getMessage() for r in caplog.records)
    send(client, message := fake_message(f"{EVENT} {SHIELD}"))
    assert message.calls == [SHIELD]


def test_check_warns_when_add_reactions_is_removed(caplog):
    client, channels = client_for((1, 2))
    assert client.reactions[1].check() is True
    channels[1] = FakeChannel("src1", **VISIBLE, add_reactions=False)
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        assert client.reactions[1].check() is False
    assert any("Missing Add Reactions" in r.getMessage() for r in caplog.records)


def test_a_reaction_channel_that_isnt_found_says_so(caplog):
    client, channels = client_for((1, 2), reaction_channels=(404,))
    del channels[404]  # a wrong ID: get_channel finds nothing
    with caplog.at_level(logging.WARNING, logger="toadbot"):
        assert client.reactions[404].check() is False
        assert client.reactions[404].check() is False
    messages = [r.getMessage() for r in caplog.records]
    assert len(messages) == 1 and "[404] Reaction channel not found" in messages[0]  # once, not per check
    assert "Add Reactions" not in messages[0]


def test_startup_log_leaves_out_channels_that_cant_react(caplog):
    client, channels = client_for((1, 2), (3, 4), reaction_channels=(1, 3))
    channels[3] = FakeChannel("src3", **VISIBLE, add_reactions=False)
    client.mappings = []  # nothing to rescan
    with caplog.at_level(logging.INFO, logger="toadbot"):
        asyncio.run(client.on_ready())
    assert "Adding signup reactions in: #src1\n" in caplog.text + "\n"
    assert "[#src3] Missing Add Reactions" in caplog.text

# --- /listsignups ---

def test_format_signups_lists_count_and_mentions():
    assert format_signups([(SHIELD, [1, 2, 3])]) == f"{SHIELD} **3**: <@1> <@2> <@3>"


def test_format_signups_shows_an_empty_emote_with_zero():
    assert format_signups([(SHIELD, [1]), (HEART, [])]) == f"{SHIELD} **1**: <@1>\n{HEART} **0**"


def test_format_signups_truncates_without_hiding_other_emotes():
    text = format_signups([(SHIELD, list(range(1000))), (HEART, [5])], limit=400)
    first, second = text.split("\n")
    assert len(text) <= 400
    assert first.startswith(f"{SHIELD} **1000**:") and "more" in first.split(">")[-1]
    assert second == f"{HEART} **1**: <@5>"


def test_signup_rows_counts_what_the_bot_placed_minus_the_bot():
    message = fake_message(
        EVENT,
        reactions=[reaction(SHIELD, [99, 5, 6]), reaction(HEART, [99]), reaction("\U0001f44d", [5], me=False)],
    )
    assert asyncio.run(signup_rows(message, bot_id=99)) == [(SHIELD, [5, 6]), (HEART, [])]


def test_players_line_counts_each_player_once_plus_the_host():
    assert players_line([(SHIELD, [1, 2]), (HEART, [2, 3])], host=7) == "-# Players: 4 (incl. host)"
    assert players_line([(SHIELD, [7])], host=7) == "-# Players: 1 (incl. host)"  # host signed up too
    assert players_line([(SHIELD, [1])], host=None) == "-# Players: 1"  # posted by a bot: no host


def run_listsignups(client, thread, post):
    """Run /listsignups in `thread`, whose starter post is `post`; returns the texts the bot replied."""
    return [text for text, _ in run_command(client, commands.list_signups, thread, post)]


def test_listsignups_in_a_listed_source():
    client, _ = client_for((1, 2), reaction_channels=())
    post = fake_message(EVENT, mid=5, reactions=[reaction(SHIELD, [99, 6])])
    lists(client)[2].ingest(post)
    assert run_listsignups(client, NS(id=5, parent_id=1), post) == [f"{SHIELD} **1**: <@6>\n-# Players: 2 (incl. host)"]


def test_listsignups_in_a_reaction_only_channel():
    client, _ = client_for((1, 2), reaction_channels=(9,))
    post = fake_message(EVENT, channel_id=9, mid=5, reactions=[reaction(SHIELD, [99, 6])])
    assert run_listsignups(client, NS(id=5, parent_id=9), post) == [f"{SHIELD} **1**: <@6>\n-# Players: 2 (incl. host)"]


def test_listsignups_elsewhere_is_refused():
    client, _ = client_for((1, 2), reaction_channels=())
    post = fake_message("chat", mid=5)
    # Not an event: found once the post is read, after the public defer, which is deleted so the refusal is private.
    assert run_listsignups(client, NS(id=5, parent_id=1), post) == [DELETED, commands.NOT_AN_EVENT_THREAD]
    assert run_listsignups(client, NS(id=5, parent_id=8), post) == [commands.NOT_AN_EVENT_THREAD]  # unknown channel
