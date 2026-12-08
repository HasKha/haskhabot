"""Slash commands. Each runs in the thread started from an event post and works on that post.

- /listsignups: who reacted with each signup emote (signups.py).
- /pingchosen: ping the people the host chose for each role, with an optional /sqjoin line to copy (chosen.py).
- /remind: the same, some minutes before the event starts (reminders.py).
- /remindme: a DM to whoever runs it, some minutes before the event starts (reminders.py).

A command here only reads the interaction and replies; the feature's own module does the work.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Optional

import discord
from discord import app_commands

from . import reminders
from .chosen import chosen_rows, chosen_text, host_id, squad_join_text
from .events import EMBED_LIMIT, extract_entry, message_text
from .signups import format_signups, players_line, signup_rows

if TYPE_CHECKING:
    from .bot import ToadBot

log = logging.getLogger("toadbot")

NOT_AN_EVENT_THREAD = "Run this in the thread of an event post."


def register(bot: ToadBot) -> None:
    """Add every command to the bot's command tree (synced to Discord at startup)."""

    @bot.tree.command(name="listsignups", description="List who signed up, by reaction, on this event's post")
    @app_commands.guild_only()
    async def listsignups(interaction: discord.Interaction) -> None:
        await list_signups(bot, interaction)

    @bot.tree.command(name="pingchosen", description="Ping the people chosen for each role on this event's post")
    @app_commands.describe(name="Character or account name to squad-join: adds a /sqjoin line to copy")
    @app_commands.guild_only()
    # Optional, not `str | None`: discord.py evaluates these annotations, and `|` needs Python 3.10.
    async def pingchosen(interaction: discord.Interaction,
                         name: Optional[app_commands.Range[str, 1, 64]] = None) -> None:
        await ping_chosen(bot, interaction, name)

    @bot.tree.command(name="remind", description="Ping this event's chosen people some minutes before it starts")
    @app_commands.describe(minutes="How many minutes before the start time")
    @app_commands.guild_only()
    async def remind_command(interaction: discord.Interaction, minutes: app_commands.Range[int, 0, 1440]) -> None:
        await remind(bot, interaction, minutes)

    @bot.tree.command(name="remindme", description="Get a DM some minutes before this event starts")
    @app_commands.describe(minutes="How many minutes before the start time")
    @app_commands.guild_only()
    async def remindme_command(interaction: discord.Interaction, minutes: app_commands.Range[int, 0, 1440]) -> None:
        await remind(bot, interaction, minutes, dm=True)


async def fetch_event_post(bot: ToadBot, interaction: discord.Interaction, *, require_event: bool = True,
                           ephemeral: bool = False):
    """(source channel, event post) for the thread the command ran in, or None after replying why not.

    Defers the reply first: fetching the post can take longer than Discord's 3 seconds. With require_event off,
    a post that isn't an event post is returned too, for a command that explains that better itself. With
    ephemeral on, the deferred reply is too: Discord makes the reply that follows match how it was deferred.
    """
    thread = interaction.channel
    source = bot.event_source(thread)
    if source is None:
        await interaction.response.send_message(NOT_AN_EVENT_THREAD, ephemeral=True)
        return None
    await interaction.response.defer(ephemeral=ephemeral)
    try:
        message = await source.fetch_message(thread.id)
    except discord.HTTPException:
        log.exception("[%s] Couldn't read the event post for %s", source.id, thread.id)
        await refuse(interaction, "Couldn't read that post.")
        return None
    # A thread on a chat message, in a channel whose posts aren't listed.
    if require_event and extract_entry(message, 1) is None:
        await refuse(interaction, NOT_AN_EVENT_THREAD)
        return None
    return source, message


async def refuse(interaction: discord.Interaction, text: str) -> None:
    """Reply to a deferred command with an error only the person who ran it sees.

    The first follow-up after defer() fills in the deferred "thinking..." message and keeps its visibility,
    ignoring ephemeral=True: deleting that message first makes the error a new message, which honours it.
    """
    try:
        await interaction.delete_original_response()
    except discord.HTTPException:
        pass  # the error still goes out, just visible to everyone
    await interaction.followup.send(text, ephemeral=True)


async def list_signups(bot: ToadBot, interaction: discord.Interaction) -> None:
    found = await fetch_event_post(bot, interaction)
    if found is None:
        return
    source, message = found
    try:
        rows = await signup_rows(message, bot.user.id)
    except discord.HTTPException:
        log.exception("[%s] Couldn't read signups for %s", source.id, message.id)
        await refuse(interaction, "Couldn't read that post's reactions.")
        return
    if not rows:
        await interaction.followup.send("No signup reactions on this post.")
        return
    footer = players_line(rows, host_id(message))
    text = format_signups(rows, EMBED_LIMIT - len(footer) - 1) + "\n" + footer
    embed = discord.Embed(description=text, colour=discord.Colour.blurple())
    await interaction.followup.send(embed=embed)


async def ping_chosen(bot: ToadBot, interaction: discord.Interaction, name: str | None = None) -> None:
    found = await fetch_event_post(bot, interaction)
    if found is None:
        return
    _, message = found
    rows = chosen_rows(message_text(message))
    if not rows:
        await refuse(interaction, "No one is chosen on this post yet: put @names beside the emotes.")
        return
    text = chosen_text(rows, host_id(message))
    if name:
        text += "\n" + squad_join_text(name)
    await interaction.followup.send(text, allowed_mentions=discord.AllowedMentions(users=True))


async def remind(bot: ToadBot, interaction: discord.Interaction, minutes: int, dm: bool = False) -> None:
    """/remind, or /remindme with dm: then only the user who ran it sees the replies."""
    found = await fetch_event_post(bot, interaction, require_event=False, ephemeral=dm)  # refusal() says why
    if found is None:
        return
    source, message = found
    entry = extract_entry(message, 1)  # the time as it is now, after edits
    error = reminders.refusal(entry)
    if error:
        await refuse(interaction, error)
        return
    replaced = bot.reminders.set(interaction.channel, source, minutes, interaction.user if dm else None)
    await interaction.followup.send(reminders.confirmation(entry, minutes, replaced, dm), ephemeral=dm)
