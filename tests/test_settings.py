"""Tests for loading config.json and the environment (settings.py). Run with: pytest"""

import json
import os

import pytest

from haskhabot.settings import MappingConfig, group_by_list, load_config, read_config_file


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
    """Just the mappings, from a file whose "mappings" is `data`."""
    return lambda data: load_file({"mappings": data})[0]

# --- config.json ---

def test_valid_file(load):
    assert load([{"source": 1, "list": 2}, {"source": 3, "list": 4}]) == (MappingConfig(1, 2), MappingConfig(3, 4))


def test_sources_and_lists_can_be_shared(load):
    # one source feeding two lists, and one list collecting two sources
    data = [{"source": 1, "list": 2}, {"source": 1, "list": 3}, {"source": 4, "list": 3}]
    pairs = load(data)
    assert pairs == (MappingConfig(1, 2), MappingConfig(1, 3), MappingConfig(4, 3))
    assert group_by_list(pairs) == {2: (1,), 3: (1, 4)}


@pytest.mark.parametrize("data, message", [
    ([{"source": 1, "list": 2}, {"source": 2, "list": 3}], "used as both: 2"),
    ([{"source": 1, "list": 1}], "used as both: 1"),
    ([{"source": 1, "list": 2}, {"source": 1, "list": 2}], "more than once: 1 → 2"),
])
def test_invalid_combinations(load, data, message):
    with pytest.raises(ValueError, match=message):
        load(data)


@pytest.mark.parametrize("data, message", [
    ({"source": 1, "list": 2}, "non-empty \"mappings\" list"),
    ([], "non-empty \"mappings\" list"),
    ([{"source": 1, "list": 2}, {"source": 3}], "entry 2"),
    ([{"source": "1", "list": "2"}], "entry 1"),  # quoted IDs
])
def test_invalid_mappings(load, data, message):
    with pytest.raises(ValueError, match=message):
        load(data)


@pytest.mark.parametrize("data, message", [
    ("{[", "not valid JSON"),
    ([{"source": 1, "list": 2}], 'object with a non-empty "mappings"'),  # the old bare-list format
    ({"reaction_channels": [1]}, 'object with a non-empty "mappings"'),
])
def test_invalid_file(load_file, data, message):
    with pytest.raises(ValueError, match=message):
        load_file(data)


def test_utf8_bom_accepted(load_file):
    assert load_file("﻿" + json.dumps({"mappings": [{"source": 1, "list": 2}]}))[0] == (MappingConfig(1, 2),)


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
    ({"mappings": [{"source": 1, "list": 2}], "reaction_channel": []}, 'unknown key "reaction_channel"'),
    ({"mapping": [{"source": 1, "list": 2}]}, 'unknown key "mapping"'),
    ({"mappings": [{"source": 1, "list": 2, "lsit": 3}]}, 'mappings entry 1: unknown key "lsit"'),
])
def test_unknown_keys_are_rejected(load_file, data, message):
    with pytest.raises(ValueError, match=message):
        load_file(data)


def test_load_config_reads_from_the_working_directory(tmp_path, monkeypatch):
    (tmp_path / ".env").write_text("DISCORD_TOKEN=abc\n", encoding="utf-8")
    (tmp_path / "config.json").write_text(json.dumps({"mappings": [{"source": 1, "list": 2}]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    for name in ("DISCORD_TOKEN", "CONFIG_FILE"):
        monkeypatch.delenv(name, raising=False)
    try:
        loaded = load_config()
    finally:
        os.environ.pop("DISCORD_TOKEN", None)  # load_dotenv set it outside monkeypatch's control
    assert loaded.token == "abc" and loaded.mappings == (MappingConfig(1, 2),)


def test_config_file_env_var_picks_the_file(tmp_path, monkeypatch):
    other = tmp_path / "elsewhere.json"
    other.write_text(json.dumps({"mappings": [{"source": 3, "list": 4}]}), encoding="utf-8")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DISCORD_TOKEN", "abc")
    monkeypatch.setenv("CONFIG_FILE", str(other))
    assert load_config().mappings == (MappingConfig(3, 4),)

# --- reaction_channels ---

MAPPING = {"source": 1, "list": 2}


@pytest.mark.parametrize("extra, expected", [
    ({}, None),  # unset: react in the sources
    ({"reaction_channels": []}, ()),  # explicitly none
    ({"reaction_channels": [1, 9, 9]}, (1, 9)),
])
def test_reaction_channels(load_file, extra, expected):
    assert load_file({"mappings": [MAPPING], **extra})[1] == expected


@pytest.mark.parametrize("value, message", [
    ("1", "list of integer"),
    (["1"], "list of integer"),
    ([True], "list of integer"),
    ([2], "list channel can't get signup reactions: 2"),
])
def test_invalid_reaction_channels(load_file, value, message):
    with pytest.raises(ValueError, match=message):
        load_file({"mappings": [MAPPING], "reaction_channels": value})
