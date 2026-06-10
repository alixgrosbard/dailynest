"""Nested logistics ('_attached_actions') must render on BOTH row types.

The Tier B semantic-reconcile pass nests a to-do under its parent by appending it
to the parent's `_attached_actions`. The event-row renderer already shows these as
a 'To do: …' line — but the ACTION-row renderer did not, so when the pass nested a
to-do under a parent that renders as an action row, the nested logistics vanished
from the digest (Benny's party, 2026-06-09). These tests pin that a nested action
is visible no matter which row type the parent renders as.
"""

import os
import shutil
import tempfile

import pytest

from digest_sender import DigestSender
from database import Database
from unittest.mock import MagicMock


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/aa_test.db")
    uid = db.create_user("aa@example.com", "g-aa", "AA User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


_CHILD = [{"task": "Arrive at the party promptly at 10:30am", "deadline": "2026-06-11"}]


def test_event_row_shows_nested_action(sender):
    ev = {"title": "Benny's birthday party", "child": "Jack",
          "start_time": "2026-06-11", "_attached_actions": list(_CHILD)}
    html = sender._v2_render_event_row(ev)
    assert "Arrive" in html and "10:30" in html


def test_action_row_shows_nested_action(sender):
    # The regression: a to-do nested under an action-row parent must still show.
    act = {"task": "Decide whether to use the drop-off option", "child": "Jack",
           "deadline": "2026-06-11", "_attached_actions": list(_CHILD)}
    html = sender._v2_render_action_row(act)
    assert "Arrive" in html and "10:30" in html


def test_action_row_no_attached_is_unchanged(sender):
    act = {"task": "RSVP for the spring concert", "child": "Mia",
           "deadline": "2026-06-12"}
    html = sender._v2_render_action_row(act)
    assert "To do:" not in html      # nothing nested -> no nested-logistics line
    assert "RSVP" in html
