"""Tests for loading config.json and the environment (settings.py). Run with: pytest"""

import json
import os
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from toadbot import settings
from toadbot.settings import ChannelConfig, Config, load_config, read_config_file

SOURCE = {"id": 1, "list_in": [2]}


@pytest.fixture
def load_file(tmp_path):
    """read_config_file's channels, from a file holding `data` (str written as-is, else JSON), or no file if None."""

    def load_file(data):
        path = tmp_path / "config.json"
        if data is not None:
            path.write_text(data if isinstance(data, str) else json.dumps(data), encoding="utf-8")
        return read_config_file(path).channels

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
        {"id": 7, "delete_past_forwards": True, "close_past_threads": 4.5},
        {"id": 8, "threads": True, "delete_past_forwards": 3, "close_past_threads": True},
        {"id": 9, "close_past_threads": False, "delete_past_forwards": 1},
    ])
    assert channels == (
        ChannelConfig(1, "scheduling", (2, 4), signup_reactions=True, threads=True),
        ChannelConfig(3, list_in=(4,)),
        ChannelConfig(5, signup_reactions=True),
        ChannelConfig(6, threads=True),
        ChannelConfig(7, delete_past_forwards=2, close_past_threads=4.5),  # true: the default hours
        ChannelConfig(8, threads=True, delete_past_forwards=3, close_past_threads=4),
        ChannelConfig(9, delete_past_forwards=1),
    )
    config = Config("x", channels)
    assert config.lists() == {2: (1,), 4: (1, 3)}  # a source can feed several lists, a list collect several sources
    assert config.channels_with("signup_reactions") == (1, 5)
    assert config.channels_with("threads") == (1, 6, 8)
    assert config.hours("delete_past_forwards") == {7: 2, 8: 3, 9: 1}
    assert config.hours("close_past_threads") == {7: 4.5, 8: 4}


@pytest.mark.parametrize("data, message", [
    ([SOURCE, {"id": 2, "threads": True}], "list channel .* can't have an entry of its own: 2"),
    ([{"id": 1, "list_in": [1]}], "can't have an entry of its own: 1"),
    ([SOURCE, {"id": 1, "threads": True}], "more than one entry .*: 1"),
    ([{"id": 1, "list_in": [2, 2]}], "names a channel more than once"),
    ([{"id": 1}], "entry 1 turns nothing on"),
    ([{"id": 1, "threads": False, "list_in": []}], "entry 1 turns nothing on"),
    ([{"id": 1, "delete_past_forwards": False}], "entry 1 turns nothing on"),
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
    ([{"id": 1, "delete_past_forwards": "yes"}], '"delete_past_forwards" must be a number of hours .* like 2'),
    ([{"id": 1, "delete_past_forwards": 0}], '"delete_past_forwards" must be a number of hours'),
    ([{"id": 1, "close_past_threads": -4}], '"close_past_threads" must be a number of hours .* like 4'),
    ([{"id": 1, "close_past_threads": "4"}], '"close_past_threads" must be a number of hours'),
    ([{"id": 1, "close_past_threads": float("nan")}], '"close_past_threads" must be a number of hours'),
    ([{"id": 1, "delete_past_forwards": float("inf")}], '"delete_past_forwards" must be a number of hours'),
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
    other.write_text(json.dumps({"channels": [{"id": 3, "threads": True}], "timezone": "UTC"}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("CONFIG_FILE", str(other))
    loaded = load_config()
    assert loaded.channels == (ChannelConfig(3, threads=True),) and loaded.timezone == ZoneInfo("UTC")


def test_example_config_is_valid():
    """config.example.json is what people copy: it must load."""
    example = Path(__file__).resolve().parent.parent / "config.example.json"
    assert read_config_file(example)


# --- pat_emotes ---

def read_pats(tmp_path, data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"channels": [SOURCE], **data}), encoding="utf-8")
    return read_config_file(path).pat_emotes


def test_pat_emotes_default_to_toadpat(tmp_path):
    assert read_pats(tmp_path, {}) == ("ToadPat",)


@pytest.mark.parametrize("emotes", [[], ["ToadPat", ":thumbsup:", "👍", "<:ToadPat:123>"]])
def test_pat_emotes_are_read(tmp_path, emotes):
    assert read_pats(tmp_path, {"pat_emotes": emotes}) == tuple(emotes)  # [] turns pats off


@pytest.mark.parametrize("emotes, message", [
    ("ToadPat", "must be a list"),
    ([123], "must be a list"),
    (["toad pat"], 'has "toad pat", which isn.t an emote'),
    ([""], "isn't an emote"),
])
def test_invalid_pat_emotes(tmp_path, emotes, message):
    with pytest.raises(ValueError, match=message):
        read_pats(tmp_path, {"pat_emotes": emotes})


# --- timezone ---

def read_zone(tmp_path, data):
    path = tmp_path / "config.json"
    path.write_text(json.dumps({"channels": [SOURCE], **data}), encoding="utf-8")
    return read_config_file(path).timezone


def test_timezone_defaults_to_the_us_west_coast(tmp_path):
    assert read_zone(tmp_path, {}) == ZoneInfo("America/Los_Angeles")


@pytest.mark.parametrize("name", ["Europe/Rome", "UTC", "America/New_York"])
def test_timezone_is_read(tmp_path, name):
    assert read_zone(tmp_path, {"timezone": name}) == ZoneInfo(name)


@pytest.mark.parametrize("name, message", [
    (-8, "must be a time zone name in quotes"),
    (None, "must be a time zone name in quotes"),
    ("PST8", '"PST8" isn.t a known time zone'),
    ("Pacific", "isn't a known time zone"),
    ("", "isn't a known time zone"),
    ("../etc/passwd", "isn't a known time zone"),
])
def test_invalid_timezone(tmp_path, name, message):
    with pytest.raises(ValueError, match=message):
        read_zone(tmp_path, {"timezone": name})


@pytest.mark.parametrize("error", [IsADirectoryError, PermissionError])
def test_a_region_is_not_a_timezone_on_older_pythons(tmp_path, monkeypatch, error):
    """Before 3.12, ZoneInfo("Pacific") raises the OS's error for opening a folder of zones."""
    def zone_info(name):
        raise error(name)
    monkeypatch.setattr(settings, "ZoneInfo", zone_info)
    with pytest.raises(ValueError, match='"Pacific" isn.t a known time zone'):
        read_zone(tmp_path, {"timezone": "Pacific"})


@pytest.mark.parametrize("data", [{}, {"timezone": "Europe/Rome"}])
def test_no_time_zone_data_says_so(tmp_path, monkeypatch, data):
    def zone_info(name):
        raise settings.ZoneInfoNotFoundError(name)
    monkeypatch.setattr(settings, "ZoneInfo", zone_info)
    monkeypatch.setattr(settings, "available_timezones", set)
    with pytest.raises(ValueError, match="no time zone data .* pip install -r requirements.txt"):
        read_zone(tmp_path, data)
