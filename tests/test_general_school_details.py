"""
The General School section is a compact, read-only list. Founder asked
(2026-06-06) for a "Details" link on each row that behaves exactly like the
"See email" affordance everywhere else in the digest — it opens the source
email (the single most-clicked thing in the digest). Read-only, inline, so the
block stays compact. Rows with no captured source email render without a link.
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


class TestGeneralSchoolDetails:
    def test_item_with_source_email_gets_details_link(self, sender):
        items = [{"title": "Field Day", "date": "2026-06-12", "child": "Family",
                  "gmail_id": "abc123"}]
        html = sender._v2_render_one_gs_block(items, None)
        assert "/email/abc123" in html          # links to our See-email route
        assert ">Details<" in html              # labelled "Details"
        assert "Field Day" in html              # title still rendered

    def test_source_email_id_field_also_works(self, sender):
        # Persisted rows often carry the id under `source_email_id`, not `gmail_id`.
        items = [{"title": "Picture Day", "date": "2026-06-14", "child": "Family",
                  "source_email_id": "xyz789"}]
        html = sender._v2_render_one_gs_block(items, None)
        assert "/email/xyz789" in html
        assert ">Details<" in html

    def test_item_without_source_email_has_no_link(self, sender):
        items = [{"title": "Lost and Found reminder", "child": "Family"}]
        html = sender._v2_render_one_gs_block(items, None)
        assert "Lost and Found reminder" in html
        assert ">Details<" not in html
        assert "/email/" not in html
