"""
The General School section is a compact, read-only list. Founder asked
(2026-06-05) for an "Add" button on each item so a school-wide event can go
straight onto the calendar — parity with every other event row, which has a
"+ Calendar" affordance.
"""

import tempfile
import shutil
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/gs_test.db")
    uid = db.create_user("gs@example.com", "g-gs", "GS Parent")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


class TestGeneralSchoolAdd:
    def test_dated_item_gets_calendar_add_link(self, sender):
        items = [{"title": "Field Day", "date": "2026-06-12", "child": "Family"}]
        html = sender._v2_render_one_gs_block(items, None)
        assert "calendar.google.com" in html      # it's a real add-to-calendar link
        assert ">Add<" in html or ">Add</a>" in html  # labelled "Add"
        assert "Field Day" in html                 # title still rendered

    def test_undated_item_renders_without_a_broken_link(self, sender):
        # No date -> a calendar add would be meaningless; row still shows.
        items = [{"title": "Lost and Found reminder", "child": "Family"}]
        html = sender._v2_render_one_gs_block(items, None)
        assert "Lost and Found reminder" in html
        assert "calendar.google.com" not in html
