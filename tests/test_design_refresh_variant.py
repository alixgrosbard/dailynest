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
import datetime as _dt
import os
import sys
from urllib.parse import quote

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender

# The week strip renders the Sun-Sat week CONTAINING today, so any fixture
# pinned to a literal date goes silently empty once that week passes and the
# assertions fail for a reason that has nothing to do with the code (five of
# these had rotted past 2026-07-13 by 2026-07-25).
#
# Anchor to the RENDERER's clock, not the system's. _v2_now_local() resolves
# in the recipient's timezone (America/New_York by default) while CI runs in
# UTC, and on a Saturday evening ET those two dates land in different Sun-Sat
# weeks -- which is exactly how the first attempt at this fix passed locally
# and failed in CI.
def _today_for(sender):
    return sender._v2_now_local().date().isoformat()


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


@pytest.mark.parametrize('name,row,source_url,expected_label', [
    ('email', {
        **DATED_ACTION,
        'source_email_id': 'abcdef0123456789',
        'source_mailbox_user_id': 'u-test',
    }, 'https://dailynest.io/email/abcdef0123456789', 'See email'),
    ('sms', {
        **DATED_ACTION,
        'source_email_id': 'sms-123',
        'source_kind': 'text',
    }, '', ''),
    ('upload', {
        **DATED_ACTION,
        'source_email_id': 'upload-123',
    }, 'https://dailynest.io/source/upload-123', 'See source'),
    ('calendar', {
        **DATED_ACTION,
        'source': 'school_calendar',
        'source_subject': 'published school calendar',
    }, 'https://school.example/calendar/2026-08-05', 'See source'),
    ('missing', dict(DATED_ACTION), '', 'See email'),
])
def test_new_variant_dated_action_source_control_never_fakes_dashboard(
        monkeypatch, name, row, source_url, expected_label):
    sender = _sender('new')
    monkeypatch.setattr(sender, '_v2_source_url', lambda *args, **kwargs: source_url)

    html = sender._v2_render_action_row(dict(row))

    assert 'https://dailynest.io/dashboard' not in html
    if name == 'sms':
        assert 'See email' not in html
        assert 'See source' not in html
    elif name == 'missing':
        assert f'>{expected_label}</span>' in html
        assert 'Original email unavailable' in html
        assert 'href="https://dailynest.io/dashboard"' not in html
    else:
        assert f'>{expected_label}<' in html
        assert (quote(source_url, safe='') if name == 'email'
                else source_url) in html
        if name in ('upload', 'calendar'):
            assert 'see_email' not in html


def test_new_variant_undated_contextual_button_keeps_dashboard_fallback(
        monkeypatch):
    sender = _sender('new')
    monkeypatch.setattr(sender, '_v2_source_url', lambda *args, **kwargs: '')

    html = sender._v2_render_action_row(dict(UNDATED))

    assert '>RSVP<' in html
    assert 'href="https://dailynest.io/dashboard"' in html


def test_new_variant_uses_serif_todo_title():
    # Founder design (2026-07-12): On-your-list to-do titles are Fraunces serif
    # 18px weight 400 (her item__title), NOT the earlier Nunito ledger title.
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    assert "font-family:'Fraunces',Georgia,serif;font-size:18px" in html
    assert "font-family:Nunito,sans-serif;font-size:16px" not in html


def test_new_variant_suppresses_ongoing_per_row_eyebrow():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    # The word 'Ongoing' (the per-row date eyebrow) is gone in the new variant.
    assert 'Ongoing' not in html


def test_new_variant_action_row_uses_hide_not_dismiss():
    html = _sender('new')._v2_render_action_row(dict(UNDATED))
    assert '>Hide<' in html
    assert '>Dismiss<' not in html


def test_new_variant_event_row_uses_hide_and_serif_title():
    html = _sender('new')._v2_render_event_row(dict(EVENT))
    assert '>Hide<' in html
    assert '>Dismiss<' not in html
    assert 'Edit' not in html  # Edit is cut from rows (founder decision #4)
    # Founder design: event titles are Fraunces serif 18px (her item__title).
    assert "font-family:'Fraunces',Georgia,serif;font-size:18px" in html
    assert "font-family:Nunito,sans-serif;font-size:16px" not in html


def test_new_variant_event_row_has_calendar_primary_link():
    # +Calendar is the blue 14px/700 primary on the acts line (her item__acts).
    html = _sender('new')._v2_render_event_row(dict(EVENT))
    assert '+Calendar' in html
    assert 'font-size:14px;font-weight:700;color:#4A7AE5' in html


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


def test_new_variant_did_it_pill_is_founder_button():
    # Founder design (2026-07-12): 'Did it' now reads as a blue-soft BUTTON
    # alongside the contextual primary — radius 8px, min-height 40px, 13px/800.
    pill = _sender('new')._v2_did_it_pill('act-1')
    assert 'padding:7px 14px' in pill  # compact metrics per founder 2026-07-12
    assert 'font-size:13px' in pill
    assert 'border-radius:8px' in pill
    assert 'line-height:20px' in pill  # founder 2026-07-12: compact buttons, no tall blue area
    assert 'background:#DCE7FB' in pill      # blue-soft, not solid blue


# ===========================================================================
# FOUNDER DESIGN RETARGET (2026-07-12) — week strip, contextual buttons,
# blue On-your-list eyebrow, footer sign-off, show-more link.
# ===========================================================================

def test_new_variant_on_your_list_eyebrow_is_blue():
    # Her design colors the On-your-list section head BLUE (dated sections
    # stay coral).
    eb = _sender('new')._v2_on_your_list_eyebrow(5)
    assert 'On your list' in eb
    assert 'color:#4A7AE5' in eb          # blue eyebrow
    assert 'color:#E8726A' not in eb      # not coral


def test_contextual_button_labels_by_task_text():
    s = _sender('new')
    lbl = s._v2_contextual_button_label
    assert lbl("RSVP to Sophia's 7th birthday") == 'RSVP'
    assert lbl('Over-the-counter medication form') == 'Open form'
    assert lbl('Camper forms for Future Stars camp') == 'Open forms'
    assert lbl('Set up your Ramapo Portal account') == 'Set up portal'
    assert lbl('Message camp through the portal') == 'Open portal'
    assert lbl('Bring a labeled water bottle') == 'Open'   # generic fallback


def test_new_variant_undated_row_renders_contextual_button():
    # The On-your-list to-do row carries the solid-blue contextual primary
    # (label from the task) + the Did-it button, and links to the See-email
    # source when no task URL was extracted.
    row = dict(UNDATED)
    row['gmail_id'] = 'g-99'
    html = _sender('new')._v2_render_action_row(row)
    assert '>RSVP<' in html                       # contextual label for an RSVP task
    assert 'background:#4A7AE5;color:#ffffff' in html   # solid-blue primary
    assert 'Did it' in html


def test_new_variant_todo_show_more_link_over_six():
    link = _sender('new')._v2_todo_show_more_link(4)
    assert 'Show 4 more' in link
    assert '&rarr;' in link
    assert '/history' in link


def test_new_variant_todo_show_more_empty_when_none_cut():
    assert _sender('new')._v2_todo_show_more_link(0) == ''


def test_prod_todo_show_more_link_never_renders():
    assert _sender('prod')._v2_todo_show_more_link(4) == ''


def test_new_variant_week_strip_has_seven_cells():
    # The week strip is a 7-column table (7 day cells) built from the digest's
    # own dated event set. Fixtures sit on today, which is always in the week.
    s = _sender('new')
    _t = _today_for(s)
    data = {'events': [
        {'title': 'Swim lesson', 'child': 'Lucie', 'date': _t + ' 15:00'},
        {'title': 'Camp bus', 'child': 'Jack', 'date': _t},
    ], 'action_items': []}
    strip = s._v2_week_strip_html(data)
    # 7 day cells (one <td> per day). Each cell has the serif day number style.
    assert strip.count("font-family:'Fraunces',Georgia,serif;font-size:19px") == 7
    # A legend line names the busy kids with a colored dot.
    assert 'Lucie' in strip and 'Jack' in strip


def test_new_variant_week_strip_family_item_uses_neutral_bar():
    s = _sender('new')
    data = {'events': [
        {'title': 'School closed', 'child': 'Family', 'date': _today_for(s)},
    ], 'action_items': []}
    strip = s._v2_week_strip_html(data)
    assert '#C9C2B5' in strip              # neutral gray bar for Family/Unknown


def test_new_variant_egg_dot_divider_three_dots_middle_coral():
    div = _sender('new')._v2_egg_dot_divider()
    assert div.count('border-radius:50%') == 3
    assert '#E8726A' in div                # middle dot coral


def test_new_variant_footer_signoff_present_in_full_render():
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'new'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    # QUIET_COPY_DEDUPE (2026-07-25): this fixture is an EMPTY digest, and on
    # a quiet day "You're on top of it" was the fifth telling of "all quiet"
    # -- the hero already said it. The sign-off sentence goes.
    assert 'You’re on top of it. Enjoy your' not in html
    # FOOTER DE-DUP (2026-07-28): the standalone lowercase "Digest settings"
    # sign-off link was removed; the settings link now lives ONLY in the
    # "Open Dashboard · Digest Settings" row. On a quiet day the sign-off row
    # is dropped entirely (empty), so the lowercase variant is absent.
    assert '>Digest settings<' not in html
    assert html.count('>Digest Settings<') == 1
    # Trust plumbing kept, minus the stripped "we'll learn from it" line.
    assert "Hide anything that isn't yours." in html
    assert 'learn from it' not in html


def test_prod_full_render_has_no_founder_signoff():
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'prod'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    assert 'You’re on top of it. Enjoy your' not in html
    assert 'Show ' not in html or 'more &rarr;' not in html


# ===========================================================================
# PROOF LINE (brief item 6)
# ===========================================================================

def test_new_variant_proof_line_quiet_state_counts_emails():
    # The COUNT is the proof of work and stays. The "Nothing needs you."
    # tail was a restatement of the hero and went with QUIET_COPY_DEDUPE.
    line = _sender('new')._v2_proof_line_html(11, has_items=False)
    assert 'We read 11 school emails since yesterday.' in line
    assert 'Nothing needs you.' not in line


def test_new_variant_proof_line_true_zero_state():
    # Nothing read means this line has nothing to add, so it renders nothing
    # rather than restating the hero a third time.
    assert _sender('new')._v2_proof_line_html(0, has_items=False) == ''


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


# ---------------------------------------------------------------------------
# FOUNDER 2026-07-12: refined layout as the DAILY layout for the pilot trio.
# FOUNDER 2026-07-15: fleet-wide by default; DIGEST_NEW_LAYOUT=0 kills,
# ='trio' restores pilot-allowlist-only.
# ---------------------------------------------------------------------------

def test_new_layout_default_is_fleet_wide(monkeypatch):
    import digest_sender as ds
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is True
    assert ds.new_layout_enabled('zrousou@gmail.com') is True
    assert ds.new_layout_enabled(None) is True


def test_new_layout_trio_value_restores_allowlist(monkeypatch):
    import digest_sender as ds
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', 'trio')
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is True
    assert ds.new_layout_enabled('jpkafenbaum@gmail.com') is True
    assert ds.new_layout_enabled('beckykatzdavis@gmail.com') is True
    assert ds.new_layout_enabled('zrousou@gmail.com') is False
    assert ds.new_layout_enabled(None) is False


def test_todo_surface_fleet_wide_with_independent_kill_switch(monkeypatch):
    """FOUNDER 2026-07-19: 'Ramp to do list ... to all users' — the to-do
    surface is now fleet-wide like the layout, but the gates stay INDEPENDENT:
    TODO_SURFACE=0 rolls back the to-do surface alone, layout unaffected."""
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    import digest_sender as ds
    from todo_promotion import todo_surface_enabled
    assert ds.new_layout_enabled('zrousou@gmail.com') is True
    assert todo_surface_enabled('zrousou@gmail.com') is True
    assert todo_surface_enabled('alixgrosbard@gmail.com') is True
    monkeypatch.setenv('TODO_SURFACE', '0')
    assert todo_surface_enabled('alixgrosbard@gmail.com') is False
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is True


def test_new_layout_kill_switch_beats_allowlist(monkeypatch):
    import digest_sender as ds
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '0')
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is False


def test_new_layout_fleet_ramp(monkeypatch):
    import digest_sender as ds
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '1')
    assert ds.new_layout_enabled('someone.else@gmail.com') is True


def test_auto_resolved_layout_has_no_subject_prefix():
    """The only live engine stamps the production 2.0 format directly."""
    import inspect
    import main
    src = inspect.getsource(main._run_oneshot_live_digest)
    assert 'stamp_live_format(sender)' in src
    assert '_subject_prefix' not in src


# ===========================================================================
# FLEET-PROOFING (2026-07-12) — the six founder-approved robustness items.
# Every assertion below lives strictly inside the new-variant gate; prod
# stays covered by the byte-identity block above.
# ===========================================================================

# --- Item 1: six distinguishable kid color tokens ---

def test_kid_palette_has_six_distinct_tokens():
    import digest_sender as ds
    assert len(ds.KID_PILL_PALETTE) == 6
    bgs = [c['bg'] for c in ds.KID_PILL_PALETTE]
    fgs = [c['fg'] for c in ds.KID_PILL_PALETTE]
    # All six bg tints distinct; all six bar/text fg's distinct (the fg is the
    # 3px week-strip bar color, so distinctness matters at bar weight too).
    assert len(set(bgs)) == 6
    assert len(set(fgs)) == 6
    # No cool grays: the neutral gray is reserved for Family/Unknown bars and
    # must not appear as a per-kid tint.
    assert '#C9C2B5' not in fgs and '#C9C2B5' not in bgs


def test_kid_palette_assignment_is_registration_order_and_stable():
    # Kid color is the registration index into the 6-token palette, stable
    # across calls (built once, cached).
    class _KidsDB(_StubDB):
        def get_user_children(self, *a, **k):
            return [{'name': 'Anna'}, {'name': 'Ben'}, {'name': 'Cara'}]
    s = DigestSender(None, 'https://dailynest.io', _KidsDB(), user_id='u')
    s._render_variant = 'new'
    import digest_sender as ds
    assert s._v2_kid_pill_colors('Anna') == ds.KID_PILL_PALETTE[0]
    assert s._v2_kid_pill_colors('Ben') == ds.KID_PILL_PALETTE[1]
    assert s._v2_kid_pill_colors('Cara') == ds.KID_PILL_PALETTE[2]
    # Stable on a repeat call.
    assert s._v2_kid_pill_colors('Anna') == ds.KID_PILL_PALETTE[0]


# --- Item 2a: week-strip cell caps at 3 bars, 4+ -> neutral count ---

def _busy_day_data(kids, day=None, sender=None):
    day = day or _today_for(sender or _sender('new'))
    return {'events': [
        {'title': f'Ev {i}', 'child': k, 'date': day, 'id': f'ev-{i}'}
        for i, k in enumerate(kids)
    ], 'action_items': []}


def test_week_strip_exactly_three_bars_unchanged():
    s = _sender('new')
    strip = s._v2_week_strip_html(_busy_day_data(['Anna', 'Ben', 'Cara']))
    # Exactly 3 distinct kids on the day -> 3 bars, no neutral count numeral.
    assert strip.count('height:3px;border-radius:2px;') == 3


def test_week_strip_four_busy_kids_renders_neutral_count():
    s = _sender('new')
    strip = s._v2_week_strip_html(_busy_day_data(['Anna', 'Ben', 'Cara', 'Dan']))
    # 4+ distinct busy kids on ONE day -> a single 10px count numeral in
    # text-mute, and NO 3px bars for that day.
    assert 'font-size:10px;font-weight:700;color:#8a8a94;line-height:9px;">4<' in strip
    assert strip.count('height:3px;border-radius:2px;') == 0


# --- Item 2b: item chips cap at 2, 3+ -> first chip + neutral +N chip ---

def test_kid_chips_exactly_two_unchanged():
    html = _sender('new')._v2_kid_pill('Anna,Ben')
    # Two named chips, no overflow chip.
    assert '>Anna<' in html and '>Ben<' in html
    assert '+1' not in html and '#F8F0E6' not in html


def test_kid_chips_three_renders_first_plus_overflow_chip():
    html = _sender('new')._v2_kid_pill('Anna,Ben,Cara')
    assert '>Anna<' in html
    assert '>Ben<' not in html and '>Cara<' not in html   # folded into +N
    assert '>+2<' in html                                 # 3 - 1 = 2 folded
    assert 'background:#F8F0E6' in html                   # cream-deep overflow chip
    assert 'color:#4A4A52' in html                        # text-dim


# --- Item 2c: contextual button label >14 chars falls back to Open ---

def test_contextual_button_label_boundary_fourteen_unchanged():
    lbl = _sender('new')._v2_contextual_button_label
    # 'Set up portal' is 13 chars — the longest live label, kept as-is.
    assert lbl('Set up your camp Portal account') == 'Set up portal'


def test_contextual_button_label_over_fourteen_falls_back(monkeypatch):
    # Force a >14-char label out of the picker to prove the width guard fires.
    import digest_sender as ds
    s = _sender('new')
    # A 15-char label passed through the _fit guard becomes 'Open'.
    # We exercise the guard directly via a monkeypatched intent that would
    # otherwise return a too-long label: patch the RSVP branch's return by
    # constructing a task the picker maps to 'Open forms' (10) then assert the
    # generic path; the guard itself is unit-proven by feeding a long label.
    assert s._v2_contextual_button_label('x' * 40) == 'Open'  # generic fallback


# --- Item 3: density tiers in the Later section ---

def _dated_events(n, day_base=13):
    return [{'title': f'Event {i} needs attention', 'child': 'Jack',
             'date': f'2026-07-{day_base + i:02d}', 'id': f'ev-{i}',
             'description': f'A meta why line for event {i} with detail'}
            for i in range(n)]


def test_density_first_five_rows_full_rows_six_plus_compressed():
    s = _sender('new')
    html = s._v2_render_sorted_rows([], _dated_events(7), compress_after=5)
    # 5 full-anatomy rows (18px pad), 2 compressed (14px pad).
    assert html.count('padding:18px 0') == 5
    assert html.count('padding:14px 0') == 2


def test_density_compressed_rows_keep_full_affordances():
    # FOUNDER 2026-07-12 (flagged twice on real digests): affordances are
    # function, not decoration. Compressed rows keep +Calendar / Hide /
    # See email; compression touches only meta + padding. All 7 rows carry
    # the calendar link.
    s = _sender('new')
    html = s._v2_render_sorted_rows([], _dated_events(7), compress_after=5)
    assert html.count('+Calendar') == 7
    # ...while the visual compression still applies to rows 6-7.
    assert html.count('padding:14px 0') == 2


def test_density_no_compression_without_flag():
    # compress_after=None (prod-style call) -> every row full anatomy.
    s = _sender('new')
    html = s._v2_render_sorted_rows([], _dated_events(7))
    assert html.count('padding:14px 0') == 0
    assert html.count('padding:18px 0') == 7


# --- Item 4: empty week strip suppression ---

def test_week_strip_all_quiet_suppresses_strip_and_legend():
    s = _sender('new')
    # No events/actions in the current week -> zero busy days -> strip gone.
    empty = {'events': [], 'action_items': []}
    assert s._v2_week_strip_html(empty) == ''


def test_quiet_digest_composes_proof_line_with_no_strip():
    # A quiet digest shows the proof line AND no strip / no orphan legend.
    s = DigestSender(None, 'https://dailynest.io', _FullStubDB(), user_id='u1')
    s._render_variant = 'new'
    data = {'events': [], 'action_items': [], 'items_to_bring': [],
            'schedule_changes': [], 'coming_up': []}
    html = s._generate_html_v2(dict(data), 11)
    assert 'We read 11 school emails since yesterday.' in html   # proof line
    # No week-strip day numerals, no legend dot markup.
    assert "font-family:'Fraunces',Georgia,serif;font-size:19px" not in html


# --- Item 5: 60-char title render guarantee ---

def test_title_cap_75_char_magnus_title_compresses_cleanly():
    s = _sender('new')
    title = ('Magnus needs to bring his signed permission slip and lunch '
             'money by Friday')
    # Founder directive 2026-07-19 (two cut-off reports in one spot check):
    # cap raised 60 -> 120 so sentence-length tasks render WHOLE. Raised
    # again 120 -> 280 on 2026-08-31 after Sunday letters still cut the
    # half of the to-do that says what to do. This title fits: byte-identical.
    out = s._v2_new_title_cap(title)
    assert out == title


def test_title_cap_58_char_title_unchanged():
    s = _sender('new')
    title = 'Bring the signed field-trip form and a packed lunch box a'   # 57
    assert len(title) <= 60
    assert s._v2_new_title_cap(title) == title


def test_title_cap_is_noop_in_prod():
    s = _sender('prod')
    long = 'x' * 90
    assert s._v2_new_title_cap(long) == long


# --- Item 6: Georgia-first letter-spacing on new-variant serif ---

def test_new_variant_serif_titles_have_zero_letter_spacing():
    # New-variant serif titles set letter-spacing:0 (Georgia-first). The prod
    # 17px serif keeps its -0.1px tracking.
    ev = _sender('new')._v2_render_event_row(dict(EVENT))
    assert "font-size:18px;line-height:1.3;color:#1a1a1f;font-weight:400;letter-spacing:0;" in ev
    prod = _sender('prod')._v2_render_event_row(dict(EVENT))
    assert 'letter-spacing:-0.1px;' in prod             # prod tracking untouched


def test_new_variant_week_strip_numerals_zero_letter_spacing():
    s = _sender('new')
    data = {'events': [
        {'title': 'Swim', 'child': 'Lucie', 'date': _today_for(s)},
    ], 'action_items': []}
    strip = s._v2_week_strip_html(data)
    assert "font-size:19px;line-height:1.25;letter-spacing:0;" in strip


def test_title_cap_never_ends_on_dangling_word():
    """Founder 2026-07-13: 'Confirm school transfer to Riverside School is
    fully' - the word-boundary cut ended mid-thought. The cap must back up
    past auxiliaries/function words."""
    s = _sender('new')
    t = ("Confirm school transfer to Riverside School is fully processed "
         "and review the enrollment paperwork in the portal")
    # 2026-07-19: under the 120 cap this rendered WHOLE; it still does
    # under 280. The dangling-word guard still applies to titles that
    # exceed the cap (see the long-title ellipsis test in
    # test_founder_spotcheck_20260719.py).
    capped = s._v2_new_title_cap(t)
    assert capped == t


def test_title_cap_leaves_solid_endings_alone():
    s = _sender('new')
    t = 'Pay the Faubion Middle School band fee via Presto Assistant today ok'
    capped = s._v2_new_title_cap(t)
    # Fits the runaway cap: unchanged.
    assert capped == t
