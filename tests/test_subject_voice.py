"""SUBJECT_VOICE — assistant-voice subject-line templates (2026-07-06).

Founder-approved for a 4-account test cohort. Instead of the mechanical
"Today: <title> + N more" lead, the subject is a hand-written SENTENCE from a
fixed template set, with slots filled ONLY from verified fields of an item that
actually renders in the body. No confident match -> None -> the caller falls
back to the current mechanical lever unchanged.

These tests cover:
  * every template type from realistic item dicts
  * ambiguous item -> None (fallback)
  * comma multi-kid -> "&" join; >2 kids / Family -> kid-less variants
  * a payment subject never carries a dollar amount
  * the 65-char rule (never truncate; return None instead)
  * the four founder spot examples produce the approved sentences
  * gating: cohort membership + the SUBJECT_VOICE_ENABLED kill switch
  * integration: kill switch off -> byte-identical mechanical lever;
    a non-cohort mailbox -> byte-identical regardless of the flag
"""
import datetime as _dt

import pytest

import subject_voice as sv
from digest_sender import (
    DigestSender,
    SUBJECT_VOICE_COHORT,
    _subject_voice_enabled,
)

# Monday, so weekday names ("Friday", "Saturday") are stable.
NOW = _dt.datetime(2026, 7, 6, 7, 0)
TODAY = '2026-07-06'
TOMORROW = '2026-07-07'
THU = '2026-07-09'
FRI = '2026-07-10'
SAT = '2026-07-11'

KIDS = ['Jack', 'Lucie', 'Evie', 'Benji', 'Sadie']

COHORT = 'jpkafenbaum@gmail.com'
FOUNDER = 'alixgrosbard@gmail.com'
OUTSIDER = 'nobody@else.com'


def _item(**kw):
    d = {'kind': 'event', 'text': '', 'child_name': '', 'date': TODAY,
         'item_type': ''}
    d.update(kw)
    return d


def _voice(cands, kids=KIDS, now=NOW):
    return sv.compose_subject_voice(cands, kids, now)


# --------------------------------------------------------------------------- #
#  Per-template composition
# --------------------------------------------------------------------------- #

def test_first_day_camp_kidless_today():
    assert _voice([_item(text='First day of camp at Mohawk')]) \
        == 'First day of camp today'


def test_first_day_camp_with_kid():
    assert _voice([_item(text='Mohawk first day of camp', child_name='Sadie')]) \
        == "Sadie's first day of camp is today"


def test_theme_day_single_kid_future():
    assert _voice([_item(text='Camp t-shirt day', child_name='Evie',
                         date=FRI)]) == 'Evie has T-shirt Day on Friday'


def test_theme_day_two_kids_future():
    assert _voice([_item(text='Favorite Team Day', child_name='Jack, Lucie',
                         date=FRI)]) \
        == 'Jack & Lucie have Favorite Team Day on Friday'


def test_form_due_today_plural_phrasing():
    assert _voice([_item(kind='action', text='Camp health forms',
                         child_name='Benji', item_type='form')]) \
        == "Benji's camp health forms are due today"


def test_form_due_singular_phrasing_tomorrow():
    s = _voice([_item(kind='action', text='Permission slip', child_name='Jack',
                      item_type='form', date=TOMORROW)])
    assert s == "Jack's permission slip is due tomorrow"


def test_payment_due_names_org_never_amount():
    assert _voice([_item(kind='action',
                         text='Camp Walden tuition payment due', date=FRI)]) \
        == 'Camp Walden payment due Friday'


def test_party_invite_with_kid():
    assert _voice([_item(text="Maya's birthday party", child_name='Jack',
                         date=SAT)]) \
        == "Jack is invited to Maya's party on Saturday"


def test_rsvp_due_from_honoree():
    assert _voice([_item(kind='action',
                         text="RSVP for Daniel's 4th birthday party",
                         date=THU)]) == "RSVP for Daniel's party by Thursday"


def test_closure_no_camp():
    assert _voice([_item(kind='schedule_change', text='No camp Friday',
                         date=FRI)]) == 'No camp Friday'


def test_closure_school_closed():
    assert _voice([_item(kind='schedule_change', text='School closed Monday',
                         date=TODAY)]) == 'School closed today'


def test_appointment_with_kid():
    assert _voice([_item(kind='action', text='Dentist appointment',
                         child_name='Evie')]) \
        == "Evie's dentist appointment today"


def test_multi_today_two_actionable():
    s = _voice([
        _item(kind='action', text='Camp health forms', child_name='Benji',
              item_type='form'),
        _item(kind='action', text='Permission slip due', child_name='Jack',
              item_type='form'),
    ])
    assert s == '2 things need you today'


def test_quiet_when_today_empty_and_next_not_composable():
    s = _voice([_item(kind='event', text='Swim lessons at the Y',
                      child_name='Jack', date=FRI)])
    assert s == 'All clear today. Next up: Swim lessons at the Y Friday'


# --------------------------------------------------------------------------- #
#  Fallback / ambiguity
# --------------------------------------------------------------------------- #

def test_ambiguous_item_returns_none():
    assert _voice([_item(text='Weekly newsletter from the office')]) is None


def test_no_candidates_returns_none():
    assert _voice([]) is None


def test_today_item_present_but_uncomposable_returns_none():
    # Today has an item that fits no template -> bow out (mechanical lever
    # leads with today), never skip to a future item.
    assert _voice([
        _item(text='Weekly newsletter', date=TODAY),
        _item(text='Favorite Team Day', child_name='Jack', date=FRI),
    ]) is None


def test_today_event_beats_future_deadline():
    # Events-first, soonest-first: a today theme day leads over a Friday
    # payment.
    s = _voice([
        _item(text='Pajama Day', child_name='Jack', date=TODAY),
        _item(kind='action', text='Tuition payment due', date=FRI),
    ])
    assert s == 'Jack has Pajama Day today'


def test_deadline_leads_when_no_today_event():
    # Founder amendment: a deadline due TODAY may lead when there is no today
    # event.
    s = _voice([_item(kind='action', text='Camp health forms',
                      child_name='Benji', item_type='form')])
    assert s == "Benji's camp health forms are due today"


# --------------------------------------------------------------------------- #
#  Kid-slot rules
# --------------------------------------------------------------------------- #

def test_comma_two_kids_join_with_ampersand():
    s = _voice([_item(text='Spirit Day', child_name='Jack, Lucie', date=FRI)])
    assert s == 'Jack & Lucie have Spirit Day on Friday'


def test_more_than_two_kids_uses_kidless_variant():
    s = _voice([_item(text='First day of camp',
                      child_name='Jack, Lucie, Benji')])
    assert s == 'First day of camp today'


def test_family_attribution_uses_kidless_variant():
    s = _voice([_item(text='First day of camp', child_name='Family')])
    assert s == 'First day of camp today'


def test_theme_day_kidless_returns_none():
    # theme_day requires a kid; a Family/blank theme day today is not a
    # confident voice match (and today is not empty, so quiet can't apply
    # either) -> None -> mechanical fallback.
    assert _voice([_item(text='Spirit Day', child_name='Family',
                         date=TODAY)]) is None


# --------------------------------------------------------------------------- #
#  Safety invariants
# --------------------------------------------------------------------------- #

def test_payment_subject_never_contains_a_dollar_amount():
    s = _voice([_item(kind='action',
                      text='Camp Walden tuition payment $1,250 due', date=FRI)])
    assert s is not None
    assert '$' not in s
    assert '1,250' not in s and '1250' not in s


def test_no_composed_subject_exceeds_65_chars():
    # A very long org/theme must not truncate — either a short subject or None.
    long_theme = _item(text='Super Extra Ultra Mega Championship Team Day',
                       child_name='Jacqueline, Bartholomew', date=FRI)
    s = _voice([long_theme])
    assert s is None or len(s) <= 65


def test_subject_never_carries_ellipsis():
    for cands in (
        [_item(text='First day of camp at a very very very long camp name')],
        [_item(kind='action', text='Camp health forms', child_name='Benji',
               item_type='form')],
    ):
        s = _voice(cands)
        if s:
            assert '…' not in s and '...' not in s


def test_no_exclamation_or_emdash_in_any_template():
    samples = [
        [_item(text='First day of camp', child_name='Sadie')],
        [_item(text='Pajama Day', child_name='Jack', date=FRI)],
        [_item(kind='action', text='Camp health forms', child_name='Benji',
               item_type='form')],
        [_item(kind='action', text='Camp Walden tuition payment due',
               date=FRI)],
        [_item(kind='event', text='Swim lessons', child_name='Jack',
               date=FRI)],
    ]
    for cands in samples:
        s = _voice(cands)
        if s:
            assert '!' not in s
            assert '—' not in s and '–' not in s


# --------------------------------------------------------------------------- #
#  The four founder spot examples
# --------------------------------------------------------------------------- #

def test_spot_mohawk_first_day():
    assert _voice([_item(text='First day of camp at Mohawk')]) \
        == 'First day of camp today'


def test_spot_evie_tshirt():
    assert _voice([_item(text='Camp t-shirt day', child_name='Evie',
                         date=FRI)]) == 'Evie has T-shirt Day on Friday'


def test_spot_favorite_team_day_jack_lucie():
    assert _voice([_item(text='Favorite Team Day', child_name='Jack, Lucie',
                         date=FRI)]) \
        == 'Jack & Lucie have Favorite Team Day on Friday'


def test_spot_benji_wds_forms():
    assert _voice([_item(kind='action', text='Camp health forms',
                         child_name='Benji', item_type='form')]) \
        == "Benji's camp health forms are due today"


# --------------------------------------------------------------------------- #
#  Real production titles (org prefixes, via-suffixes, parentheticals,
#  imperative-verb-led tasks) — the classifier must fire on these, not just
#  simplified strings.
# --------------------------------------------------------------------------- #

def test_real_first_day_org_stuffed_via_suffix():
    # 'First day of camp at Mohawk Day Camp via CampSite', event, today, Family
    assert _voice([_item(
        text='First day of camp at Mohawk Day Camp via CampSite',
        child_name='Family', date=TODAY)]) == 'First day of camp today'


def test_real_theme_day_org_prefix_and_parenthetical():
    # 'Ramapo Country Day Camp: Favorite Team Day (Theme Day Week 2)', event,
    # Thu, child 'Jack,Lucie'
    assert _voice([_item(
        text='Ramapo Country Day Camp: Favorite Team Day (Theme Day Week 2)',
        child_name='Jack,Lucie', date=THU)]) \
        == 'Jack & Lucie have Favorite Team Day on Thursday'


def test_real_label_gear_imperative_task():
    # "Write your camper's name in their gifted camp t-shirt", action,
    # tomorrow, child Evie. Must name Evie + tomorrow, no ellipsis.
    s = _voice([_item(kind='action',
                      text="Write your camper's name in their gifted camp t-shirt",
                      child_name='Evie', date=TOMORROW, item_type='reminder')])
    assert s == "Label Evie's camp t-shirt by tomorrow"
    assert 'Evie' in s and 'tomorrow' in s
    assert '…' not in s and '...' not in s


def test_real_payment_invoice_no_amount_no_invoice_number():
    # 'Review Hannah Senesh TADS invoice #18123707 and confirm automatic
    # payment settings', action, item_type payment, today, child Jonah
    s = _voice([_item(
        kind='action',
        text=('Review Hannah Senesh TADS invoice #18123707 and confirm '
              'automatic payment settings'),
        child_name='Jonah', item_type='payment', date=TODAY)])
    assert s == 'Hannah Senesh payment due today'
    assert '$' not in s and '18123707' not in s and '#' not in s


# A representative slice of REAL-shaped titles (org prefixes, via-suffixes,
# parentheticals, ALL-CAPS/platform noise, imperative-led tasks). If the
# classifier can't fire on 2/3 of these, the feature doesn't exist in practice.
_REAL_TITLES = [
    _item(text='First day of camp at Mohawk Day Camp via CampSite',
          child_name='Family', date=TODAY),
    _item(text='Ramapo Country Day Camp: Favorite Team Day (Theme Day Week 2)',
          child_name='Jack,Lucie', date=THU),
    _item(kind='action',
          text="Write your camper's name in their gifted camp t-shirt",
          child_name='Evie', date=TOMORROW, item_type='reminder'),
    _item(kind='action',
          text=('Review Hannah Senesh TADS invoice #18123707 and confirm '
                'automatic payment settings'),
          child_name='Jonah', item_type='payment', date=TODAY),
    _item(text='Rodeph Sholom: Pajama Day (Lower School)', child_name='Benji',
          date=FRI),
    _item(kind='action', text='Submit Camp Ramaquois health form via CampMinder',
          child_name='Lucie', item_type='form', date=TOMORROW),
    _item(kind='schedule_change', text='92nd Street Y: Camp closed for Tisha B Av',
          child_name='Family', date=THU),
    _item(kind='action', text="RSVP to Maya's 8th birthday party (Bounce U)",
          child_name='Evie', date=THU, item_type='rsvp'),
    _item(text='Dentist appointment for Jack (Dr. Feld) via ZocDoc',
          child_name='Jack', date=TODAY),
    _item(text='JCC Manhattan: Color War Day (Week 3 Session B)',
          child_name='Jack, Lucie', date=FRI),
    _item(kind='action', text='Camp Kinder Ring tuition balance payment',
          child_name='Benji', item_type='payment', date='2026-07-08'),
    _item(text='Weekly parent newsletter from the front office (please read)',
          child_name='Family', date=TODAY),
]


@pytest.mark.parametrize('it', _REAL_TITLES)
def test_real_titles_keep_safety_properties(it):
    s = _voice([it])
    if s is not None:
        assert len(s) <= 65
        assert '…' not in s and '...' not in s
        assert '$' not in s
        assert '!' not in s
        assert '—' not in s and '–' not in s


def test_real_titles_fire_rate_at_least_two_thirds():
    fired = sum(1 for it in _REAL_TITLES if _voice([it]) is not None)
    # 12 real-shaped titles; require >= 8 (2/3) to classify, else the lever is
    # dead in practice. The genuine newsletter (last item) is expected None.
    assert fired >= 8, f'only {fired}/12 real titles fired'


# --------------------------------------------------------------------------- #
#  Preheader companion
# --------------------------------------------------------------------------- #

def test_preheader_companion_lists_next_survivors():
    nxt = [{'text': 'Swim lessons'}, {'text': 'Pizza day'}]
    assert sv.compose_preheader_companion(nxt) == 'Also: Swim lessons, Pizza day'


def test_preheader_companion_empty_returns_none():
    assert sv.compose_preheader_companion([]) is None


# PREHEADER_KID_ATTRIBUTION (overnight-agent/2026-07-09)
# --------------------------------------------------------------------------- #

def test_preheader_companion_kid_attribution_single_kid():
    """With flag ON, a single-kid item is prefixed with 'Kid: '."""
    nxt = [
        {'text': "Colette's 5th Birthday Pool Party", 'child_name': 'Oliver'},
        {'text': "Rory's 3rd Birthday Party", 'child_name': 'Millie'},
    ]
    result = sv.compose_preheader_companion(nxt, with_kid_attribution=True)
    assert result == "Also: Oliver: Colette's 5th Birthday Pool Party, Millie: Rory's 3rd Birthday Party"


def test_preheader_companion_kid_attribution_off_by_default():
    """Default (flag OFF) is byte-identical to old behavior — no kid prefix."""
    nxt = [
        {'text': "Colette's 5th Birthday Pool Party", 'child_name': 'Oliver'},
        {'text': "Rory's 3rd Birthday Party", 'child_name': 'Millie'},
    ]
    result = sv.compose_preheader_companion(nxt)
    assert result == "Also: Colette's 5th Birthday Pool Party, Rory's 3rd Birthday Party"


def test_preheader_companion_kid_attribution_family_no_prefix():
    """Family-attributed or unknown items get no prefix even with flag ON."""
    nxt = [
        {'text': 'Field Day', 'child_name': 'Family'},
        {'text': 'Swim lessons', 'child_name': ''},
    ]
    result = sv.compose_preheader_companion(nxt, with_kid_attribution=True)
    assert result == 'Also: Field Day, Swim lessons'


def test_preheader_companion_kid_attribution_multi_kid_no_prefix():
    """Multi-kid items get no prefix (would be too long to enumerate)."""
    nxt = [
        {'text': 'Picture Day', 'child_name': 'Jack, Lucie'},
    ]
    result = sv.compose_preheader_companion(nxt, with_kid_attribution=True)
    assert result == 'Also: Picture Day'


def test_preheader_companion_kid_attribution_no_child_name():
    """Items without child_name fall back to plain title with flag ON."""
    nxt = [{'text': 'Swim lessons'}, {'text': 'Pizza day'}]
    result = sv.compose_preheader_companion(nxt, with_kid_attribution=True)
    assert result == 'Also: Swim lessons, Pizza day'


def test_preheader_companion_kid_attribution_length_falls_back_to_one():
    """When two labelled items exceed max_len, first item is kept alone."""
    nxt = [
        {'text': 'A' * 50, 'child_name': 'Oliver'},
        {'text': 'B' * 50, 'child_name': 'Millie'},
    ]
    result = sv.compose_preheader_companion(nxt, with_kid_attribution=True, max_len=80)
    assert result is not None
    assert result.startswith('Also: Oliver: ')
    assert 'Millie' not in result


# --------------------------------------------------------------------------- #
#  Gating
# --------------------------------------------------------------------------- #

def test_cohort_is_the_four_named_accounts():
    assert SUBJECT_VOICE_COHORT == frozenset({
        'alixgrosbard@gmail.com', 'jpkafenbaum@gmail.com',
        'allisonrothbart@gmail.com', 'beckykatzdavis@gmail.com',
    })


def test_enabled_for_cohort_by_default(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    assert _subject_voice_enabled(FOUNDER) is True
    assert _subject_voice_enabled(COHORT) is True


def test_fleet_enabled_for_everyone_unless_killed(monkeypatch):
    # FLEET as of 2026-07-06: any mailbox is enabled unless the kill switch
    # is set to an off-value.
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    assert _subject_voice_enabled(OUTSIDER) is True
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
    assert _subject_voice_enabled(OUTSIDER) is False


def test_kill_switch_disables_for_cohort(monkeypatch):
    for off in ('false', '0', 'no', 'off'):
        monkeypatch.setenv('SUBJECT_VOICE_ENABLED', off)
        assert _subject_voice_enabled(FOUNDER) is False
        assert _subject_voice_enabled(COHORT) is False


# --------------------------------------------------------------------------- #
#  Integration through the real render path
# --------------------------------------------------------------------------- #

def _sender(email, now=NOW):
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


def _subj(sender, parsed):
    """Real send order: HTML first (records survivors + caches the voice
    decision), then the subject."""
    n = len(parsed.get('events') or []) + len(parsed.get('action_items') or [])
    sender._generate_html_v2(parsed, n)
    return sender._generate_subject_v2(parsed)


_FIRST_DAY_PARSED = {
    'events': [{'title': 'First day of camp', 'date': TODAY + ' 09:00',
                'child': 'Sadie'}],
    'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
}


def test_integration_cohort_gets_voice_subject(monkeypatch):
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    assert _subj(_sender(COHORT), _FIRST_DAY_PARSED) \
        == "Sadie's first day of camp is today"


def test_integration_kill_switch_off_is_byte_identical_to_mechanical(monkeypatch):
    # Cohort mailbox, voice killed -> exactly the mechanical lever, which is
    # also what a non-cohort mailbox produces for the same digest.
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
    killed = _subj(_sender(COHORT), _FIRST_DAY_PARSED)
    outsider_killed = _subj(_sender(OUTSIDER), _FIRST_DAY_PARSED)
    assert killed == outsider_killed
    assert 'first day of camp is' not in killed.lower()


def test_integration_fleet_gets_voice_and_kill_switch_reverts(monkeypatch):
    # FLEET as of 2026-07-06: every mailbox gets the voice when the kill
    # switch is not off; the kill switch reverts everyone to the mechanical
    # lever on the next send.
    monkeypatch.delenv('SUBJECT_VOICE_ENABLED', raising=False)
    with_voice = _subj(_sender(OUTSIDER), _FIRST_DAY_PARSED)
    assert 'first day of camp' in with_voice.lower()
    monkeypatch.setenv('SUBJECT_VOICE_ENABLED', 'off')
    without = _subj(_sender(OUTSIDER), _FIRST_DAY_PARSED)
    assert with_voice != without
