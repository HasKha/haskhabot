"""Tests for the event list: reading posts (events.py) and keeping list channels in sync (mapping.py).
Run with: pytest"""

import asyncio
import time
from datetime import datetime, timezone
from types import SimpleNamespace as NS

import discord
from discord.components import _component_factory

from toadbot.events import (
    BRAILLE_BLANK,
    EMBED_LIMIT,
    Entry,
    extract_entry,
    make_preview,
    pick_emoji,
    render_entry,
    render_pages,
    upcoming,
)
from toadbot.settings import ChannelConfig, Config
from toadbot.mapping import EMPTY_EMOJI, MAX_WAIT_SECONDS, Mapping
from conftest import CONFIG, FakeChannel

POSTED = datetime(2026, 10, 4, 12, 0, tzinfo=timezone.utc)
HOUR = 3600
FORWARD = discord.MessageReference(
    message_id=999, channel_id=888, guild_id=777, type=discord.MessageReferenceType.forward
)


def msg(content="", mid=1, embeds=(), snapshots=(), reference=None, components=(), created_at=POSTED):
    """A stand-in for discord.Message with just the attributes the bot reads."""
    return NS(
        content=content,
        id=mid,
        author=NS(id=42),
        jump_url=f"https://discord.com/channels/1/2/{mid}",
        created_at=created_at,
        embeds=list(embeds),
        message_snapshots=list(snapshots),
        reference=reference,
        components=list(components),
    )


def snapshot(content="", embeds=(), components=()):
    return NS(content=content, embeds=list(embeds), components=list(components))


def config(**overrides):
    values = dict(token="x", channels=(ChannelConfig(1, list_in=(2,)),), preview_lines=3,
                  history_limit=None, keep_seconds=4 * HOUR)
    return Config(**{**values, **overrides})


def mapping(client=None, source=1, list_=2):
    return Mapping(client, list_, (source,), config())


class FakeEmoji:
    def __init__(self, name, id):
        self.name, self.id = name, id

    def is_usable(self):
        return True

    def __str__(self):
        return f"<:{self.name}:{self.id}>"


# --- timestamps and previews ---

def test_message_without_timestamp_is_ignored():
    assert extract_entry(msg("no time here"), 3) is None


def test_earliest_timestamp_wins_and_preview_is_cleaned():
    entry = extract_entry(msg("# Raid night\nStarts <t:1760000000:F> - ends <t:1760007200:t>\n\nBring snacks\nline 4"), 3)
    assert entry.timestamp == 1760000000
    assert entry.preview == "Raid night\nStarts <t:1760000000:F> - ends <t:1760007200:t>\nBring snacks"


def test_timestamps_in_embeds_are_found():
    entry = extract_entry(msg(embeds=[discord.Embed(title="Movie", description="At <t:1750000000:R>")]), 3)
    assert entry.timestamp == 1750000000


def test_preview_skips_mention_only_lines_and_braille_padding():
    preview = make_preview("<@&123>" + BRAILLE_BLANK * 20 + "\n**Title**\n<@456> <#789>\nbody", 3)
    assert preview == "**Title**\nbody"


def test_preview_truncates_long_lines():
    assert make_preview("x" * 200, 1) == "x" * 119 + "…"


# --- rendering ---

def test_pages_fit_in_embeds():
    entries = [extract_entry(msg(f"Event {i} <t:{1760000000 + i}>\n" + "x" * 110 + "\ny\nz", i), 3) for i in range(100)]
    pages = render_pages(entries)
    assert len(pages) > 1
    assert all(len(page) <= EMBED_LIMIT for page in pages)


def test_pages_are_sorted_by_time():
    late = extract_entry(msg("late <t:2000000002>", 1), 3)
    early = extract_entry(msg("early <t:2000000001>", 2), 3)
    page = render_pages([late, early])[0]
    assert page.index("early") < page.index("late")


def test_empty_list_text():
    assert render_pages([]) == ["No events scheduled"]
    assert render_pages([], (), "custom") == ["custom"]


def test_empty_text_uses_server_emoji_when_present():
    m = mapping()
    m.target = NS(guild=NS(emojis=[FakeEmoji("frog", 1), FakeEmoji(EMPTY_EMOJI, 9)]))
    assert m.empty_text() == f"No events scheduled <:{EMPTY_EMOJI}:9>"
    m.target = NS(guild=NS(emojis=[FakeEmoji("frog", 1)]))
    assert m.empty_text() == "No events scheduled"


# --- emojis ---

def test_emoji_pick_is_stable_and_prefixes_entry():
    emojis = ["<:frog:1>", "<:toad:2>", "<a:slime:3>"]
    entry = extract_entry(msg("a <t:2000000000>", 1111), 3)
    emoji = pick_emoji(entry, emojis)
    assert emoji == pick_emoji(entry, emojis)
    assert render_pages([entry], emojis)[0].startswith(f"{emoji} **<t:2000000000:f>**")


def test_no_emojis_means_no_prefix():
    entry = extract_entry(msg("a <t:2000000000>"), 3)
    assert pick_emoji(entry, []) == ""
    assert render_pages([entry])[0].startswith("**<t:")


# --- listing window ---

def test_events_stay_listed_until_keep_window_passes():
    now = time.time()
    old = extract_entry(msg("old <t:%d>" % (now - 5 * HOUR), 1), 3)
    recent = extract_entry(msg("recent <t:%d>" % (now - HOUR), 2), 3)
    later = extract_entry(msg("later <t:%d>" % (now + 2 * HOUR), 3), 3)
    assert upcoming([old, recent, later], now, 4 * HOUR) == [recent, later]


def test_wakes_up_when_next_event_expires():
    now = time.time()
    m = mapping()
    m.entries = {1: extract_entry(msg("x <t:%d>" % (now - 4 * HOUR + 60), 1), 3)}
    assert 55 < m.seconds_until_next_expiry() <= 62
    m.entries = {}
    assert m.seconds_until_next_expiry() == MAX_WAIT_SECONDS


# --- "on fill" ---

def test_on_fill_is_listed_at_posting_time():
    entry = extract_entry(msg("Raid **On Fill**\nbring pots"), 3)
    posted = int(POSTED.timestamp())
    assert entry.timestamp == posted and entry.on_fill
    assert f"**On fill** (posted <t:{posted}:R>)" in render_entry(entry)


def test_on_fill_spellings():
    for text in ("on-fill", "ONFILL", "starts on fill!"):
        assert extract_entry(msg(text), 3).on_fill, text
    for text in ("dragon filling", "salmon fillet", "upon filler"):
        assert extract_entry(msg(text), 3) is None, text


def test_on_fill_versus_timestamps():
    posted = int(POSTED.timestamp())
    assert extract_entry(msg("on fill, latest <t:%d>" % (posted + HOUR)), 3).on_fill
    early = extract_entry(msg("<t:%d> or on fill" % (posted - 60)), 3)
    assert early.timestamp == posted - 60 and not early.on_fill


# --- forwards ---

def test_forward_reads_snapshot_and_links_to_original():
    entry = extract_entry(msg(mid=60, snapshots=[snapshot("Event <t:2000000000:F>")], reference=FORWARD), 3)
    assert entry.forwarded and entry.timestamp == 2000000000
    assert entry.url == "https://discord.com/channels/777/888/999"
    assert "fwd by <@42>" in render_entry(entry)


def test_forward_with_embed():
    entry = extract_entry(msg(snapshots=[snapshot(embeds=[discord.Embed(description="on fill")])], reference=FORWARD), 3)
    assert entry.on_fill and entry.forwarded


def test_reply_is_not_a_forward():
    reply = discord.MessageReference(message_id=1, channel_id=2, guild_id=3)
    entry = extract_entry(msg("reply <t:2000000000>", 62, reference=reply), 3)
    assert not entry.forwarded and entry.url.endswith("/62")


# --- layout components (Components V2), shaped like a real LFG-bot post ---

LAYOUT = [{"type": 17, "id": 1, "accent_color": 7501311, "components": [
    {"type": 9, "id": 2, "components": [{"type": 10, "id": 3, "content":
        "<@&1543590281096724600>" + BRAILLE_BLANK * 30
        + "\n**NoE CM Prog**\nCommander: <@201706773365784577>\nStarting time: On Fill\nDuration: 1hr"}],
     "accessory": {"type": 11, "id": 4, "media": {"url": "https://example.com/x.png"}}},
    {"type": 14, "id": 5, "spacing": 1, "divider": True},
    {"type": 10, "id": 6, "content": "New to CM gamers welcome."},
    {"type": 1, "id": 10, "components": [{"type": 2, "id": 11, "custom_id": "x", "style": 1, "label": "Sign up"}]},
]}]


def layout_components():
    return [c for c in (_component_factory(d, None) for d in LAYOUT) if c is not None]


def test_forwarded_layout_post():
    entry = extract_entry(msg(snapshots=[snapshot(components=layout_components())], reference=FORWARD), 3)
    assert entry is not None and entry.on_fill and entry.forwarded
    assert entry.preview.splitlines()[0] == "**NoE CM Prog**"
    assert BRAILLE_BLANK not in entry.preview


def test_direct_layout_post():
    entry = extract_entry(msg(components=layout_components()), 3)
    assert entry is not None and entry.on_fill and not entry.forwarded


# --- threads of event posts ---

def test_event_in_thread():
    m = Mapping(None, 3, (1, 4), CONFIG)  # a list collecting sources 1 and 4
    m.entries[10] = Entry(timestamp=1, author_id=1, preview="", url="u", message_id=10)
    m.entries[11] = Entry(timestamp=1, author_id=1, preview="", url="u", message_id=11, forwarded=True)
    m.entries[12] = Entry(timestamp=1, author_id=1, preview="", url="u", message_id=12)

    assert m.event_in_thread(NS(id=10, parent_id=1)) is m.entries[10]
    assert m.event_in_thread(NS(id=12, parent_id=4)) is m.entries[12]  # either source works
    assert m.event_in_thread(NS(id=10, parent_id=3)) is None  # a thread in the list channel
    assert m.event_in_thread(NS(id=13, parent_id=1)) is None  # not an event post
    assert m.event_in_thread(NS(id=11, parent_id=1)) is None  # a forward
    assert m.event_in_thread(NS(id=1)) is None  # not a thread at all


def test_forget_routes_by_channel():
    m = Mapping(None, 2, (1,), config())
    m.entries[5] = Entry(timestamp=1, author_id=1, preview="", url="u", message_id=5)
    m.list_messages = [NS(id=7), NS(id=8)]

    m.forget({5}, 3)  # some other channel: ignored
    assert 5 in m.entries and not m.dirty.is_set()

    m.forget({5}, 1)  # source channel: the entry is dropped
    assert not m.entries and m.dirty.is_set()

    m.dirty.clear()
    m.forget({7}, 2)  # list channel: our message is dropped
    assert [x.id for x in m.list_messages] == [8] and m.dirty.is_set()


def test_a_post_deleted_during_a_rescan_isnt_listed():
    """A page of history fetched before a post was deleted can arrive after the delete event."""
    full = dict(view_channel=True, read_message_history=True, send_messages=True, embed_links=True)
    channels = {1: FakeChannel("scheduling", **full), 2: FakeChannel("upcoming", **full)}
    m = mapping(NS(get_channel=channels.get, user=NS(id=99)))

    async def source_history(limit=None):
        m.forget({11}, 1)  # the delete event, handled while the page holding 11 was on its way
        for mid in (10, 11):
            yield msg("Raid <t:1790000000:F>", mid=mid)

    async def list_history(limit=None, oldest_first=False):
        for message in ():
            yield message

    channels[1].history, channels[2].history = source_history, list_history
    asyncio.run(m.rescan())
    assert set(m.entries) == {10}
    assert m.deleted_while_scanning is None  # only remembered during a scan


# --- access monitoring ---

def test_check_channels_reports_missing_permissions():
    full = dict(view_channel=True, read_message_history=True, send_messages=True, embed_links=True)
    channels = {1: FakeChannel("scheduling", **full), 2: FakeChannel("upcoming", **full)}
    m = mapping(NS(get_channel=channels.get))
    assert m.check_channels() == []
    channels[1] = FakeChannel("scheduling")  # e.g. re-synced with a category that lacks the bot
    assert m.check_channels() == ["missing permissions in #scheduling (source): view_channel, read_message_history"]
    del channels[2]
    assert "list channel 2 not found" in m.check_channels()[1]


def test_recheck_rescans_on_lost_and_regained_access():
    m = mapping()
    m.target = object()  # currently working
    problems = [["no access"], ["no access"], []]  # lost, still lost, regained
    rescans = []

    async def rescan():
        rescans.append(problems[0])
        m.target = None if problems.pop(0) else object()

    m.check_channels = lambda: problems[0]
    m.rescan = rescan
    for _ in range(3):
        asyncio.run(m.recheck_access())
    assert rescans == [["no access"], ["no access"], []]
    assert m.target is not None


def test_recheck_leaves_a_working_mapping_alone():
    m = mapping()
    m.target = object()
    m.check_channels = lambda: []

    async def rescan():
        raise AssertionError("should not rescan")

    m.rescan = rescan
    asyncio.run(m.recheck_access())
