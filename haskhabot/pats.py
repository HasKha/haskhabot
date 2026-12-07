"""Pats: when someone reacts to one of the bot's own messages with the pat emote (PAT_EMOTE, :ToadPat: by default),
the bot replies to that message with a happy noise.

Not turned on per channel in config.json: the bot's messages (command replies in event threads, reminders) are
wherever people use it. List channels are left out: every bot message there is taken for a page of the list.
"""

from __future__ import annotations

import logging
import random
import time
from typing import Iterable

import discord

log = logging.getLogger("haskhabot")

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


class Pats:
    """Replies to pats on the bot's messages, at most once per channel every COOLDOWN_SECONDS."""

    def __init__(self, client: discord.Client, emote: str, skip_channels: Iterable[int] = ()):
        self.client = client
        self.emote = emote.strip().strip(":").lower()  # "ToadPat", ":ToadPat:" and "toadpat" all match; "" is off
        self.skip_channels = frozenset(skip_channels)
        self.last_reply: dict[int, float] = {}  # channel id -> time.monotonic() of its last pat reply

    def is_pat(self, payload: discord.RawReactionActionEvent) -> bool:
        name = payload.emoji.name  # a custom emote's name, or the unicode emoji itself; None for a deleted emote
        return bool(self.emote) and name is not None and name.lower() == self.emote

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
