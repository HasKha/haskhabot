"""Pats: when someone reacts to one of the bot's own messages with a pat emote ("pat_emotes" in config.json,
:ToadPat: by default), the bot replies to that message with a happy noise.

Not turned on per channel in config.json: the bot's messages (command replies in event threads, reminders) are
wherever people use it. List channels are left out: every bot message there is taken for a page of the list.
"""

from __future__ import annotations

import logging
import random
import re
import time
from typing import Iterable

import discord
import emoji

log = logging.getLogger("toadbot")

NOISES = (
    "*happy toad noises*",
    "*happy ribbit*",
    "*contented croak*",
    "*blinks slowly, pleased*",
    "*wiggles happily*",
    "*puffs up proudly*",
)
TOAD = "\U0001f438"
COOLDOWN_SECONDS = 15  # per channel: a pile of pats, or someone patting over and over, gets one reply
CUSTOM_EMOTE_RE = re.compile(r"<a?:(\w+):\d+>|:?(\w+):?")  # <:ToadPat:123>, :ToadPat: or ToadPat
# Skin tones and the emoji-style selector: a 👍🏽 or a ❤ without it is still the configured 👍 or ❤️.
EMOJI_VARIANTS_RE = re.compile("[\U0001f3fb-\U0001f3ff\ufe0f]")


def emote_keys(text: str) -> set[str]:
    """What a configured pat emote matches, compared with reaction_key(): empty if it can't be an emote.

    A unicode emoji is itself; a name is a custom emote's name (any case), and a unicode emoji too if it's one of its
    :shortcodes: (":thumbsup:", ":heart:"), since Discord lets people type those.
    """
    text = text.strip()
    if emoji.is_emoji(text):
        return {reaction_key(text)}
    match = CUSTOM_EMOTE_RE.fullmatch(text)
    if not match:
        return set()
    name = (match.group(1) or match.group(2)).lower()
    unicode = emoji.emojize(f":{name}:", language="alias")
    return {name, reaction_key(unicode)} if emoji.is_emoji(unicode) else {name}


def reaction_key(name: str) -> str:
    """A reaction's emoji.name (a custom emote's name, or the unicode emoji itself), as emote_keys() gives them."""
    return EMOJI_VARIANTS_RE.sub("", name).lower()


class Pats:
    """Replies to pats on the bot's messages, at most once per channel every COOLDOWN_SECONDS."""

    def __init__(self, client: discord.Client, emotes: Iterable[str], skip_channels: Iterable[int] = ()):
        self.client = client
        self.keys = set().union(*map(emote_keys, emotes))  # empty: pats are off
        self.skip_channels = frozenset(skip_channels)
        self.last_reply: dict[int, float] = {}  # channel id -> time.monotonic() of its last pat reply

    def is_pat(self, payload: discord.RawReactionActionEvent) -> bool:
        name = payload.emoji.name  # a custom emote's name, or the unicode emoji itself; None for a deleted emote
        return name is not None and reaction_key(name) in self.keys

    async def on_reaction(self, payload: discord.RawReactionActionEvent) -> None:
        """Someone (not a bot) reacted: if it's a pat on one of the bot's messages, reply with a happy noise."""
        if (payload.message_author_id != self.client.user.id or not self.is_pat(payload)
                or payload.channel_id in self.skip_channels):
            return
        now = time.monotonic()
        if now - self.last_reply.get(payload.channel_id, float("-inf")) < COOLDOWN_SECONDS:
            return
        self.last_reply[payload.channel_id] = now
        # Partial: no fetch needed, and it works in threads that aren't cached.
        message = self.client.get_partial_messageable(payload.channel_id).get_partial_message(payload.message_id)
        try:
            await message.reply(f"{random.choice(NOISES)} {TOAD}")
        except discord.HTTPException as e:  # e.g. no Send Messages there: nothing else depends on this
            log.warning("[%s] Couldn't answer a pat on message %s: %s", payload.channel_id, payload.message_id, e)
