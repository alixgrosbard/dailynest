"""Defect 2 (2026-06-10 QA spot-check): raw HTML entities rendered as text.

Real production sightings:
  - '&rarr;' shows literally in the Tips section
  - '&#x27;' shows in an item title ("Central's")
  - '&rsquo;' shows in the footer

Durable rule: unescape HTML entities ONCE on text entering from emails/AI
(titles, tasks, descriptions), and never write literal entities into
customer-facing copy that may later be escaped — write the real character.
"""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


# ---------- titles (the "Central&#x27;s" sighting) ----------

def test_sanitize_title_unescapes_entities():
    assert DigestSender._v2_sanitize_title("Central&#x27;s Spring Fair") == \
        "Central's Spring Fair"
    # double-escaped input (stored after one prior escape) also heals
    assert DigestSender._v2_sanitize_title("Central&amp;#x27;s Spring Fair") == \
        "Central's Spring Fair"
    assert DigestSender._v2_sanitize_title("Drop-off &rarr; Pickup notes") == \
        "Drop-off → Pickup notes"


def test_event_row_title_no_double_escaped_apostrophe():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        row = s._v2_render_event_row(
            {'title': "Central&#x27;s Spring Fair", 'date': '2026-06-21',
             'child': 'Jack'})
        assert '&amp;#x27;' not in row, 'double-escaped apostrophe reached the reader'
        assert "Central&#x27;s Spring Fair" in row  # the correctly single-escaped form
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- description subtitle ----------

def test_why_subtitle_unescapes_description_entities():
    desc = ("Don&rsquo;t forget to bring sunscreen and a water bottle for "
            "the field trip on Friday morning.")
    out = DigestSender._v2_why_subtitle({'title': 'Field Trip', 'description': desc})
    assert '&amp;rsquo;' not in out, 'literal &rsquo; reached the reader'
    assert 'Don’t' in out


# ---------- Tips section (the '&rarr;' sighting) ----------

def test_tips_callout_uses_real_arrow_character():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)  # fresh user: age < 3 days, zero recipients
        html = s._v2_render_share_load_top_callout()
        assert html, 'callout should render for a fresh zero-recipient user'
        assert '&rarr;' not in html, 'entity in copy can double-escape; use the char'
        assert '→' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------- footer (the '&rsquo;' sighting) ----------

def test_footer_uses_real_apostrophe_character():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        s._render_variant = 'new'  # fleet-live layout carries the apostrophe line
        parsed = {'summary': '', 'events': [], 'action_items': [],
                  'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
        html = s._generate_html_v2(parsed, email_count=0)
        assert '&rsquo;' not in html, 'literal entity in footer copy'
        # The apostrophe-bearing footer line is now the Hide instruction — the
        # italic "We'll learn from it." sign-off was stripped 2026-07-28. This
        # still guards that footer copy renders a real apostrophe, not &rsquo;.
        assert "Hide anything that isn't yours." in html
        assert 'learn from it' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
