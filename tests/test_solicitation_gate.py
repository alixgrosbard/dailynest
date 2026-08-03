"""Solicitation gate — family_filters.is_solicitation_content + its one wiring
site, apply_marketing_content_guard.

THE RULE, one sentence: an item is solicitation when its imperative ask is for
the SENDER'S benefit (customer, audience, reviewer, referrer) rather than an
obligation the family already owes.

The deliverable of this file is two NUMBERS, measured on 162 hand-labelled
production action items (62 JUNK / 100 REAL) that live in
`tests/fixtures/solicitation_specimens.json`:

    JUNK recall           25/62  (incumbent alone: 10/62)
    REAL false positives   0/100  <-- the acceptance bar, non-negotiable

The fixture is the real corpus with ids, timestamps, email addresses, phone
numbers and every person-name in a sender stripped (public repo). The build
asserted verdict-for-verdict parity before and after that redaction, so it is
the instrument, not a mirror of it.

Note the two different numbers you will see quoted. The PREDICATE alone catches
30/62 with 2 FP; the gate END-TO-END catches 25/62 with 0 FP, because
`_exempt_as_school` (which predates this work) already keeps five .org
activity-provider rows — robofun.org's "Try a free STEAM class", a synagogue's
"Sign up to receive", a library's survey. Those keeps are the North Star
working, not a defect, so the gate is deliberately reported at the lower,
honest number.

Also pinned here:
  * HEAD-ANCHORING, with the specimen that motivated it.
  * The clinical / PTO sender exemption, with both specimens that motivated it.
  * Every hidden row carries a reason and stays footer-recoverable.
  * FLAG OFF => byte-identical.
  * EVENTS ARE INERT. Founder directive: "to-dos are less important than
    events; filter to-dos tighter, but events need to be perfect." The guard is
    called on events too (main.py B3.3 passes 'events' and 'coming_up'), so
    this is pinned rather than assumed.
  * is_promotional_content is untouched (it has a smart_scanner caller).
"""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from family_filters import (  # noqa: E402
    apply_marketing_content_guard,
    is_promotional_content,
    is_solicitation_content,
    solicitation_gate_enabled,
    _solicitation_head,
)

FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                       'fixtures', 'solicitation_specimens.json')

FLAG = 'SOLICITATION_GATE_ENABLED'


def _specimens():
    with open(FIXTURE) as fh:
        return json.load(fh)


def _junk():
    return [s for s in _specimens() if s['label'] == 'JUNK']


def _real():
    return [s for s in _specimens() if s['label'] == 'REAL']


def _item(spec):
    """Production shape: the extracted to-do in `task`, its email context in
    `description`. That split matters — `is_promotional_content` reads
    title+description (the "use code SUMMER" giveaway lands in the body),
    `is_solicitation_content` reads the TITLE ONLY (the ask IS the to-do).
    Feeding the corpus as one blob would measure a mirror, not production."""
    return {'task': spec['text'], 'description': spec.get('subject', ''),
            'sender': spec['sender']}


def _promo_text(spec):
    """What is_promotional_content actually sees, per _promo_text_of."""
    return (spec['text'] + '  ' + spec.get('subject', '')).strip()


def _run(specs, item_kind='action'):
    """Push each specimen through the REAL guard, one at a time so a single
    row's verdict is attributable. Returns the list of FILTERED specimens."""
    out = []
    for s in specs:
        kept, filtered = apply_marketing_content_guard(
            [_item(s)], item_kind=item_kind)
        assert len(kept) + len(filtered) == 1, 'guard must not lose a row'
        if filtered:
            out.append(s)
    return out


@pytest.fixture
def gate_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')


@pytest.fixture
def gate_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


# ---------------------------------------------------------------------------
# The corpus. These two tests ARE the deliverable.
# ---------------------------------------------------------------------------

def test_fixture_is_the_labelled_corpus():
    specs = _specimens()
    assert len(specs) == 162
    assert len(_junk()) == 62
    assert len(_real()) == 100


def test_zero_false_positives_on_all_100_real_obligations(gate_on):
    """The acceptance bar. A real obligation hidden is the failure this whole
    product cannot afford; noise costs a glance, a miss costs the customer."""
    fps = _run(_real())
    assert fps == [], (
        'solicitation gate hid REAL obligations:\n'
        + '\n'.join(f"  {f['sender']} || {f['text'][:110]}" for f in fps))


def test_junk_recall_on_the_62(gate_on):
    caught = _run(_junk())
    assert len(caught) == 25, (
        f'expected 25/62, measured {len(caught)}/62 — the recall number moved, '
        'so re-measure and update the docstring rather than loosening this')


def test_incumbent_alone_catches_only_ten(gate_off):
    """The before number, on the same instrument. 10 -> 25 is the delta this
    change buys, and it is measured, not asserted."""
    assert len(_run(_junk())) == 10


def test_predicate_alone_is_30_of_62(gate_on):
    """Predicate-level recall, i.e. before `_exempt_as_school` keeps the five
    .org activity-provider rows back. Reproduces the spec's table."""
    hit = [s for s in _junk()
           if is_promotional_content(_promo_text(s))
           or is_solicitation_content(s['text'])]
    assert len(hit) == 30


def test_predicate_alone_has_exactly_the_two_known_false_positives(gate_on):
    """And they are the two the sender exemption exists for. If a third ever
    appears, the exemption is not the answer — the predicate is wrong."""
    fps = [s for s in _real()
           if not is_promotional_content(_promo_text(s))
           and is_solicitation_content(s['text'])]
    assert len(fps) == 2
    blob = ' '.join(f['text'] for f in fps).lower()
    assert 'healow' in blob and 'mustang news' in blob


# ---------------------------------------------------------------------------
# Head-anchoring — load-bearing, not cosmetic.
# ---------------------------------------------------------------------------

ACORN = ("Confirm appointment time with Acorn to Oak for Monday Aug 10 after "
         "2:00 PM (or Aug 6 at 11:00 AM) to book the free consultation with "
         "Dr. Naramor")


def test_head_anchoring_saves_the_acorn_to_oak_obligation():
    """A REAL obligation whose TAIL says 'free consultation'. The ask is in the
    leading clause; the tail is context. Un-anchored this is a false positive."""
    assert is_solicitation_content(ACORN) is False
    # ... and prove anchoring is WHY: the tail alone does match.
    assert is_solicitation_content('Book a free consultation with Dr. Naramor') is True


def test_head_stops_at_the_first_clause_boundary():
    assert _solicitation_head('Do the thing, then subscribe to our list') == 'Do the thing'
    assert _solicitation_head('Do the thing (subscribe to our list)') == 'Do the thing'
    assert _solicitation_head('Do the thing - subscribe to our list') == 'Do the thing'
    assert _solicitation_head('Do the thing — subscribe to our list') == 'Do the thing'
    assert _solicitation_head('Do the thing; subscribe to our list') == 'Do the thing'
    assert _solicitation_head('Do the thing: subscribe to our list') == 'Do the thing'
    # a bare imperative with no boundary is entirely head
    assert _solicitation_head('Subscribe to our list') == 'Subscribe to our list'


def test_a_tail_mentioning_a_free_class_never_fires():
    assert is_solicitation_content(
        'Register Ari for fall gymnastics, the first intro class is free') is False


# ---------------------------------------------------------------------------
# Both families fire on their anchor specimens.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('text', [
    'Refer a friend with a dog to Camp Bow Wow Alpharetta',
    'Share your unique referral link for Elevate Martial Arts with friends',
    'Leave a Google Review for Play On! Studios if your child enjoyed camp',
    'Rate your recent purchase: Family Tree White Nectarines',
    'Submit a star rating, review title, and review summary',
    'Download the free KidHub app to discover, book, and track classes',
    'Visit Takajo Email Preference Center and request a secure link',
    'Verify your account as requested by the Account Security Team',
    'Sign up to receive the weekday Elul Journey emails from clergy',
])
def test_family_a_solicited_engagement(text):
    assert is_solicitation_content(text) is True


@pytest.mark.parametrize('text', [
    'Book a birthday party at The Little Gym Upper Westside',
    'Book a kids birthday party at Modern Martial Arts NYC',
    'Fill out the form to book a private gym rental at My Gym City Point',
    'Try a free Robofun STEAM class (no commitment)',
    'Download the preschool age calculator to check eligibility',
])
def test_family_b_prospecting_offer(text):
    assert is_solicitation_content(text) is True


@pytest.mark.parametrize('text', [
    'Swimsuit (plus a second one on swim lesson days)',
    'Small snack bag (no large backpacks, no dangling charms or items)',
    'Chairs and shade',
    'RSVP to Nathaniel\'s birthday party',
    'Complete NGS registration form and pay $541 registration fee',
    'Log in to Magnus Health and upload physician-signed forms',
    'Register child for fall after school programs via Sawyer',
    'Pay $100 Spirit Club fee via payment link on the PTO website',
])
def test_bare_obligations_never_fire(text):
    """The 'no child is the subject' instinct would have hidden most of these.
    Forty of the 100 real obligations name no child at all."""
    assert is_solicitation_content(text) is False


def test_rsvp_to_a_kids_party_is_not_booking_one():
    """One letter of difference in intent: attending a party you were invited
    to is an obligation; booking a venue's party package is a sale."""
    assert is_solicitation_content("RSVP to Cole's 4th Birthday Pool Party") is False
    assert is_solicitation_content('Book a birthday party at The Little Gym') is True


# ---------------------------------------------------------------------------
# Sender exemption — the narrowing that takes the last 2 FPs to zero.
# ---------------------------------------------------------------------------

HEALOW = {
    'text': ('Download the healow app (iOS or Android) and connect to the '
             'practice using code CJBICA, then log in with your portal '
             'credentials to access lab results'),
    'sender': 'Patient Portal <redacted@eclinicalmail.com>',
}
MUSTANG = {
    'text': ("Subscribe to Mustang News if you haven't already, to receive "
             'class list announcement and first-day preparation information'),
    'sender': 'West University Elementary PTO <redacted@westupto.ccsend.com>',
}


def test_clinical_sender_exemption_keeps_the_patient_portal_row(gate_on):
    assert is_solicitation_content(HEALOW['text']) is True   # predicate fires
    assert _run([HEALOW]) == []                              # guard keeps it


def test_school_pto_sender_exemption_keeps_the_class_list_row(gate_on):
    assert is_solicitation_content(MUSTANG['text']) is True
    assert _run([MUSTANG]) == []


def test_the_exemption_does_not_shield_a_promo_hit(gate_on):
    """The exemption is scoped to solicitation-ONLY hits. A row the incumbent
    already flagged behaves exactly as it did before, clinical sender or not —
    that is what keeps OFF byte-identical."""
    promo = {'text': 'Shop the sale: 40% off sitewide, use promo code SUMMER',
             'sender': 'Pediatrics <redacted@somepractice.com>'}
    assert is_promotional_content(promo['text']) is True
    assert len(_run([promo])) == 1


# ---------------------------------------------------------------------------
# Recoverability — nothing is ever deleted.
# ---------------------------------------------------------------------------

def test_every_hidden_row_carries_a_reason_and_is_footer_recoverable(gate_on):
    items = [_item(s) for s in _junk()]
    kept, filtered = apply_marketing_content_guard(items, item_kind='action')
    assert len(kept) + len(filtered) == len(items)
    assert filtered, 'expected the gate to flag something'
    for it in filtered:
        # 'marketing_content' is the reason main.py B3.3 persists via
        # mark_action_hidden -> the "We hid the following items" footer.
        assert it['_filter_reason'] == 'marketing_content'


def test_an_already_hidden_or_user_recovered_row_is_never_re_touched(gate_on):
    sol = {'task': 'Refer a friend with a dog to Camp Bow Wow',
           'sender': 'Camp <redacted@campbowwow.com>'}
    hidden = dict(sol, hidden_at='2026-08-01T00:00:00')
    recovered = dict(sol, user_unhidden_at='2026-08-01T00:00:00')
    for it in (hidden, recovered):
        kept, filtered = apply_marketing_content_guard([it], item_kind='action')
        assert filtered == [] and len(kept) == 1


# ---------------------------------------------------------------------------
# Flag: default OFF, read at call time, OFF byte-identical.
# ---------------------------------------------------------------------------

def test_flag_defaults_off(gate_off):
    assert solicitation_gate_enabled() is False


@pytest.mark.parametrize('val,expect', [
    ('1', True), ('true', True), ('YES', True), ('on', True),
    ('0', False), ('false', False), ('', False), ('maybe', False),
])
def test_flag_parsing(monkeypatch, val, expect):
    monkeypatch.setenv(FLAG, val)
    assert solicitation_gate_enabled() is expect


def test_flag_is_read_at_call_time(monkeypatch):
    it = {'task': 'Refer a friend with a dog to Camp Bow Wow',
          'sender': 'Camp <redacted@campbowwow.com>'}
    monkeypatch.delenv(FLAG, raising=False)
    assert apply_marketing_content_guard([dict(it)], item_kind='action')[1] == []
    monkeypatch.setenv(FLAG, '1')
    assert len(apply_marketing_content_guard([dict(it)], item_kind='action')[1]) == 1


def test_off_is_byte_identical_across_the_whole_corpus(monkeypatch):
    """OFF must reproduce the incumbent split exactly, row for row."""
    specs = _specimens()
    monkeypatch.delenv(FLAG, raising=False)
    off_kept, off_filtered = apply_marketing_content_guard(
        [_item(s) for s in specs], item_kind='action')
    expected = [s for s in specs if is_promotional_content(_promo_text(s))]
    # the incumbent's own verdicts, minus whatever _exempt_as_school keeps
    assert len(off_kept) + len(off_filtered) == len(specs)
    assert len(off_filtered) == 10
    assert all(any(f['task'] == e['text'] for e in expected) for f in off_filtered)


def test_flag_is_registered_in_known_flags():
    import web_server
    row = [r for r in web_server._KNOWN_FLAGS if r[0] == FLAG]
    assert len(row) == 1, f'{FLAG} must be registered exactly once in _KNOWN_FLAGS'
    name, kind, chain = row[0]
    assert kind == 'bool'          # default OFF
    assert chain == 'MARKETING_CONTENT_GUARD'   # honest 'effective' reporting


# ---------------------------------------------------------------------------
# EVENTS ARE INERT. Founder directive: events need to be perfect.
# ---------------------------------------------------------------------------

def test_gate_never_touches_events_even_with_the_flag_on(gate_on):
    """The guard is called with item_kind='event' for both 'events' and
    'coming_up' (main.py B3.3). Every solicitation-only specimen must survive
    that call untouched. If this ever fails, an event was hidden by a rule
    built for to-dos."""
    solicitation_only = [s for s in _specimens()
                         if is_solicitation_content(s['text'])
                         and not is_promotional_content(_promo_text(s))]
    assert len(solicitation_only) >= 20, 'expected a real sample to test with'
    assert _run(solicitation_only, item_kind='event') == []


def test_events_off_and_on_are_identical_across_the_whole_corpus(monkeypatch):
    items = [_item(s) for s in _specimens()]
    monkeypatch.delenv(FLAG, raising=False)
    off = apply_marketing_content_guard([dict(i) for i in items], item_kind='event')
    monkeypatch.setenv(FLAG, '1')
    on = apply_marketing_content_guard([dict(i) for i in items], item_kind='event')
    assert [i['task'] for i in off[0]] == [i['task'] for i in on[0]]
    assert [i['task'] for i in off[1]] == [i['task'] for i in on[1]]


def test_schedule_changes_are_inert_too(gate_on):
    it = {'change': 'Download the free KidHub app to book classes',
          'sender': 'Gym <redacted@m.mygym.com>'}
    assert apply_marketing_content_guard([it], item_kind='change')[1] == []


# ---------------------------------------------------------------------------
# is_promotional_content is untouched (it has a smart_scanner caller).
# ---------------------------------------------------------------------------

def test_is_promotional_content_did_not_widen(gate_on):
    """The separate-predicate contract. Every solicitation specimen the new
    gate catches must remain INVISIBLE to is_promotional_content, or the change
    has reached smart_scanner._is_camp_shaped_marketing by the back door."""
    for text in ('Refer a friend with a dog to Camp Bow Wow',
                 'Book a kids birthday party at Modern Martial Arts NYC',
                 'Try a free Robofun STEAM class',
                 'Download the free KidHub app to book classes',
                 'Subscribe to Mustang News',
                 'Leave a Google Review for Play On! Studios'):
        assert is_promotional_content(text) is False


def test_promotional_verdicts_on_the_corpus_do_not_move(gate_on):
    """Flag ON must not change a single is_promotional_content verdict: 10 on
    the JUNK half, 0 on the REAL half, exactly as before this change."""
    assert sum(1 for s in _junk() if is_promotional_content(_promo_text(s))) == 10
    assert sum(1 for s in _real() if is_promotional_content(_promo_text(s))) == 0


# ---------------------------------------------------------------------------
# Fail-open. An error keeps the item; the gate never raises into the pipeline.
# ---------------------------------------------------------------------------

def test_non_dict_rows_pass_through(gate_on):
    kept, filtered = apply_marketing_content_guard(
        ['not a dict', None, 42], item_kind='action')
    assert filtered == [] and len(kept) == 3


def test_none_and_empty_inputs(gate_on):
    assert apply_marketing_content_guard(None, item_kind='action') == ([], [])
    assert apply_marketing_content_guard([], item_kind='action') == ([], [])


def test_predicate_tolerates_junk_input():
    for bad in (None, '', '   ', 0, [], {}, object()):
        assert is_solicitation_content(bad) is False


def test_an_exploding_item_is_kept(gate_on):
    class Exploding(dict):
        def get(self, key, default=None):
            if key == 'task':
                raise RuntimeError('boom')
            return super().get(key, default)

    kept, filtered = apply_marketing_content_guard([Exploding()], item_kind='action')
    assert filtered == [] and len(kept) == 1
