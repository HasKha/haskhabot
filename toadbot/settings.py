"""Settings: what the bot does in each channel in config.json, the tokens and tuning in environment variables (or .env).

Relative paths, including the defaults, are relative to the working directory.
"""

from __future__ import annotations

import json
import os
import sys
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

CONFIG_KEYS = ("channels",)
FEATURE_KEYS = ("list_in", "signup_reactions", "threads", "chat")  # each turns a feature on in the channel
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
    chat: bool = False


def check_keys(where: str, item: dict, allowed: tuple[str, ...]) -> None:
    """Reject keys we don't know, so a typo fails loudly instead of quietly turning a feature off."""
    unknown = [k for k in item if k not in allowed]
    if unknown:
        raise ValueError(f"{where}: unknown key {', '.join(map(json.dumps, unknown))} "
                         f"(expected {', '.join(map(json.dumps, allowed))})")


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
    for key in ("signup_reactions", "threads", "chat"):
        if type(item.get(key, False)) is not bool:
            raise ValueError(f'{where}: "{key}" must be true or false')
    channel = ChannelConfig(item["id"], name, tuple(list_in), item.get("signup_reactions", False),
                            item.get("threads", False), item.get("chat", False))
    if not (channel.list_in or channel.signup_reactions or channel.threads or channel.chat):
        raise ValueError(f"{where} turns nothing on: give it {', '.join(map(json.dumps, FEATURE_KEYS))}")
    return channel


def read_config_file(path: Path) -> tuple[ChannelConfig, ...]:
    """The "channels" entries of the JSON file. Raises ValueError with a readable message if it's missing or invalid."""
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
    return channels


@dataclass(frozen=True)
class ChatSettings:
    """The chat feature's environment variables. Used only when some channel has "chat" on."""

    api_key: str = ""
    model: str = "claude-haiku-5-5"
    context_tokens: int = 6000  # roughly how much of the conversation to send with each question
    gap_minutes: float = 60  # a pause this long starts a new conversation: older messages aren't sent
    daily_limit: int = 200  # answers per day across all channels (UTC days); 0 for no limit
    prompt: str = ""  # extra instructions from CHAT_PROMPT_FILE, e.g. a persona


@dataclass(frozen=True)
class Config:
    token: str
    channels: tuple[ChannelConfig, ...]
    preview_lines: int = 3
    history_limit: int | None = None
    keep_seconds: float = 4 * 3600  # how long an event stays listed after it starts
    chat: ChatSettings = ChatSettings()

    def lists(self) -> dict[int, tuple[int, ...]]:
        """List channel -> the source channels it collects, in the order they appear in the config."""
        lists: dict[int, list[int]] = {}
        for channel in self.channels:
            for list_id in channel.list_in:
                lists.setdefault(list_id, []).append(channel.id)
        return {list_id: tuple(sources) for list_id, sources in lists.items()}

    def channels_with(self, feature: str) -> tuple[int, ...]:
        """The channels where a feature ("signup_reactions", "threads" or "chat") is on, in config order."""
        return tuple(c.id for c in self.channels if getattr(c, feature))


def load_config() -> Config:
    # Real environment variables win over .env, so Docker's env_file and `docker run -e` behave as expected.
    load_dotenv(".env")
    if not os.getenv("DISCORD_TOKEN"):
        sys.exit("Missing required setting DISCORD_TOKEN (set it in the environment or in .env)")
    try:
        channels = read_config_file(Path(os.getenv("CONFIG_FILE") or "config.json"))
    except ValueError as e:
        sys.exit(str(e))
    history = os.getenv("HISTORY_LIMIT", "").strip()
    try:
        chat = load_chat_settings() if any(c.chat for c in channels) else ChatSettings()
    except ValueError as e:
        sys.exit(str(e))
    return Config(
        token=os.environ["DISCORD_TOKEN"],
        channels=channels,
        preview_lines=int(os.getenv("PREVIEW_LINES", "3")),
        history_limit=int(history) if history else None,
        keep_seconds=float(os.getenv("KEEP_AFTER_START_HOURS", "4")) * 3600,
        chat=chat,
    )


def load_chat_settings() -> ChatSettings:
    """The CHAT_* variables. Raises ValueError with a readable message if the key or the prompt file is missing."""
    api_key = os.getenv("ANTHROPIC_API_KEY", "").strip()
    if not api_key:
        raise ValueError('A channel has "chat" on but ANTHROPIC_API_KEY is missing (set it in the environment or in '
                         '.env), or turn "chat" off')
    prompt = ""
    prompt_file = os.getenv("CHAT_PROMPT_FILE", "").strip()
    if prompt_file:
        try:
            prompt = Path(prompt_file).read_text(encoding="utf-8-sig").strip()
        except (OSError, UnicodeDecodeError) as e:  # a directory too: Docker mounts one for a missing file
            raise ValueError(f"Can't read CHAT_PROMPT_FILE {Path(prompt_file).resolve()}: {e}") from e
    defaults = ChatSettings()
    return ChatSettings(
        api_key=api_key,
        model=os.getenv("CHAT_MODEL", "").strip() or defaults.model,
        context_tokens=int(os.getenv("CHAT_CONTEXT_TOKENS") or defaults.context_tokens),
        gap_minutes=float(os.getenv("CHAT_GAP_MINUTES") or defaults.gap_minutes),
        daily_limit=int(os.getenv("CHAT_DAILY_LIMIT") or defaults.daily_limit),
        prompt=prompt,
    )
