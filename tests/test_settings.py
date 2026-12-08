"""Tests for loading config.json and the environment (settings.py). Run with: pytest"""

import json
import os
from pathlib import Path

import pytest

from toadbot.settings import ChannelConfig, ChatSettings, Config, load_config, read_config_file

SOURCE = {"id": 1, "list_in": [2]}


@pytest.fixture
def load_file(tmp_path):
    """read_config_file against a file holding `data` (str written as-is, else JSON), or no file if None."""

    def load_file(data):
        path = tmp_path / "config.json"
        if data is not None:
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return read_config_file(path)

    return load_file


@pytest.fixture
def load(load_file):
    """The channels, from a file whose "channels" is `data`."""
    return lambda data: load_file({"channels": data})


# --- config.json ---

def test_valid_file(load):
    channels = load([
        {"id": 1, "name": "scheduling", "list_in": [2, 4], "signup_reactions": True, "threads": True},
        {"id": 3, "list_in": [4]},
        {"id": 5, "signup_reactions": True, "threads": False},
        {"id": 6, "threads": True},
        {"id": 7, "chat": True},
    ])
    assert channels == (
        ChannelConfig(1, "scheduling", (2, 4), signup_reactions=True, threads=True),
        ChannelConfig(3, list_in=(4,)),
        ChannelConfig(5, signup_reactions=True),
        ChannelConfig(6, threads=True),
        ChannelConfig(7, chat=True),
    )
    config = Config("x", channels)
    assert config.lists() == {2: (1,), 4: (1, 3)}  # a source can feed several lists, a list collect several sources
    assert config.channels_with("signup_reactions") == (1, 5)
    assert config.channels_with("threads") == (1, 6)
    assert config.channels_with("chat") == (7,)


@pytest.mark.parametrize("data, message", [
    ([SOURCE, {"id": 2, "threads": True}], "list channel .* can't have an entry of its own: 2"),
    ([{"id": 1, "list_in": [1]}], "can't have an entry of its own: 1"),
    ([SOURCE, {"id": 1, "threads": True}], "more than one entry .*: 1"),
    ([{"id": 1, "list_in": [2, 2]}], "names a channel more than once"),
    ([{"id": 1}], "entry 1 turns nothing on"),
    ([{"id": 1, "threads": False, "list_in": []}], "entry 1 turns nothing on"),
])
def test_invalid_combinations(load, data, message):
    with pytest.raises(ValueError, match=message):
        load(data)


@pytest.mark.parametrize("data, message", [
    (SOURCE, 'non-empty "channels" list'),
    ([], 'non-empty "channels" list'),
    ([SOURCE, {"list_in": [3]}], 'entry 2 needs an integer "id"'),
    ([{"id": "1", "list_in": [2]}], 'entry 1 needs an integer "id"'),  # quoted ID
    ([{"id": True, "list_in": [2]}], 'entry 1 needs an integer "id"'),
    ([{"id": 1, "list_in": 2}], '"list_in" must be a list of integer'),
    ([{"id": 1, "list_in": ["2"]}], '"list_in" must be a list of integer'),
    ([{"id": 1, "threads": "yes"}], '"threads" must be true or false'),
    ([{"id": 1, "signup_reactions": 1}], '"signup_reactions" must be true or false'),
    ([{"id": 1, "chat": "on"}], '"chat" must be true or false'),
    ([{"id": 1, "name": 5, "threads": True}], '"name" must be text'),
])
def test_invalid_entries(load, data, message):
    with pytest.raises(ValueError, match=message):
        load(data)


@pytest.mark.parametrize("data, message", [
    ("{[", "not valid JSON"),
    ([SOURCE], 'object with a non-empty "channels"'),
    ({"mappings": [{"source": 1, "list": 2}]}, 'old format: "mappings" and "reaction_channels" were replaced'),
    ({"reaction_channels": [1]}, "old format"),
])
def test_invalid_file(load_file, data, message):
    with pytest.raises(ValueError, match=message):
        load_file(data)


def test_utf8_bom_accepted(load_file):
    assert load_file("﻿" + json.dumps({"channels": [SOURCE]})) == (ChannelConfig(1, list_in=(2,)),)


def test_unreadable_path_is_a_readable_error(tmp_path):
    # Docker creates a directory when bind-mounting a host file that doesn't exist.
    path = tmp_path / "config.json"
    path.mkdir()
    with pytest.raises(ValueError, match="Can't read"):
        read_config_file(path)


def test_missing_file_is_an_error(load_file):
    with pytest.raises(ValueError, match="config.json not found: copy config.example.json"):
        load_file(None)


@pytest.mark.parametrize("data, message", [
    ({"channels": [SOURCE], "channel": []}, 'unknown key "channel"'),
    ({"channel": [SOURCE]}, 'unknown key "channel"'),
    ({"channels": [{"id": 1, "list_in": [2], "thread": True}]}, 'channels entry 1: unknown key "thread"'),
])
def test_unknown_keys_are_rejected(load_file, data, message):
    with pytest.raises(ValueError, match=message):
        load_file(data)


def test_load_config_reads_from_the_working_directory(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("DISCORD_TOKEN=abc\n", encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"channels": [SOURCE]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name in ("DISCORD_TOKEN", "CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    try:
        loaded = load_config()
    finally:
        os.environ.pop("DISCORD_TOKEN", None)  # load_dotenv set it outside monkeypatch's control
    assert loaded.token == "abc" and loaded.channels == (ChannelConfig(1, list_in=(2,)),)


def test_config_file_env_var_picks_the_file(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere.json"
    other.write_text(json.dumps({"channels": [{"id": 3, "threads": True}]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("CONFIG_FILE", str(other))
    assert load_config().channels == (ChannelConfig(3, threads=True),)


def test_example_config_is_valid():
    """config.example.json is what people copy: it must load."""
    example = Path(__file__).resolve().parent.parent / "config.example.json"
    assert read_config_file(example)


# --- chat settings ---

CHAT_VARS = ("ANTHROPIC_API_KEY", "CHAT_MODEL", "CHAT_CONTEXT_TOKENS", "CHAT_GAP_MINUTES", "CHAT_DAILY_LIMIT",
             "CHAT_PROMPT_FILE")


@pytest.fixture
def chat_config(tmp_path, monkeypatch):
    """load_config() with one chat channel and the given environment variables (and no .env)."""
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"channels": [{"id": 1, "chat": True}]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("CONFIG_FILE", str(path))

    def chat_config(**env):
        for name in CHAT_VARS:
            monkeypatch.delenv(name, raising=False)
        for name, value in env.items():
            monkeypatch.setenv(name, value)
        return load_config().chat

    return chat_config


def test_chat_settings_have_defaults(chat_config):
    assert chat_config(ANTHROPIC_API_KEY="k") == ChatSettings(api_key="k")


def test_chat_settings_from_the_environment(chat_config, tmp_path):
    (tmp_path / "prompt.txt").write_text("﻿Be a toad.\n", encoding="utf-8")  # Notepad's BOM is dropped
    assert chat_config(ANTHROPIC_API_KEY="k", CHAT_MODEL="claude-sonnet-5-5", CHAT_CONTEXT_TOKENS="9000",
                       CHAT_GAP_MINUTES="30", CHAT_DAILY_LIMIT="0", CHAT_PROMPT_FILE="prompt.txt") == ChatSettings(
        api_key="k", model="claude-sonnet-5-5", context_tokens=9000, gap_minutes=30, daily_limit=0, prompt="Be a toad.")


def test_chat_without_an_api_key_stops_the_bot(chat_config):
    with pytest.raises(SystemExit, match="ANTHROPIC_API_KEY is missing"):
        chat_config()


def test_a_missing_prompt_file_stops_the_bot(chat_config):
    with pytest.raises(SystemExit, match="Can't read CHAT_PROMPT_FILE"):
        chat_config(ANTHROPIC_API_KEY="k", CHAT_PROMPT_FILE="nope.txt")


def test_no_api_key_needed_without_chat(tmp_path, monkeypatch):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"channels": [SOURCE]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("CONFIG_FILE", str(path))
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    assert load_config().chat == ChatSettings()
