"""Consequence-aware subject lead selection (BUILD 1, 2026-06-13).

The pure time/type ladder picked the lead by WHEN-then-TYPE only, so a
no-consequence "wear orange today" outranked a "$326 tuition due tomorrow".
This replaces the pick with an importance SCORE = consequence x proximity,
computed deterministically (NO AI):

    score = consequence_weight * W - days_away

with W large enough that one consequence tier always overrides a one-day
proximity gap, but same-consequence items still tie-break on proximity
(nearer wins). Schedule-change-today stays effectively top (high consequence
+ days_away 0).

These tests pin:
  * the consequence scorer's per-signal weights (pure helper),
  * the two named anchor examples from the spec,
  * the tie-break + override invariants,
  * that subject and hero agree on the same lead.
"""
import datetime as _dt

import pytest

from digest_sender import DigestSender

FOUNDER = 'alixgrosbard@gmail.com'

# A Saturday morning send so weekday names are stable + today/tomorrow clear.
TODAY = _dt.datetime(2026, 6, 13, 8, 0)
TODAY_STR = '2026-06-13'
TOMORROW_STR = '2026-06-14'
LATER_STR = '2026-06-20'


def _sender(email=FOUNDER, now=TODAY):
    s = DigestSender(None, "https://dailynest.io", None, user_id=None)
    s._cached_user_email = email
    s._use_v2_layout = True
    s._v2_local_now_cache = now
    s._v2_now_local = lambda: now
    s._v2_digest_state = None
    return s


def _subj(sender, parsed):
    """REAL send order: HTML first (records the body-true count), then subject."""
    ec = (len(parsed.get('events') or [])
          + len(parsed.get('action_items') or []))
    sender._generate_html_v2(parsed, ec)
    return sender._generate_subject_v2(parsed)


# --------------------------------------------------------------------------- #
#  The pure consequence scorer
# --------------------------------------------------------------------------- #

def test_consequence_scorer_is_pure_and_ordered():
    s = _sender()
    f = s._lead_consequence_score
    # Informational / FYI lines score 0.
    assert f({'title': 'Wear orange today', 'child': 'Family'}) == 0
    assert f({'title': 'Spirit week reminder', 'child': 'Family'}) == 0
    # An ordinary one-time event scores above pure FYI.
    ev = f({'title': "Benny's birthday party", 'child': 'Benny'})
    assert ev > 0
    # A dollar amount is a strong consequence.
    money = f({'task': 'Tuition payment of $326 due', 'child': 'Family'})
    assert money > ev
    # A deadline / form / RSVP / "due" is a strong consequence.
    deadline = f({'task': 'Permission slip due', 'child': 'Jack'})
    assert deadline > ev
    # Medical / health is a strong consequence.
    medical = f({'task': 'Submit camp medical form', 'child': 'Family'})
    assert medical > ev
    # A schedule disruption is a strong consequence.
    disruption = f({'change': 'Early dismissal at noon', 'child': 'Family'})
    assert disruption > ev


def test_consequence_scorer_reads_all_item_shapes():
    """Events use title, actions use task, schedule_changes use change/title."""
    s = _sender()
    f = s._lead_consequence_score
    assert f({'change': 'School closed tomorrow'}) > 0      # schedule_change
    assert f({'task': 'Pay the $50 trip fee'}) > 0          # action
    assert f({'title': 'Field trip to the zoo'}) > 0        # event


# --------------------------------------------------------------------------- #
#  ANCHOR 1 — high-consequence TOMORROW beats no-consequence TODAY
# --------------------------------------------------------------------------- #

def test_anchor_tuition_tomorrow_beats_orange_today():
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Wear orange today', 'date': TODAY_STR + ' 09:00',
             'child': 'Family'},
        ],
        'action_items': [
            {'task': 'Tuition payment of $326 due', 'deadline': TOMORROW_STR,
             'urgency': 'high', 'child': 'Family'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'tuition' in subj.lower() or '326' in subj
    assert 'orange' not in subj.lower()
    assert 'tomorrow' in subj.lower()


# --------------------------------------------------------------------------- #
#  ANCHOR 2 — high-consequence TODAY still beats high-consequence TOMORROW
# --------------------------------------------------------------------------- #

def test_anchor_today_high_beats_tomorrow_high():
    s = _sender()
    parsed = {
        'events': [],
        'action_items': [
            {'task': 'Field trip $40 payment due', 'deadline': TODAY_STR,
             'urgency': 'high', 'child': 'Jack'},
            {'task': 'Tuition payment of $326 due', 'deadline': TOMORROW_STR,
             'urgency': 'high', 'child': 'Family'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    # Same (money) consequence tier -> nearer (today) wins on proximity.
    assert 'field trip' in subj.lower()
    assert 'today' in subj.lower()
    assert 'tuition' not in subj.lower()


# --------------------------------------------------------------------------- #
#  Additional consequence cases from the spec
# --------------------------------------------------------------------------- #

def test_medical_form_outranks_theme_day():
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Crazy hat day', 'date': TODAY_STR + ' 09:00',
             'child': 'Benny'},
        ],
        'action_items': [
            {'task': 'Submit camp health form', 'deadline': TOMORROW_STR,
             'child': 'Family'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'health form' in subj.lower() or 'health' in subj.lower()
    assert 'hat' not in subj.lower()


def test_early_dismissal_today_stays_lead():
    """Schedule-change today is high-consequence + proximity 0 -> always top."""
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Soccer practice', 'date': TODAY_STR + ' 16:00',
             'child': 'Jack'},
            {'title': 'Recital', 'date': TODAY_STR + ' 18:00', 'child': 'Lucie'},
        ],
        'action_items': [
            {'task': 'Tuition $326 due', 'deadline': TODAY_STR,
             'urgency': 'high', 'child': 'Family'},
        ],
        'schedule_changes': [
            {'change': 'Early dismissal at noon', 'date': TODAY_STR,
             'child': 'Family'},
        ],
        'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'early dismissal' in subj.lower() or 'dismissal' in subj.lower()
    assert 'today' in subj.lower()


def test_pure_fyi_never_outranks_a_deadline():
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Spirit week begins', 'date': TODAY_STR + ' 08:00',
             'child': 'Family'},
        ],
        'action_items': [
            {'task': 'Permission slip due', 'deadline': TODAY_STR,
             'child': 'Jack'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'permission slip' in subj.lower()
    assert 'spirit' not in subj.lower()


def test_two_same_consequence_items_tie_break_on_date():
    """Two ordinary events, different days -> the NEARER one leads."""
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Zoo field trip', 'date': TOMORROW_STR + ' 09:00',
             'child': 'Jack'},
            {'title': 'Museum field trip', 'date': LATER_STR + ' 09:00',
             'child': 'Lucie'},
        ],
        'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
    }
    subj = _subj(s, parsed)
    assert 'zoo' in subj.lower()
    assert 'museum' not in subj.lower()
    assert 'tomorrow' in subj.lower()


# --------------------------------------------------------------------------- #
#  Subject <-> hero agreement on the consequence-chosen lead
# --------------------------------------------------------------------------- #

def test_subject_and_hero_agree_on_consequence_lead():
    """The hero/marquee and the subject must name the SAME lead so the email's
    two most-visible strings don't diverge. Here a high-consequence tomorrow
    item outranks a no-consequence today item; both surfaces must agree."""
    s = _sender()
    parsed = {
        'events': [
            {'title': 'Wear orange today', 'date': TODAY_STR + ' 09:00',
             'child': 'Family'},
        ],
        'action_items': [
            {'task': 'Tuition payment of $326 due', 'deadline': TOMORROW_STR,
             'urgency': 'high', 'child': 'Family'},
        ],
        'schedule_changes': [], 'items_to_bring': [],
    }
    ec = len(parsed['events']) + len(parsed['action_items'])
    html = s._generate_html_v2(parsed, ec)
    subj = s._generate_subject_v2(parsed)
    # Subject leads with tuition (consequence override).
    assert 'tuition' in subj.lower() or '326' in subj
    # The hero (Fraunces coral headline) must NOT contradict by leading with
    # the orange theme-day. We assert the hero does not surface 'orange' as its
    # lead subject-of-attention.
    sc = list(parsed['schedule_changes'])
    ac = list(parsed['action_items'])
    tw = [e for e in parsed['events']]
    coral, _ = s._v2_compose_daily_headline(sc, ac, tw, state=None)
    assert 'orange' not in coral.lower(), (
        f"hero leads with the no-consequence today item: {coral!r}")
