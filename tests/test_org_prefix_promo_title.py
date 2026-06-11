"""Generic promo-shaped titles must carry the org name (founder feedback,
2026-06-11). "Classes for 9 Months & Up This Summer! 😎" (Jul 6, Family)
says nothing about WHO — the sender display name (Elite Gymnastics) must
prefix it. Plus: emojis are stripped from ALL rendered titles at the
_v2_sanitize_title chokepoint (house rule: no emojis in body copy).
"""

import shutil
import tempfile
from unittest.mock import MagicMock

import pytest

from database import Database
from digest_sender import DigestSender

FOUNDER_TITLE = "Classes for 9 Months & Up This Summer! \U0001F60E"
SENDER = "Elite Gymnastics <hello@elitegymnasticsny.com>"


@pytest.fixture
def sender():
    d = tempfile.mkdtemp()
    db = Database(db_path=d + "/orgpfx_test.db")
    uid = db.create_user("orgpfx@example.com", "g-orgpfx", "Org User")
    s = DigestSender(gmail_client=MagicMock(), base_url="http://localhost:5000",
                     database=db, user_id=uid)
    yield s
    shutil.rmtree(d, ignore_errors=True)


class TestEmojiStrip:
    def test_sanitize_strips_emoji(self):
        out = DigestSender._v2_sanitize_title(FOUNDER_TITLE)
        assert "\U0001F60E" not in out
        assert out == "Classes for 9 Months & Up This Summer!"

    def test_sanitize_strips_mid_title_emoji(self):
        out = DigestSender._v2_sanitize_title("Field Day ☀️ is Friday")
        assert "☀" not in out and "️" not in out
        assert "Field Day is Friday" == out

    def test_plain_title_unchanged(self):
        assert DigestSender._v2_sanitize_title(
            "Daniel's 4th Birthday Party") == "Daniel's 4th Birthday Party"


class TestOrgPrefixHelper:
    def test_founder_exact_shape_prefixed(self, sender):
        clean = DigestSender._v2_sanitize_title(FOUNDER_TITLE)
        out = sender._v2_org_prefix_promo_title(clean, FOUNDER_TITLE, SENDER)
        assert out == "Elite Gymnastics: Classes for 9 Months & Up This Summer"

    def test_no_double_prefix(self, sender):
        title = "Elite Gymnastics Summer Classes!"
        out = sender._v2_org_prefix_promo_title(title, title, SENDER)
        assert out == title  # org token already present

    def test_already_prefixed_form_untouched(self, sender):
        title = "Elite Gymnastics: Classes for 9 Months & Up This Summer"
        out = sender._v2_org_prefix_promo_title(title, title + "!", SENDER)
        assert out == title

    def test_no_org_name_no_prefix(self, sender):
        out = sender._v2_org_prefix_promo_title(
            "Classes for 9 Months & Up This Summer!", FOUNDER_TITLE,
            "hello@elitegymnasticsny.com")  # bare address: no display name
        assert out == "Classes for 9 Months & Up This Summer!"

    def test_generic_sender_no_prefix(self, sender):
        out = sender._v2_org_prefix_promo_title(
            "Classes for 9 Months & Up This Summer!", FOUNDER_TITLE,
            "Elite Gymnastics <noreply@elitegymnasticsny.com>")
        assert "Elite Gymnastics:" not in out

    def test_non_promo_title_untouched(self, sender):
        title = "Field trip to the zoo!"
        assert sender._v2_org_prefix_promo_title(title, title, SENDER) == title

    def test_no_artifact_no_prefix(self, sender):
        # Promo cue but no trailing "!" / emoji: stay conservative.
        title = "Fall registration is open for returning families"
        assert sender._v2_org_prefix_promo_title(title, title, SENDER) == title

    def test_honoree_party_title_untouched(self, sender):
        title = "RSVP for Daniel's 4th Birthday Party!"
        assert sender._v2_org_prefix_promo_title(title, title, SENDER) == title

    def test_kid_named_title_untouched(self, sender):
        title = "Lucie is enrolled in summer classes!"
        out = sender._v2_org_prefix_promo_title(title, title, SENDER,
                                                kid="Lucie")
        assert out == title


class TestEventRowRender:
    def test_event_row_carries_org_prefix_and_no_emoji(self, sender):
        html = sender._v2_render_event_row({
            "title": FOUNDER_TITLE,
            "child": "Family",
            "date": "2026-07-06",
            "source_sender": SENDER,
        })
        assert "Elite Gymnastics: Classes for 9 Months &amp; Up This Summer" in html
        assert "\U0001F60E" not in html

    def test_event_row_no_double_prefix_on_rerender(self, sender):
        ev = {
            "title": FOUNDER_TITLE,
            "child": "Family",
            "date": "2026-07-06",
            "source_sender": SENDER,
        }
        html1 = sender._v2_render_event_row(ev)
        html2 = sender._v2_render_event_row(ev)
        assert html1.count("Elite Gymnastics:") == 1
        assert html2.count("Elite Gymnastics:") == 1
