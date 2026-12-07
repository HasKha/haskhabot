"""Tests for the client: building features from the config, routing Discord events to them, and startup.
Run with: pytest"""

import ast
import asyncio
from pathlib import Path
from types import SimpleNamespace as NS

from conftest import CONFIG

from haskhabot import bot
from haskhabot.bot import HaskhaBot
from haskhabot.mapping import Mapping
from haskhabot.settings import ChannelConfig, Config


def config(*channels):
    return Config(token="x", channels=channels, keep_seconds=0)


def mapping(source, list_):
    return Mapping(None, list_, (source,), CONFIG)


# --- client wiring ---

def test_client_constructs_without_running_loop():
    HaskhaBot(config())


# --- routing ---

class RecordingMapping:
    def __init__(self, name, source_ids):
        self.name, self.source_ids, self.calls = name, source_ids, []

    def on_message(self, message):
        self.calls.append(("message", message.id))

    def forget(self, message_ids, channel_id):
        self.calls.append(("forget", sorted(message_ids), channel_id))


class RecordingReactions:
    def __init__(self):
        self.calls = []

    async def add_reactions(self, message, *, edited=False):
        self.calls.append(("edit" if edited else "send", message.id))

    def claim(self, message):  # a new post: claim(), then react()
        self.calls.append(("send", message.id))
        return []

    async def react(self, message, emotes):
        pass

    def forget(self, message_ids):
        self.calls.append(("forget", sorted(message_ids)))


def test_build_groups_lists_and_routes_shared_channels():
    # source 1 feeds lists 2 and 3; list 3 also collects source 4
    client = HaskhaBot(config(ChannelConfig(1, list_in=(2, 3), signup_reactions=True), ChannelConfig(4, list_in=(3,), signup_reactions=True)))
    client.build()
    lists = {m.list_id: m.source_ids for m in client.mappings}
    assert lists == {2: (1,), 3: (1, 4)}
    assert [m.list_id for m in client.by_channel[1]] == [2, 3]  # the shared source routes to both lists
    assert [m.list_id for m in client.by_channel[4]] == [3]
    assert sorted(client.reactions) == [1, 4]  # one reactions handler per source, however many lists


def test_client_routes_events_to_every_list_using_the_channel():
    client = HaskhaBot(config(ChannelConfig(1, list_in=(2, 3), signup_reactions=True), ChannelConfig(4, list_in=(3,), signup_reactions=True)))
    a, b = RecordingMapping("list 2", (1,)), RecordingMapping("list 3", (1, 4))
    r1, r4 = RecordingReactions(), RecordingReactions()
    client.by_channel = {1: [a, b], 2: [a], 3: [b], 4: [b]}
    client.reactions = {1: r1, 4: r4}
    fetched = []

    async def fetch_message(message_id):
        fetched.append(message_id)
        return NS(id=message_id, channel=NS(id=1))

    client.get_channel = {1: NS(fetch_message=fetch_message)}.get

    async def events():
        await client.on_message(NS(id=10, channel=NS(id=1)))
        await client.on_raw_message_edit(NS(message_id=11, channel_id=1))
        await client.on_raw_message_edit(NS(message_id=12, channel_id=3))  # a list channel: ignored
        await client.on_raw_message_delete(NS(message_id=13, channel_id=4))
        await client.on_raw_bulk_message_delete(NS(message_ids={14, 15}, channel_id=2))
        await client.on_message(NS(id=16, channel=NS(id=99)))  # unmapped channel: ignored

    asyncio.run(events())
    assert fetched == [11]  # an edit is fetched once, however many lists use the channel
    assert a.calls == [("message", 10), ("message", 11), ("forget", [14, 15], 2)]
    assert b.calls == [("message", 10), ("message", 11), ("forget", [13], 4)]
    assert r1.calls == [("send", 10), ("edit", 11)]  # reacted once, not once per list
    assert r4.calls == [("forget", [13])]


# --- access monitoring ---

def test_watcher_isolates_a_failing_mapping(monkeypatch):
    monkeypatch.setattr(bot, "RETRY_SECONDS", 0)
    client = HaskhaBot(config())
    broken, healthy = mapping(source=1, list_=2), mapping(source=3, list_=4)
    rounds = []

    async def explode():
        raise RuntimeError("boom")

    async def record():
        rounds.append("healthy rescanned")

    broken.target = healthy.target = None  # both waiting for access
    broken.rescan, healthy.rescan = explode, record
    client.mappings = [broken, healthy]

    async def wait_until_ready():
        pass

    client.wait_until_ready = wait_until_ready
    client.is_closed = lambda: len(rounds) >= 2
    asyncio.run(client.watch_access())
    assert rounds == ["healthy rescanned", "healthy rescanned"]  # kept going despite the broken one

# --- startup ---

def test_a_failing_command_sync_does_not_stop_startup():
    async def run():
        client = HaskhaBot(CONFIG)

        async def broken_sync(*args, **kwargs):
            raise OSError("network down")

        client.tree.sync = broken_sync
        try:
            await client.setup_hook()
        finally:
            for task in [*client.updaters, client.watcher]:
                task.cancel()

    asyncio.run(run())


def test_no_async_comprehension_inside_another_comprehension():
    """A SyntaxError before Python 3.11, which would stop the whole bot starting; the README promises 3.9+."""
    comps = (ast.ListComp, ast.SetComp, ast.DictComp, ast.GeneratorExp)
    sources = list(Path(__file__).resolve().parent.parent.glob("haskhabot/*.py"))
    assert sources  # the check below would pass vacuously on an empty list
    for source in sources:
        tree = ast.parse(source.read_text(encoding="utf-8"))
        for outer in ast.walk(tree):
            if not isinstance(outer, comps):
                continue
            for inner in ast.walk(outer):
                if inner is not outer and isinstance(inner, comps) and any(g.is_async for g in inner.generators):
                    raise AssertionError(f"{source.name}:{inner.lineno}: async comprehension inside a comprehension")
