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
    # + Calendar is the blue 14px/700 primary on the acts line (her item__acts).
    html = _sender('new')._v2_render_event_row(dict(EVENT))
    assert '+ Calendar' in html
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
    assert 'padding:8px 16px' in pill
    assert 'font-size:13px' in pill
    assert 'border-radius:8px' in pill
    assert 'min-height:40px' in pill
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
    # own dated event set. today=2026-07-12 (harness clock) sits in the week.
    s = _sender('new')
    data = {'events': [
        {'title': 'Swim lesson', 'child': 'Lucie', 'date': '2026-07-12 15:00'},
        {'title': 'Camp bus', 'child': 'Jack', 'date': '2026-07-13'},
    ], 'action_items': []}
    strip = s._v2_week_strip_html(data)
    # 7 day cells (one <td> per day). Each cell has the serif day number style.
    assert strip.count("font-family:'Fraunces',Georgia,serif;font-size:19px") == 7
    # A legend line names the busy kids with a colored dot.
    assert 'Lucie' in strip and 'Jack' in strip


def test_new_variant_week_strip_family_item_uses_neutral_bar():
    s = _sender('new')
    data = {'events': [
        {'title': 'School closed', 'child': 'Family', 'date': '2026-07-14'},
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
    assert 'You’re on top of it. Enjoy your' in html
    assert 'Digest settings' in html
    # Trust plumbing kept.
    assert "Hide anything that isn't yours." in html
    assert 'We’ll learn from it.' in html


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


# ---------------------------------------------------------------------------
# FOUNDER 2026-07-12: refined layout as the DAILY layout for the pilot trio.
# ---------------------------------------------------------------------------

def test_new_layout_allowlist_members(monkeypatch):
    import digest_sender as ds
    monkeypatch.delenv('DIGEST_NEW_LAYOUT', raising=False)
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is True
    assert ds.new_layout_enabled('jpkafenbaum@gmail.com') is True
    assert ds.new_layout_enabled('beckykatzdavis@gmail.com') is True
    assert ds.new_layout_enabled('zrousou@gmail.com') is False
    assert ds.new_layout_enabled(None) is False


def test_new_layout_kill_switch_beats_allowlist(monkeypatch):
    import digest_sender as ds
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '0')
    assert ds.new_layout_enabled('alixgrosbard@gmail.com') is False


def test_new_layout_fleet_ramp(monkeypatch):
    import digest_sender as ds
    monkeypatch.setenv('DIGEST_NEW_LAYOUT', '1')
    assert ds.new_layout_enabled('someone.else@gmail.com') is True


def test_auto_resolved_layout_has_no_subject_prefix():
    """The scheduled-path auto-resolution must not leak the 'NEW version'
    preview prefix into real 7am subjects. Source-contract check."""
    import inspect
    import main
    src = inspect.getsource(main.run_digest_for_user)
    assert '_auto_new_layout' in src
    assert "'' if _auto_new_layout else" in src
