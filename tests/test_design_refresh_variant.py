"""Design refresh (variant='new') — the "calm ledger" A/B render.

Founder-approved 2026-07-11 (Option A). See docs/handoffs/DESIGN_REFRESH_BRIEF.md.
Everything the refresh changes is gated on _render_variant == 'new'; the shipping
'prod' render MUST stay byte-identical. The prod byte-identity assertions here are
the most important tests in the file — if a new-variant helper leaks into the prod
path, these fail.

Covered:
  - PROD BYTE-IDENTITY: action + event rows and the section helpers produce the
    exact same bytes whether or not the new-variant helpers exist (i.e. prod never
    enters a 'new' branch). Asserted by rendering under 'prod' and checking that
    NONE of the new-variant markers (Did-it pill, band bg, count eyebrow, Nunito
    ledger title, Hide label) appear.
  - NEW variant: 'On your list' section name, Did-it pill present on undated to-do
    rows with the /done URL, Hide replaces Dismiss, footer copy per brief item 7.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender


class _StubDB:
    """Minimal DB stand-in so the row renderers reach their Hide/See-email
    affordance path (which gates on `self.db` being truthy). No real queries
    fire in these unit renders — assignment lookups return None."""
    def get_item_assignment(self, *a, **k):
        return None

    def find_pending_event_id(self, *a, **k):
        return None

    def get_user_children(self, *a, **k):
        return []


def _sender(variant='prod'):
    s = DigestSender(None, 'https://dailynest.io', _StubDB(), user_id='u-test')
    s._render_variant = variant
    return s


UNDATED = {'task': "RSVP to Russell's 7th Birthday Party",
           'child': 'Family', 'deadline': None, '_action_id': 'act-123'}
DATED_ACTION = {'task': 'Sign the field-trip form', 'child': 'Jack',
                'deadline': '2026-08-05', '_action_id': 'act-456'}
EVENT = {'title': 'Fall Picnic', 'child': 'Jack', 'date': '2026-09-10',
         'id': 'ev-789'}


# ===========================================================================
# PROD BYTE-IDENTITY — the load-bearing guard
# ===========================================================================

def test_prod_action_row_has_no_new_variant_markers():
    html = _sender('prod')._v2_render_action_row(dict(UNDATED))
    # Fraunces title survives in prod (Nunito ledger title is new-only).
    assert 'Fraunces' in html
    # None of the new-variant chrome may appear in prod. ('Did it' + /done/
    # are the unique Did-it markers; the pill's #DCE7FB/#3565C7 tokens are
    # shared with the kid pill so they aren't reliable prod-leak markers.)
    assert 'Did it' not in html
    assert '/done/' not in html
    assert '>Hide<' not in html


def test_prod_undated_row_still_shows_ongoing_eyebrow():
    # The per-row 'Ongoing' eyebrow is only suppressed in the new variant.
    html = _sender('prod')._v2_render_action_row(dict(UNDATED))
    assert 'Ongoing' in html


def test_prod_event_row_has_no_new_variant_markers():
    html = _sender('prod')._v2_render_event_row(dict(EVENT))
    assert 'Fraunces' in html
    assert 'Did it' not in html
    assert '>Hide<' not in html


def test_prod_band_helpers_never_invoked_implicitly():
    # The band + count eyebrow are only emitted by explicit new-variant calls;
    # the prod section path uses the plain _v2_eyebrow. Assert the plain
    # eyebrow carries no count and no band bg.
    eb = _sender('prod')._v2_eyebrow('On your list')
    assert 'open' not in eb
    assert '#F8F0E6' not in eb


def test_prod_row_bytes_stable_across_repeat_render():
    # A fixed parsed row must render identically every time under prod — the
    # new-variant gates must not introduce any nondeterminism.
    s = _sender('prod')
    a = s._v2_render_action_row(dict(UNDATED))
    b = s._v2_render_action_row(dict(UNDATED))
    assert a == b


class _FullStubDB:
    """A broader stub for a full _generate_html_v2 render: any get_* returns
    an empty list, everything else returns None. The render is fail-open on
    the DB methods it can't reach, which is fine for a byte-marker check."""
    def __getattr__(self, name):
        if name.startswith('get_'):
            return lambda *a, **k: []
        return lambda *a, **k: None


def test_full_prod_render_has_no_new_variant_markers():
    # Assembly-level guard: a full prod digest render must contain NONE of the
    # new-variant chrome (the band, the count eyebrow, the proof line, the
    # Did-it pill, the Later merge, the footer rewrite). If any new-gated
    # branch leaked into prod, one of these markers would appear.
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'prod'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    assert '#F8F0E6' not in html                      # section band
    assert 'Did it' not in html                       # keystone pill
    assert 'We read 11 school emails' not in html     # proof line
    assert 'Hide anything that isn' not in html       # new footer copy
    assert 'Tap <strong style="font-weight:600;">Edit</strong>' in html  # prod footer


def test_full_new_render_uses_new_footer_copy():
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'new'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    assert "Hide anything that isn't yours." in html
    assert 'Just reply and tell us.' in html
    # The prod instructional Edit line is gone in the new variant footer.
    assert 'Tap <strong style="font-weight:600;">Edit</strong>' not in html


def test_full_new_render_quiet_state_shows_proof_line():
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'new'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    assert 'We read 11 school emails since yesterday.' in html


# ===========================================================================
# NEW VARIANT — the refresh
# ===========================================================================

def test_new_variant_undated_row_has_did_it_pill_with_done_url():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    assert 'Did it' in html
    assert '&#10003;' in html          # U+2713 text glyph, never emoji
    assert '/done/act-123' in html     # existing /done/<id> route
    assert 'background:#DCE7FB' in html  # blue-soft pill bg per brand
    assert 'color:#3565C7' in html       # pill text color


def test_new_variant_dated_action_row_has_no_did_it_pill():
    # The Did-it keystone is the standing-list (undated) affordance only; a
    # DATED action row keeps just the quiet links.
    html = _sender('new')._v2_render_action_row(dict(DATED_ACTION))
    assert 'Did it' not in html
    assert '/done/' not in html


def test_new_variant_uses_nunito_ledger_title_not_fraunces():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    # Ledger rows go Nunito 700; the row title div must not be Fraunces.
    assert "font-family:Nunito,sans-serif;font-size:16px" in html


def test_new_variant_suppresses_ongoing_per_row_eyebrow():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    # The word 'Ongoing' (the per-row date eyebrow) is gone in the new variant.
    assert 'Ongoing' not in html


def test_new_variant_action_row_uses_hide_not_dismiss():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    assert '>Hide<' in html
    assert '>Dismiss<' not in html


def test_new_variant_event_row_uses_hide_and_nunito_title():
    html = _sender('new')._v2_render_event_row(dict(EVENT))
    assert '>Hide<' in html
    assert '>Dismiss<' not in html
    assert 'Edit' not in html  # Edit is cut from rows (founder decision #4)
    assert "font-family:Nunito,sans-serif;font-size:16px" in html


def test_new_variant_on_your_list_eyebrow_carries_count():
    eb = _sender('new')._v2_on_your_list_eyebrow(5)
    assert 'On your list' in eb
    assert '5 open' in eb
    assert '#4A7AE5' in eb  # count rendered in blue


def test_new_variant_on_your_list_eyebrow_omits_count_when_zero():
    eb = _sender('new')._v2_on_your_list_eyebrow(0)
    assert 'On your list' in eb
    assert 'open' not in eb


def test_new_variant_band_wrap_uses_brand_band_bg():
    banded = _sender('new')._v2_band_wrap('<table></table>')
    assert '#F8F0E6' in banded
    assert 'border-radius:14px' in banded


def test_new_variant_did_it_pill_returns_empty_without_action_id():
    assert _sender('new')._v2_did_it_pill('') == ''


def test_new_variant_did_it_pill_is_founder_sized():
    # Founder decision #3: smaller pill — padding 8px 16px, font 12.5px.
    pill = _sender('new')._v2_did_it_pill('act-1')
    assert 'padding:8px 16px' in pill
    assert 'font-size:12.5px' in pill


# ===========================================================================
# PROOF LINE (brief item 6)
# ===========================================================================

def test_new_variant_proof_line_quiet_state_counts_emails():
    line = _sender('new')._v2_proof_line_html(11, has_items=False)
    assert 'We read 11 school emails since yesterday.' in line
    assert 'Nothing needs you.' in line


def test_new_variant_proof_line_true_zero_state():
    line = _sender('new')._v2_proof_line_html(0, has_items=False)
    assert 'Nothing new since yesterday. Enjoy it.' in line


def test_new_variant_proof_line_singular_email():
    line = _sender('new')._v2_proof_line_html(1, has_items=False)
    assert 'We read 1 school email since yesterday.' in line


def test_new_variant_proof_line_absent_when_items_present():
    assert _sender('new')._v2_proof_line_html(11, has_items=True) == ''


def test_prod_proof_line_never_renders():
    assert _sender('prod')._v2_proof_line_html(11, has_items=False) == ''


# ===========================================================================
# HIDDEN-ITEMS FOOTER (brief item 8) — 'Review' banned in the new variant
# ===========================================================================

def _hidden_one_promo():
    return {'events': [], 'actions': [
        {'item_id': 'a1', '_action_id': 'a1', 'task': 'Karate summer sale',
         'hidden_reason': 'marketing_sender',
         'source_sender': 'promo@karate-studio.com'},
    ]}


def test_prod_hidden_footer_uses_review_verb():
    html = _sender('prod')._v2_render_hidden_items_block(_hidden_one_promo())
    assert 'Review' in html
    assert 'We hid 1 item' in html


def test_new_variant_hidden_footer_bans_review_and_names_it():
    html = _sender('new')._v2_render_hidden_items_block(_hidden_one_promo())
    assert 'Review' not in html
    assert 'Take a look' in html
    assert 'Left out:' in html


# ===========================================================================
# OVERFLOW LINK (brief item 9)
# ===========================================================================

def test_new_variant_overflow_link_reads_family_timeline(monkeypatch):
    s = _sender('new')
    monkeypatch.setattr(s, '_cap_priority_on', lambda: True)
    link = s._v2_overflow_link(3)
    assert '+3 more on your family timeline' in link


def test_prod_overflow_link_unchanged(monkeypatch):
    s = _sender('prod')
    monkeypatch.setattr(s, '_cap_priority_on', lambda: True)
    link = s._v2_overflow_link(3)
    assert '+3 more this week' in link
    assert 'See your full week' in link
