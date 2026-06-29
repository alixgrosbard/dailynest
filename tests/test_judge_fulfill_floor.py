"""Fulfill-signal floor for the live judge (PART 1, TIGHTENED 2026-06-29).

Deterministic consumer-side floor that ONLY ever turns a 'judge_relevance' drop
into a keep. Gated by default-OFF JUDGE_FULFILL_FLOOR (read at call time, fail-
open). After the red-team measurement the detector now REQUIRES a kid/camp/school
context co-signal (a context word, a registered kid name, or a school/camp
sender) AND applies negative exclusions (retail/commerce, cold-join, adult RSVP)
so retail pickups, promos, adult parties, register-to-join ads, and work forms no
longer flip to keep.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import judge_consumer as jc


# ---------------------------------------------------------------------------
# _judge_fulfill_floor_enabled — default-OFF, read at call time, fail-open
# ---------------------------------------------------------------------------

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    assert jc._judge_fulfill_floor_enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'On'])
def test_flag_on_values(monkeypatch, val):
    monkeypatch.setenv('JUDGE_FULFILL_FLOOR', val)
    assert jc._judge_fulfill_floor_enabled() is True


@pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', ''])
def test_flag_off_values(monkeypatch, val):
    monkeypatch.setenv('JUDGE_FULFILL_FLOOR', val)
    assert jc._judge_fulfill_floor_enabled() is False


# ---------------------------------------------------------------------------
# _has_fulfill_signal — genuine fulfill items (with context) are detected
# ---------------------------------------------------------------------------

FULFILL_TEXTS = [
    # MEDICAL/HEALTH forms are self-contextual (no context word needed)
    'Medical Form Submission Deadline',
    'Immunization records due before the first day',
    'Signed waiver required',
    'Magnus health form',
    'Consent on file before the trip',
    # everything else needs a kid/camp/school context word in the text
    'No camp - July 3rd',
    'Dress camper in Tie-Dye for Spirit Day',
    'Pack a snack for camp each day',
    'Camp end-of-week performance',
    'School Closed Monday',
    'Early dismissal Friday',
    'Pajama Day at camp this Thursday',
    'Color War at camp',
    'Wear red for the school game',
    'Bus route and drop-off times for camp',
    'Pickup is at 3pm from school',
    'What to bring on the first day of camp',
    'Spring recital at the dance school',
    'Talent Show (Week 5) at camp',
    'Spring Play (Grade 3)',
    'Graduation ceremony at school',
    'Packing list for camp',
    'Pre-K Concert tonight',
    'Permission slip for the class field trip',
    # RSVP keeps with a child-honoree co-signal
    "RSVP to Gemma's Bat Mitzvah",
    'RSVP for the birthday party',
]


@pytest.mark.parametrize('text', FULFILL_TEXTS)
def test_fulfill_signal_detected(text):
    assert jc._has_fulfill_signal(text) is True, text


# ---------------------------------------------------------------------------
# _has_fulfill_signal — context supplied by SENDER or KID NAME (not text)
# ---------------------------------------------------------------------------

def test_context_from_school_camp_sender():
    # No context word in the text, but a camp sender supplies it.
    assert jc._has_fulfill_signal(
        'Pajama Day this Thursday', sender='news@sunshinecamp.com') is True


def test_context_from_edu_sender():
    assert jc._has_fulfill_signal(
        'Early release Friday', sender='office@ps9.edu') is True


def test_context_from_kid_name():
    assert jc._has_fulfill_signal(
        "Pack Jack's lunch", kid_names=['Jack']) is True


def test_no_context_no_keep():
    # Same costume token, but a retail sender + no context word -> NOT kept.
    assert jc._has_fulfill_signal(
        'Pajama Day this Thursday', sender='deals@retailer.com') is False


# ---------------------------------------------------------------------------
# _has_fulfill_signal — correct drops (NO fulfill token at all)
# ---------------------------------------------------------------------------

NON_FULFILL_TEXTS = [
    'Register your child for Fall soccer',
    'Sign up for next session',
    'Week 3 begins',
    'Session 2 ends',
    'Reserve your spot for summer 2027',
    'Spots are filling fast - book your week now',
    'Enroll today and save 20%',
    'Camp news: this week at Tak',
    'Daily recap from the bunk',
    'Summer hours update',
    'Week 5: photos are up',
]


@pytest.mark.parametrize('text', NON_FULFILL_TEXTS)
def test_non_fulfill_not_detected(text):
    assert jc._has_fulfill_signal(text) is False, text


# ---------------------------------------------------------------------------
# Red-team false-keeps must now be REFUSED
# ---------------------------------------------------------------------------

RED_TEAM_DROPS = [
    'Register for Avenues OPT bus',        # bus + cold-join
    'CVS prescription pickup',             # retail (cvs/prescription)
    "Kohl's curbside order ready",         # retail
    'Your order has shipped',              # retail
    '40th birthday RSVP',                  # adult-age birthday
    'Alumni reunion RSVP',                 # adult RSVP, no kid co-signal
    'Board meeting RSVP',                  # adult RSVP
    'Gym closed for maintenance',          # closure, no camp/school context
    'Dental office closed Monday',         # closure, no context
    '$200 off summer camp registration',   # retail amount
    'Save $50 on early bird registration',  # retail amount
    'Dubrovnik to Split bus transfer',     # bus, no context, vacation
]


@pytest.mark.parametrize('text', RED_TEAM_DROPS)
def test_red_team_false_keeps_refused(text):
    assert jc._has_fulfill_signal(text) is False, text


# ---------------------------------------------------------------------------
# Cold-join: a MEDICAL form wins over "register"; a generic camp reg form does NOT
# ---------------------------------------------------------------------------

def test_medical_form_wins_over_register():
    assert jc._has_fulfill_signal('Submit the medical registration form') is True


def test_generic_camp_registration_form_does_not_keep():
    # FORMS + camp context + "registration" cold-join, NOT medical -> drop.
    assert jc._has_fulfill_signal(
        'Submit the camp registration FORM by Friday') is False


# ---------------------------------------------------------------------------
# Word-boundary safety: short tokens must not fire on unrelated substrings
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text', [
    'Important information about tuition',   # "form" in information
    'New platform launch',                   # "form" in platform
    'Open for business this summer',         # "bus" in business
    'Our activewear sale ends soon',         # "wear" in activewear
    'Your package has shipped',              # "pack" in package
])
def test_word_boundary_no_false_positive(text):
    assert jc._has_fulfill_signal(text) is False, text


def test_empty_and_none_fail_open():
    assert jc._has_fulfill_signal('') is False
    assert jc._has_fulfill_signal(None) is False


# ---------------------------------------------------------------------------
# TIGHTENERS measured on real data (2026-06-29)
# ---------------------------------------------------------------------------

def test_token_must_be_in_title_not_description():
    # A camp AD whose TITLE is just a program name but whose BODY lists logistics
    # (drop-off, pack a snack) must NOT keep — the token has to be in the title.
    assert jc._has_fulfill_signal(
        'Summerdance Camp (Ages 3-7)',
        description='Drop-off only. Pack a snack & drink. Dress for a mess.',
        sender='info@balletacademy.com') is False
    # Same logistics, but now the action IS the title -> keeps.
    assert jc._has_fulfill_signal(
        'Pack a snack each day for camp',
        description='Drop-off only.') is True


def test_catalog_join_and_price_veto():
    # "week-by-week registration" / "flexible weekly enrollment" / per-week price
    # are catalog-ad tells -> drop, even with a fulfill token in the title.
    assert jc._has_fulfill_signal(
        'Pack a snack for camp',
        description='Ages 3-12. Week-by-week registration. Half day.') is False
    assert jc._has_fulfill_signal(
        'Bring a swimsuit to camp',
        description='Flexible weekly enrollment across 7 weeks.') is False
    assert jc._has_fulfill_signal(
        'Field trip at camp',
        description='Cost: $550/week. Ages 5+.') is False


def test_adult_nonkid_and_purchase_veto():
    assert jc._has_fulfill_signal(
        'Alumni Family Meet Up (Concert Series)',
        description='Bring a blanket.', sender='info@campyavneh.org') is False
    assert jc._has_fulfill_signal('Full Road Closure End',
                                  sender='superintendent@x.k12.ct.us') is False
    assert jc._has_fulfill_signal(
        'Consider purchasing a Pro Pack from Everything Summer Camp') is False


def test_optin_interest_form_veto():
    assert jc._has_fulfill_signal(
        'Complete the interest form for Middle School admissions',
        description='if planning to apply this fall',
        sender='admissions@x.edu') is False
    assert jc._has_fulfill_signal(
        'Email to volunteer as a Bus Chaperone',
        description='if interested in volunteering',
        sender='info@girlscouts.org') is False


# ---------------------------------------------------------------------------
# apply_judge — the floor only turns a drop into a keep
# ---------------------------------------------------------------------------

class _StubDB:
    def __init__(self):
        self.hidden_events = []
        self.hidden_actions = []

    def mark_event_hidden(self, uid, pid, reason):
        self.hidden_events.append((pid, reason))
        return True

    def mark_action_hidden(self, uid, pid, reason):
        self.hidden_actions.append((pid, reason))
        return True


def _all_drop_judge(*args, **kwargs):
    return {'relevance': 'drop'}


def _parsed():
    return {
        'events': [
            {'event_id': 'e-fulfill', 'title': 'Medical Form Submission Deadline',
             'description': 'due before the first day'},
            {'event_id': 'e-closure', 'title': 'No camp - July 3rd',
             'description': ''},
            {'event_id': 'e-join', 'title': 'Register your child for Fall soccer',
             'description': 'sign up now'},
            {'event_id': 'e-marker', 'title': 'Week 3 begins', 'description': ''},
            {'event_id': 'e-coldbus', 'title': 'Register for Avenues OPT bus',
             'description': ''},
        ],
        'action_items': [
            {'item_id': 'a-pack', 'task': 'Pack a snack for camp each day'},
            {'item_id': 'a-rsvp', 'task': "RSVP to Gemma's Bat Mitzvah"},
            {'item_id': 'a-enroll', 'task': 'Sign up for next session'},
            {'item_id': 'a-cvs', 'task': 'CVS prescription pickup'},
        ],
    }


def test_apply_judge_floor_on_keeps_fulfill_drops_correct(monkeypatch):
    monkeypatch.setenv('JUDGE_FULFILL_FLOOR', '1')
    monkeypatch.setattr('judgment_layer.judge_entity_enriched', _all_drop_judge)
    db = _StubDB()
    pd = _parsed()
    summary = jc.apply_judge(db, 'uid', pd, [], client=None, model='m',
                             shadow=False)

    surviving_events = {it['event_id'] for it in pd['events']}
    surviving_actions = {it['item_id'] for it in pd['action_items']}

    # Genuine fulfill items floored -> kept.
    assert 'e-fulfill' in surviving_events
    assert 'e-closure' in surviving_events
    assert 'a-pack' in surviving_actions
    assert 'a-rsvp' in surviving_actions

    # Correct drops (incl. red-team false-keeps) -> hidden.
    for bad in ('e-join', 'e-marker', 'e-coldbus'):
        assert bad not in surviving_events
    for bad in ('a-enroll', 'a-cvs'):
        assert bad not in surviving_actions

    hidden_ids = {pid for pid, _ in db.hidden_events + db.hidden_actions}
    assert hidden_ids == {'e-join', 'e-marker', 'e-coldbus', 'a-enroll', 'a-cvs'}
    assert summary['fulfill_floor_kept'] == 4
    # the floor NEVER creates a drop: hidden count == correct-drops only
    assert summary['hidden'] == 5


def test_apply_judge_flag_off_byte_identical(monkeypatch):
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    monkeypatch.setattr('judgment_layer.judge_entity_enriched', _all_drop_judge)
    db = _StubDB()
    pd = _parsed()
    summary = jc.apply_judge(db, 'uid', pd, [], client=None, model='m',
                             shadow=False)

    # No floor -> EVERY drop hidden, nothing survives.
    assert pd['events'] == []
    assert pd['action_items'] == []
    assert summary['fulfill_floor_kept'] == 0
    assert summary['hidden'] == 9


def test_apply_judge_shadow_never_hides(monkeypatch):
    monkeypatch.setenv('JUDGE_FULFILL_FLOOR', '1')
    monkeypatch.setattr('judgment_layer.judge_entity_enriched', _all_drop_judge)
    db = _StubDB()
    pd = _parsed()
    jc.apply_judge(db, 'uid', pd, [], client=None, model='m', shadow=True)
    assert db.hidden_events == []
    assert db.hidden_actions == []
    assert len(pd['events']) == 5
    assert len(pd['action_items']) == 4
