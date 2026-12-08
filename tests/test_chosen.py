"""Tests for reading who the host chose (chosen.py) and /pingchosen. Run with: pytest"""

from types import SimpleNamespace as NS

from conftest import CUSTOM, DELETED, EVENT, HEART, SHIELD, client_for, fake_message, run_command

from toadbot import commands
from toadbot.chosen import chosen_rows, chosen_text, host_id, squad_join_text
from toadbot.reminders import reminder_text


def test_chosen_are_the_names_written_beside_each_emote():
    post = "\n".join([
        "Raid <t:1790000000:F> by <@9>", f"{SHIELD} <@1> <@!2>", HEART, f"{CUSTOM} <@2> <@3> <@2>", "note <@4>",
    ])
    rows = chosen_rows(post)
    # Open roles don't count, nor do people mentioned without an emote on their line (<@9>, <@4>: no role,
    # mentioned for another reason), nor repeats on one line; <@!id> is a mention too.
    assert rows == [(SHIELD, [1, 2]), (CUSTOM, [2, 3])]
    text = reminder_text(1790000000, rows, host=9)
    assert text.splitlines()[1:] == [f"{SHIELD} <@1> <@2>", f"{CUSTOM} <@2> <@3>", "Host: <@9>"]
    assert "<t:1790000000:R>" in text
    assert chosen_text(rows) == f"{SHIELD} <@1> <@2>\n{CUSTOM} <@2> <@3>"  # no host line without a host


def test_the_host_is_the_posts_author_unless_a_bot_posted_it():
    assert host_id(fake_message(EVENT)) == 7
    assert host_id(NS(author=NS(id=7, bot=True))) is None


# --- /pingchosen ---

def run_pingchosen(post, parent_id=1, name=None):
    """Run /pingchosen in the thread of `post`, in source channel 1 unless `parent_id` says otherwise."""
    client, _ = client_for((1, 2))
    return run_command(client, commands.ping_chosen, NS(id=5, parent_id=parent_id), post, name)


def test_pingchosen_with_a_name_adds_a_sqjoin_line_to_copy():
    (text, _), = run_pingchosen(fake_message(f"{EVENT}\n{SHIELD} <@1>", mid=5), name="Toad Commander")
    assert text == f"{SHIELD} <@1>\nHost: <@7>\n```\n/sqjoin Toad Commander\n```"
    # A name can't break out of the block.
    assert squad_join_text("Bad```Name\nx.1234") =="```\n/sqjoin BadName x.1234\n```"


def test_pingchosen_pings_the_chosen_and_the_host():
    (text, kwargs), = run_pingchosen(fake_message(f"{EVENT}\n{SHIELD} <@1>\n{HEART}", mid=5))
    assert text == f"{SHIELD} <@1>\nHost: <@7>"
    assert kwargs["allowed_mentions"].users is True  # the client's default pings no one


def test_pingchosen_with_no_one_chosen_says_so_privately():
    deleted, (text, kwargs) = run_pingchosen(fake_message(f"{EVENT}\n{SHIELD}\n{HEART}", mid=5))
    # The deferred reply is public: it's deleted first, or Discord would show the error to everyone.
    assert deleted == (DELETED, {}) and "No one is chosen" in text and kwargs == {"ephemeral": True}


def test_pingchosen_outside_an_event_thread_is_refused():
    (text, kwargs), = run_pingchosen(fake_message(EVENT, mid=5), parent_id=8)
    assert text == commands.NOT_AN_EVENT_THREAD and kwargs == {"ephemeral": True}
