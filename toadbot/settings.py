"""Settings: what the bot does in each channel in config.json, the token and tuning in environment variables (or .env).

Relative paths, including the defaults, are relative to the working directory.
"""

from __future__ import annotations

import datetime
import json
import math
import os
import sys
from dataclasses import dataclass, field
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

from dotenv import load_dotenv

from .pats import emote_keys

CONFIG_KEYS = ("channels", "pat_emotes", "timezone")
DEFAULT_PAT_EMOTES = ("ToadPat",)
# The US west coast. A name, looked up when config.json is read: looking it up on import would crash with a
# traceback where there is no time zone data (Windows without the tzdata package) instead of saying so.
DEFAULT_TIMEZONE = "America/Los_Angeles"
# Each turns a feature on in the channel.
FEATURE_KEYS = ("list_in", "signup_reactions", "threads", "delete_past_forwards", "close_past_threads")
# Features given as hours after the event starts, and the hours `true` stands for. Two hours is when the event list
# drops an event by default (KEEP_AFTER_START_HOURS); threads stay open longer, for talk after the event.
HOURS_DEFAULTS = {"delete_past_forwards": 2, "close_past_threads": 4}
CHANNEL_KEYS = ("id", "name", *FEATURE_KEYS)
OLD_KEYS = ("mappings", "reaction_channels")  # the format before "channels"


@dataclass(frozen=True)
class ChannelConfig:
    """One entry of "channels": a channel and the features turned on in it. Every feature is off by default."""

    id: int
    name: str = ""  # for the people reading the file; the bot doesn't use it
    list_in: tuple[int, ...] = ()  # list channels this channel's event posts are listed in
    signup_reactions: bool = False
    threads: bool = False
    # Hours after the event starts, or None when off.
    delete_past_forwards: float | None = None
    close_past_threads: float | None = None


def check_keys(where: str, item: dict, allowed: tuple[str, ...]) -> None:
    """Reject keys we don't know, so a typo fails loudly instead of quietly turning a feature off."""
    unknown = [k for k in item if k not in allowed]
    if unknown:
        raise ValueError(f"{where}: unknown key {', '.join(map(json.dumps, unknown))} "
                         f"(expected {', '.join(map(json.dumps, allowed))})")


def read_hours(where: str, item: dict, key: str) -> float | None:
    """A feature given as hours after the event starts: None when off (left out or false), `true` for its default."""
    value = item.get(key, False)
    if value is False:
        return None
    if value is True:
        return float(HOURS_DEFAULTS[key])
    # type(), not isinstance: bool is an int. isfinite: json.loads accepts NaN and Infinity.
    if type(value) not in (int, float) or not math.isfinite(value) or value <= 0:
        raise ValueError(f'{where}: "{key}" must be a number of hours after the event starts, like '
                         f'{HOURS_DEFAULTS[key]} (or true for {HOURS_DEFAULTS[key]})')
    return float(value)


def read_channel(where: str, item) -> ChannelConfig:
    """One "channels" entry. Raises ValueError with a readable message if it's invalid."""
    # type() is int/bool, not isinstance: rejects "123" strings, and true/false as IDs (bool is an int).
    if not isinstance(item, dict) or type(item.get("id")) is not int:
        raise ValueError(f'{where} needs an integer "id": the channel ID (no quotes)')
    check_keys(where, item, CHANNEL_KEYS)
    name = item.get("name", "")
    if not isinstance(name, str):
        raise ValueError(f'{where}: "name" must be text')
    list_in = item.get("list_in", [])
    if not isinstance(list_in, list) or not all(type(c) is int for c in list_in):
        raise ValueError(f'{where}: "list_in" must be a list of integer channel IDs (no quotes)')
    if len(set(list_in)) < len(list_in):
        raise ValueError(f'{where}: "list_in" names a channel more than once')
    for key in ("signup_reactions", "threads"):
        if type(item.get(key, False)) is not bool:
            raise ValueError(f'{where}: "{key}" must be true or false')
    channel = ChannelConfig(item["id"], name, tuple(list_in), item.get("signup_reactions", False),
                            item.get("threads", False), read_hours(where, item, "delete_past_forwards"),
                            read_hours(where, item, "close_past_threads"))
    if not any(getattr(channel, key) for key in FEATURE_KEYS):
        raise ValueError(f"{where} turns nothing on: give it {', '.join(map(json.dumps, FEATURE_KEYS))}")
    return channel


def read_pat_emotes(where: str, items) -> tuple[str, ...]:
    """The "pat_emotes" list. Raises ValueError with a readable message if it's invalid."""
    if not isinstance(items, list) or not all(isinstance(e, str) for e in items):
        raise ValueError(f'{where}: "pat_emotes" must be a list of emotes in quotes, like ["ToadPat", ":thumbsup:"]')
    bad = [e for e in items if not emote_keys(e)]
    if bad:
        raise ValueError(f"{where}: \"pat_emotes\" has {', '.join(map(json.dumps, bad))}, which isn't an emote: give "
                         "a custom emote's name, an emoji or its :shortcode:")
    return tuple(items)


def read_timezone(where: str, name) -> ZoneInfo:
    """The "timezone" setting: an IANA name, like "America/Los_Angeles". Raises ValueError if it isn't one."""
    example = 'like "America/Los_Angeles", "Europe/London" or "UTC"'
    if not isinstance(name, str):
        raise ValueError(f'{where}: "timezone" must be a time zone name in quotes, {example}')
    try:
        return ZoneInfo(name)
    # ValueError: not even shaped like a name, e.g. "" or "/etc". OSError: a region like "Pacific", which is a folder
    # of zones; Python before 3.12 lets that through (IsADirectoryError, PermissionError on Windows).
    except (ZoneInfoNotFoundError, ValueError, OSError):
        if not available_timezones():
            raise ValueError(f'{where}: there is no time zone data on this system to look up "timezone" '
                             f'{json.dumps(name)} in: install it with pip install -r requirements.txt (the tzdata '
                             'package)') from None
        raise ValueError(f'{where}: "timezone" {json.dumps(name)} isn\'t a known time zone: give one {example}. The '
                         'names are listed at https://en.wikipedia.org/wiki/List_of_tz_database_time_zones') from None


@dataclass(frozen=True)
class ConfigFile:
    """What config.json holds."""

    channels: tuple[ChannelConfig, ...]
    pat_emotes: tuple[str, ...] = DEFAULT_PAT_EMOTES
    timezone: datetime.tzinfo = field(default_factory=lambda: ZoneInfo(DEFAULT_TIMEZONE))


def read_config_file(path: Path) -> ConfigFile:
    """The JSON file's settings. Raises ValueError with a readable message if it's missing or invalid."""
    if not path.exists():
        raise ValueError(f"{path.resolve()} not found: copy config.example.json to it, or set CONFIG_FILE")
    try:
        raw = json.loads(path.read_text(encoding="utf-8-sig"))  # -sig: Notepad adds a BOM
    except json.JSONDecodeError as e:
        raise ValueError(f"{path} is not valid JSON: {e}") from e
    except (OSError, UnicodeDecodeError) as e:
        # e.g. a directory: Docker creates one when bind-mounting a host file that doesn't exist.
        raise ValueError(f"Can't read {path}: {e}") from e
    if isinstance(raw, dict) and any(k in raw for k in OLD_KEYS):
        raise ValueError(f'{path} uses the old format: "mappings" and "reaction_channels" were replaced by one '
                         '"channels" list. See "Configuration" in the README, or config.example.json.')
    if isinstance(raw, dict):
        check_keys(str(path), raw, CONFIG_KEYS)
    items = raw.get("channels") if isinstance(raw, dict) else None
    if not isinstance(items, list) or not items:
        raise ValueError(f'{path} must be an object with a non-empty "channels" list; see config.example.json')
    channels = tuple(read_channel(f"{path} channels entry {i}", item) for i, item in enumerate(items, 1))

    ids = [c.id for c in channels]
    repeated = sorted({i for i in ids if ids.count(i) > 1})
    if repeated:
        raise ValueError("Channel with more than one entry (merge them): " + ", ".join(map(str, repeated)))
    # A list channel holds the bot's own list posts, which have timestamps: listing, reacting or opening threads
    # there would act on them.
    lists = {i for c in channels for i in c.list_in}
    both = sorted(lists & set(ids))
    if both:
        raise ValueError("A list channel (in some \"list_in\") can't have an entry of its own: "
                         + ", ".join(map(str, both)))
    return ConfigFile(channels, read_pat_emotes(str(path), raw.get("pat_emotes", list(DEFAULT_PAT_EMOTES))),
                      read_timezone(str(path), raw.get("timezone", DEFAULT_TIMEZONE)))


@dataclass(frozen=True)
class Config:
    token: str
    channels: tuple[ChannelConfig, ...]
    preview_lines: int = 3
    history_limit: int | None = None
    keep_seconds: float = 2 * 3600  # how long an event stays listed after it starts
    pat_emotes: tuple[str, ...] = DEFAULT_PAT_EMOTES  # reacting with one to a bot message gets a happy noise back
    timezone: datetime.tzinfo = field(default_factory=lambda: ZoneInfo(DEFAULT_TIMEZONE))  # for thread names' dates

    def lists(self) -> dict[int, tuple[int, ...]]:
        """List channel -> the source channels it collects, in the order they appear in the config."""
        lists: dict[int, list[int]] = {}
        for channel in self.channels:
            for list_id in channel.list_in:
                lists.setdefault(list_id, []).append(channel.id)
        return {list_id: tuple(sources) for list_id, sources in lists.items()}

    def channels_with(self, feature: str) -> tuple[int, ...]:
        """The channels where a feature (a key in FEATURE_KEYS but "list_in") is on, in config order."""
        return tuple(c.id for c in self.channels if getattr(c, feature))

    def hours(self, feature: str) -> dict[int, float]:
        """Channel -> its hours, for the channels where a feature given in hours (HOURS_DEFAULTS) is on."""
        return {c.id: getattr(c, feature) for c in self.channels if getattr(c, feature)}


def load_config() -> Config:
    # Real environment variables win over .env, so Docker's env_file and `docker run -e` behave as expected.
    load_dotenv(".env")
    if not os.getenv("DISCORD_TOKEN"):
        sys.exit("Missing required setting DISCORD_TOKEN (set it in the environment or in .env)")
    try:
        file = read_config_file(Path(os.getenv("CONFIG_FILE") or "config.json"))
    except ValueError as e:
        sys.exit(str(e))
    history = os.getenv("HISTORY_LIMIT", "").strip()
    return Config(
        token=os.environ["DISCORD_TOKEN"],
        channels=file.channels,
        preview_lines=int(os.getenv("PREVIEW_LINES", "3")),
        history_limit=int(history) if history else None,
        keep_seconds=float(os.getenv("KEEP_AFTER_START_HOURS", "2")) * 3600,
        pat_emotes=file.pat_emotes,
        timezone=file.timezone,
    )
