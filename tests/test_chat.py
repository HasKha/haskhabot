"""Tests for answering mentions with Claude (chat.py). A fake stands in for the Claude API. Run with: pytest"""

import asyncio
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace as NS

import anthropic
import discord
import httpx2
import pytest
from conftest import SHIELD, reaction

from toadbot import chat as chat_module
from toadbot.bot import ToadBot
from toadbot.chat import (BUSY, COULDNT, EMPTY, OUT_FOR_TODAY, REFUSED, SLOW_DOWN, Chat, Limits, plain, relative,
                          split_reply)
from toadbot.settings import ChannelConfig, ChatSettings, Config

CHAT_ID, OTHER_ID, BOT_ID = 10, 20, 99
T0 = datetime(2026, 12, 12, 18, 0, tzinfo=timezone.utc)
BOT = NS(id=BOT_ID, display_name="toadbot", bot=True)
ANN, BOB, EVE = (NS(id=i, display_name=n, bot=False) for i, n in ((1, "Ann"), (2, "Bob"), (3, "Eve")))
REQUEST = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")


class FakeAPI:
    """The Claude client: `calls` records each request; answers with `text`, or raises `error`."""

    def __init__(self, text="Ann is tanking.", stop_reason="end_turn", error=None):
        self.text, self.stop_reason, self.error = text, stop_reason, error
        self.calls = []
        self.messages = NS(create=self.create)

    async def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        content = [NS(type="thinking", thinking=""), NS(type="text", text=self.text)]
        return NS(content=content, stop_reason=self.stop_reason, usage=NS(input_tokens=100, output_tokens=10))

    @property
    def context(self):
        """The user message of the last request."""
        return self.calls[-1]["messages"][0]["content"]


class FakeChannel:
    """A channel or thread holding `messages` (oldest first); `sent` records what the bot sent in it."""

    def __init__(self, id, messages=(), parent_id=None, name="general"):
        self.id, self.name = id, name
        if parent_id is not None:  # only threads have one
            self.parent_id = parent_id
        self.messages = list(messages)
        self.sent = []

    def history(self, *, limit, before):
        async def newest_first():
            for m in reversed([m for m in self.messages if m.created_at < before.created_at][-limit:]):
                yield m
        return newest_first()

    async def fetch_message(self, message_id):
        for m in self.messages:
            if m.id == message_id:
                return m
        raise discord.NotFound(NS(status=404, reason="Not Found"), "Unknown Message")

    async def typing(self):
        pass

    async def send(self, text):
        self.sent.append(text)


def msg(mid, author, text, minutes, *, channel=None, reply_to=None, mentions=(), resolved=True, reactions=()):
    """A message `minutes` after T0. `reply_to` makes it a reply; Discord sends the replied message along only when
    `resolved`. Replies the bot sends to it land in its channel's `sent`."""
    reference = None
    if reply_to is not None:
        reference = NS(type=discord.MessageReferenceType.reply, message_id=reply_to.id,
                       channel_id=reply_to.channel.id, resolved=reply_to if resolved else None)
    m = NS(id=mid, author=author, content=text, components=[], embeds=[], message_snapshots=[], attachments=[],
           reference=reference, mentions=list(mentions), role_mentions=[], channel_mentions=[],
           created_at=T0 + timedelta(minutes=minutes), channel=channel, guild=None, reactions=list(reactions),
           jump_url="https://discord.test/m", added=[])

    async def reply(text):
        m.channel.sent.append(text)

    async def add_reaction(mark):
        m.added.append(mark)

    m.reply, m.add_reaction = reply, add_reaction
    return m


def in_channel(channel, *messages):
    """Put messages in a channel: in its history, and pointing back at it."""
    for m in messages:
        m.channel = channel
        channel.messages.append(m)
    return messages


def make_chat(api=None, channels=(), **settings):
    client = NS(user=BOT, get_channel={c.id: c for c in channels}.get)
    return Chat(client, [CHAT_ID], ChatSettings(api_key="k", **settings), api=api or FakeAPI())


def ask(chat, message):
    asyncio.run(chat.on_message(message))


def question(text="@toadbot who's tanking?", minutes=60, author=BOB, **kwargs):
    return msg(100, author, text.replace("@toadbot", f"<@{BOT_ID}>"), minutes, mentions=[BOT], **kwargs)


# --- When the bot answers ---

def test_answers_a_mention_in_a_chat_channel_with_a_reply():
    api = FakeAPI()
    chat = make_chat(api)
    channel = FakeChannel(CHAT_ID)
    ask(chat, question(channel=channel))
    assert channel.sent == ["Ann is tanking."]
    call = api.calls[0]
    assert call["model"] == "claude-haiku-5-5" and call["output_config"] == {"effort": "low"}
    assert "Discord server" in call["system"]
    assert api.context.endswith("Bob: @toadbot who's tanking?")


@pytest.mark.parametrize("make, answered", [
    (lambda: question(channel=FakeChannel(OTHER_ID)), False),  # chat isn't on there
    (lambda: question(channel=FakeChannel(30, parent_id=CHAT_ID)), True),  # a thread in a chat channel
    (lambda: question(channel=FakeChannel(30, parent_id=OTHER_ID)), False),
    (lambda: msg(100, BOB, "who's tanking?", 60, channel=FakeChannel(CHAT_ID)), False),  # no mention
    (lambda: question(author=NS(id=5, display_name="EventBot", bot=True), channel=FakeChannel(CHAT_ID)), False),
])
def test_which_messages_get_an_answer(make, answered):
    api = FakeAPI()
    ask(make_chat(api), make())
    assert bool(api.calls) == answered


def test_a_reply_to_the_bot_is_a_question_without_a_mention():
    channel = FakeChannel(CHAT_ID)
    (answer,) = in_channel(channel, msg(1, BOT, "Bring food.", 0))
    api = FakeAPI()
    ask(make_chat(api), msg(100, BOB, "what kind?", 1, channel=channel, reply_to=answer))
    assert api.context.endswith("Bob (replying to you): what kind?")


def test_the_settings_prompt_is_added_to_the_system_prompt():
    api = FakeAPI()
    ask(make_chat(api, prompt="You're a grumpy toad."), question(channel=FakeChannel(CHAT_ID)))
    assert api.calls[0]["system"].endswith("Instructions from this server's admins:\nYou're a grumpy toad.")


# --- What it's told ---

def test_history_is_sent_oldest_first_with_names_and_its_own_messages_marked():
    channel = FakeChannel(CHAT_ID)
    in_channel(channel, msg(1, ANN, f"hi <@{BOB.id}> <:tank:111>", 50, mentions=[BOB]), msg(2, BOT, "Hello!", 55))
    api = FakeAPI()
    ask(make_chat(api), question(channel=channel))
    history = api.context.split("<history>\n")[1].split("\n</history>")[0]
    assert history == "[Sat 18:50] Ann: hi @Bob :tank:\n[Sat 18:55] toadbot (you): Hello!"
    assert "Your name here: toadbot" in api.context


def test_a_long_pause_ends_the_history():
    channel = FakeChannel(CHAT_ID)
    in_channel(channel, msg(1, ANN, "yesterday's topic", 0), msg(2, EVE, "today's topic", 70))
    api = FakeAPI()
    ask(make_chat(api, gap_minutes=60), question(minutes=80, channel=channel))
    assert "today's topic" in api.context and "yesterday's topic" not in api.context


def test_a_thread_has_no_pause_rule():
    thread = FakeChannel(30, parent_id=CHAT_ID)
    in_channel(thread, msg(1, ANN, "who's bringing food?", 0))
    api = FakeAPI()
    ask(make_chat(api, gap_minutes=60), question(minutes=600, channel=thread))
    assert "who's bringing food?" in api.context


def test_the_budget_keeps_the_newest_messages():
    channel = FakeChannel(CHAT_ID)
    in_channel(channel, *(msg(i, ANN, f"message {i} " + "x" * 80, i) for i in range(1, 11)))  # ~110 characters each
    api = FakeAPI()
    ask(make_chat(api, context_tokens=60), question(minutes=20, channel=channel))  # about 240 characters
    assert "message 10 " in api.context and "message 9 " in api.context and "message 8 " not in api.context


def test_the_reply_chain_is_sent_past_the_pause():
    channel = FakeChannel(CHAT_ID)
    first, second = in_channel(channel, msg(1, ANN, "raid at 8?", 0), msg(2, EVE, "yes", 1))
    second.reference = msg(0, ANN, "", 0, channel=channel, reply_to=first, resolved=False).reference
    api = FakeAPI()
    # Discord sends only `second` along with the question; `first` is fetched.
    ask(make_chat(api, gap_minutes=60), question("@toadbot is that right?", 300, channel=channel, reply_to=second))
    assert "Ann: raid at 8?" in api.context and "Eve (replying to Ann): yes" in api.context


def test_an_event_thread_gets_the_post_signups_and_chosen():
    source = FakeChannel(CHAT_ID)
    post = msg(30, EVE, f"Raid <t:1790000000:F>\n{SHIELD} <@{ANN.id}>", 0, mentions=[ANN],
               reactions=[reaction(SHIELD, [BOT_ID, 1, 2])])

    async def users():
        for user in (BOT, ANN, BOB):
            yield user

    post.reactions[0].users = users
    in_channel(source, post)
    thread = FakeChannel(30, parent_id=CHAT_ID)
    api = FakeAPI()
    ask(make_chat(api, channels=[source]), question(channel=thread))
    event = api.context.split("<event>\n")[1].split("\n</event>")[0]
    assert event.startswith("Posted by Eve\nStarts: Mon 21 Sep 2026 14:13 UTC (")
    assert f"Signups:\n- {SHIELD} 2: Ann, Bob" in event
    assert f"Chosen by the host:\n- {SHIELD} Ann" in event


# --- Limits and failures ---

def test_a_question_during_the_cooldown_gets_a_reaction_and_no_answer():
    api = FakeAPI()
    chat = make_chat(api)
    channel = FakeChannel(CHAT_ID)
    ask(chat, question(channel=channel))
    again = question(channel=channel)
    ask(chat, again)
    assert len(api.calls) == 1 and again.added == [SLOW_DOWN]


def test_the_daily_limit():
    clock = [0.0]
    limits = Limits(2, clock=lambda: clock[0])
    assert limits.take_answer() and limits.take_answer() and not limits.take_answer()
    clock[0] += 86400  # the next UTC day
    assert limits.take_answer()


def test_past_the_daily_limit_it_says_so():
    api = FakeAPI()
    chat = make_chat(api, daily_limit=1)
    channel = FakeChannel(CHAT_ID)
    ask(chat, question(channel=channel))
    ask(chat, question(author=ANN, channel=channel))
    assert len(api.calls) == 1 and channel.sent[-1] == OUT_FOR_TODAY


@pytest.mark.parametrize("api, reply", [
    (FakeAPI(error=anthropic.RateLimitError("slow down", response=httpx2.Response(429, request=REQUEST), body=None)),
     BUSY),
    (FakeAPI(error=anthropic.InternalServerError("oops", response=httpx2.Response(500, request=REQUEST), body=None)),
     COULDNT),
    (FakeAPI(error=anthropic.APIConnectionError(request=REQUEST)), COULDNT),
    (FakeAPI(stop_reason="refusal", text=""), REFUSED),
    (FakeAPI(text="  "), EMPTY),
])
def test_failures_get_a_short_reply(api, reply):
    channel = FakeChannel(CHAT_ID)
    ask(make_chat(api), question(channel=channel))
    assert channel.sent == [reply]


def test_a_long_answer_is_split():
    channel = FakeChannel(CHAT_ID)
    ask(make_chat(FakeAPI(text="a" * 1500 + "\n" + "b" * 1500)), question(channel=channel))
    assert channel.sent == ["a" * 1500, "b" * 1500]


# --- Helpers ---

def test_split_reply_cuts_at_line_breaks_and_stops_at_the_limit():
    assert split_reply("short") == ["short"]
    assert split_reply("aaaa\nbbbb", limit=6) == ["aaaa", "bbbb"]
    assert split_reply("aaaa bbbb", limit=6) == ["aaaa", "bbbb"]
    assert split_reply("a" * 10, limit=4, most=2) == ["aaaa", "aaa…"]


def test_plain_makes_markup_readable():
    now = 1790000000 - 4800
    names = {1: "Ann", 2: "Bob", 4: "Tanks", 5: "raids"}
    text = plain("<t:1790000000:R> <@1> <@!2> <@3> <@&4> <#5> <a:dance:6>", names, now)
    assert text == "Mon 21 Sep 2026 14:13 UTC (in 1h 20m) @Ann @Bob @someone @Tanks #raids :dance:"


@pytest.mark.parametrize("seconds, text", [(30, "now"), (4800, "in 1h 20m"), (-2 * 86400 - 3 * 3600, "2d 3h ago")])
def test_relative(seconds, text):
    assert relative(seconds) == text


# --- Wiring ---

def test_the_bot_routes_mentions_to_chat():
    config = Config(token="x", channels=(ChannelConfig(CHAT_ID, chat=True),), chat=ChatSettings(api_key="k"))
    client = ToadBot(config)
    client._connection.user = BOT
    client.get_channel = {}.get
    client.build()
    api = FakeAPI()
    client.chat.api = api
    channel = FakeChannel(CHAT_ID)
    asyncio.run(client.on_message(question(channel=channel)))
    assert channel.sent == ["Ann is tanking."]


def test_no_api_client_without_chat_channels():
    assert Chat(NS(user=BOT), [], ChatSettings()).api is None
    assert isinstance(Chat(NS(user=BOT), [CHAT_ID], ChatSettings(api_key="k")).api, anthropic.AsyncAnthropic)
    assert chat_module.SYSTEM_PROMPT  # the module's prompt is what's sent when there's no CHAT_PROMPT_FILE
