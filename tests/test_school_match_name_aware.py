"""Name-aware school matching + nickname-aware name resolution.

THE SPECIMEN (Meg's four Magnus Health rows, 2026-08-03): "[Magnus Health]
Alerts - Action is required for Edward" was labelled Charlie,Louie with
evidence enrolled_program. attribution_rules._match_school requires ALL of a
kid's school tokens in the blob and comma-joins EVERY matching kid — Eddie's
school 'Fieldston Middle' has 'middle' absent from the blob so he misses,
his siblings' 'Ethical Culture Fieldston School' hits, and the pass never
reads the name in the text at all. Meanwhile _registered_first_names (the
name source for ten call sites, including the evidence classifier) reads
c['name'] only and ignores children.nicknames — so "Edward" resolved to
nobody even though Meg stored Eddie=["Edward"].

Two flags, both default OFF, byte-identical off, read at call time:
  * NICKNAME_RESOLVER — _registered_first_names also emits (alias_lower,
    roster_display) entries from children.nicknames. Alias matches require
    the possessive/"for <name>" frame (same bar as _COMMON_WORD_NAMES): the
    measured false positive is allisonrothbart's "Family Funday at Dan &
    Neha's" where "Dan" is an adult host but her son Daniel's stored
    nickname is "Dan".
  * SCHOOL_MATCH_NAME_AWARE — _match_school abstains (returns None) when
    the blob person-frames a name resolving to NO roster kid, and labels
    the resolved kid when it does. Unlabeled beats wrong.
"""

import copy
import pytest

import attribution_rules as ar
from attribution_rules import (
    _match_school,
    _person_frame_tokens,
    _registered_first_names,
    _registered_names_in_text,
    _possessive_or_for_names,
    _distinct_kid_displays,
    apply_explicit_name_attribution,
    apply_title_kid_override,
    apply_school_routing,
    apply_source_attribution_coherence,
    apply_camp_wide_kids,
    classify_attribution_evidence,
    stamp_attribution_evidence,
    EVIDENCE_ENROLLED_PROGRAM,
    EVIDENCE_INFERRED,
    EVIDENCE_NAMED_IN_SOURCE,
    EVIDENCE_SINGLE_KID,
)

NICK_FLAG = 'NICKNAME_RESOLVER'
SCHOOL_FLAG = 'SCHOOL_MATCH_NAME_AWARE'


# ------------------------------- fixtures ----------------------------------

def meg_roster(nicknames=True):
    return [
        {'name': 'Louie', 'school': 'Ethical Culture Fieldston School',
         'nicknames': ['Louis'] if nicknames else []},
        {'name': 'Charlie', 'school': 'Ethical Culture Fieldston School',
         'nicknames': ['Charles'] if nicknames else []},
        {'name': 'Eddie', 'school': 'Fieldston Middle',
         'nicknames': ['Edward'] if nicknames else []},
    ]


MAGNUS_SENDER = 'Magnus Health <noreply@magnushealth.com>'
# The four Magnus specimens: subject person-frames "for Edward"; the body
# carries the siblings' full school name (how Charlie+Louie school-matched
# in prod) but NOT 'middle' (why Eddie missed).
MAGNUS_SPECIMENS = [
    ("[Magnus Health] Alerts - Action is required for Edward",
     "Ethical Culture Fieldston School has requested that you "
     "update Edward's Vital Health Record."),
    ("[Magnus Health] Alerts - Action is required for Edward",
     "Ethical Culture Fieldston School requires Edward's health forms."),
    ("[Magnus Health] Alerts - Action is required for Edward",
     "Please log in. Ethical Culture Fieldston School: Edward's "
     "immunization record is incomplete."),
    ("[Magnus Health] Alerts - Action is required for Edward",
     "Reminder from Ethical Culture Fieldston School to update "
     "Edward's Vital Health Record."),
]


@pytest.fixture
def flags_off(monkeypatch):
    monkeypatch.delenv(NICK_FLAG, raising=False)
    monkeypatch.delenv(SCHOOL_FLAG, raising=False)


@pytest.fixture
def flags_on(monkeypatch):
    monkeypatch.setenv(NICK_FLAG, '1')
    monkeypatch.setenv(SCHOOL_FLAG, '1')


# ------------------- the four Magnus specimens, three states ----------------

@pytest.mark.parametrize('subject,body', MAGNUS_SPECIMENS)
def test_magnus_flag_off_reproduces_the_bug(flags_off, subject, body):
    """OFF = today's (wrong) behavior, byte-identical: every kid at the
    school, comma-joined, Eddie missing."""
    kid, _ = _match_school(meg_roster(), sender=MAGNUS_SENDER,
                           subject=subject, body=body)
    assert set(kid.split(',')) == {'Louie', 'Charlie'}


@pytest.mark.parametrize('subject,body', MAGNUS_SPECIMENS)
def test_magnus_both_flags_on_resolves_to_eddie(flags_on, subject, body):
    """Meg's nickname data resolves Edward -> Eddie. Pill shows the ROSTER
    name, never the alias."""
    kid, matched = _match_school(meg_roster(), sender=MAGNUS_SENDER,
                                 subject=subject, body=body)
    assert kid == 'Eddie'
    assert matched == 'Eddie'


@pytest.mark.parametrize('subject,body', MAGNUS_SPECIMENS)
def test_magnus_no_nicknames_abstains_unlabeled(flags_on, subject, body):
    """With her nicknames deleted (the 46-of-50 families state) the person
    'Edward' resolves to nobody -> ABSTAIN. Unlabeled beats wrong."""
    kid, matched = _match_school(meg_roster(nicknames=False),
                                 sender=MAGNUS_SENDER,
                                 subject=subject, body=body)
    assert kid is None and matched is None


def test_school_flag_alone_still_abstains(monkeypatch):
    """SCHOOL_MATCH_NAME_AWARE without NICKNAME_RESOLVER: 'Edward' cannot
    resolve (nickname entries not emitted) -> abstain, not wrong-label."""
    monkeypatch.delenv(NICK_FLAG, raising=False)
    monkeypatch.setenv(SCHOOL_FLAG, '1')
    subject, body = MAGNUS_SPECIMENS[0]
    kid, _ = _match_school(meg_roster(), sender=MAGNUS_SENDER,
                           subject=subject, body=body)
    assert kid is None


def test_charles_resolves_to_charlie(flags_on):
    kid, _ = _match_school(
        meg_roster(), sender=MAGNUS_SENDER,
        subject='Action is required for Charles',
        body="Ethical Culture Fieldston School: update Charles's "
             "Vital Health Record.")
    assert kid == 'Charlie'


def test_roster_name_in_frame_resolves_without_nickname_flag(monkeypatch):
    """A roster first name in the frame resolves under SCHOOL_MATCH_NAME_AWARE
    alone — the abstain half never needs nickname data."""
    monkeypatch.delenv(NICK_FLAG, raising=False)
    monkeypatch.setenv(SCHOOL_FLAG, '1')
    kid, _ = _match_school(
        meg_roster(nicknames=False), sender=MAGNUS_SENDER,
        subject='Action required',
        body="Ethical Culture Fieldston School: update Eddie's record.")
    assert kid == 'Eddie'


# --------------- school-wide mail must keep today's behavior ----------------

def test_school_blast_no_person_still_labels_all_matching_kids(flags_on):
    """What _match_school is FOR: genuinely school-wide mail naming no
    person keeps the multi-kid label with the flag ON."""
    kid, _ = _match_school(
        meg_roster(), sender='news@ecfs.org',
        subject='Ethical Culture Fieldston School Weekly',
        body='Field day is coming. Buses leave at 9.')
    assert set(kid.split(',')) == {'Louie', 'Charlie'}


@pytest.mark.parametrize('body', [
    "Ms. Johnson's class party is Friday",     # staff possessive = honorific
    "Valentine's Day party in the gym",        # holiday possessive
    "New Year's Eve countdown for families",   # holiday possessive
    "Wednesday's schedule is changed",         # calendar possessive
])
def test_non_person_possessives_do_not_trigger_abstain(flags_on, body):
    kid, _ = _match_school(
        meg_roster(), sender='news@ecfs.org',
        subject='Ethical Culture Fieldston School', body=body)
    assert set(kid.split(',')) == {'Louie', 'Charlie'}


def test_titlecase_for_does_not_trigger_abstain(flags_on):
    """'Register For Fall Programs' — Title-Case 'For' must not fire the
    for-frame (the frame requires lowercase 'for')."""
    kid, _ = _match_school(
        meg_roster(), sender='news@ecfs.org',
        subject='Register For Fall Programs - Ethical Culture Fieldston School',
        body='Sign up now.')
    assert set(kid.split(',')) == {'Louie', 'Charlie'}


def test_schools_own_name_in_possessive_is_not_a_person(flags_on):
    kid, _ = _match_school(
        meg_roster(), sender='news@ecfs.org',
        subject="Fieldston's Fall Fair - Ethical Culture Fieldston School",
        body='All welcome.')
    assert set(kid.split(',')) == {'Louie', 'Charlie'}


def test_unresolvable_person_abstains(flags_on):
    """A framed person matching NO roster child (name or alias): abstain."""
    kid, _ = _match_school(
        meg_roster(), sender='news@ecfs.org',
        subject='Ethical Culture Fieldston School',
        body="Please bring Marcus's signed form to the office.")
    assert kid is None


def test_no_school_match_is_unchanged_by_flag(flags_on):
    """The name-aware branch runs only after a school hit — a non-school
    email returns None either way (nothing to abstain from)."""
    kid, _ = _match_school(
        meg_roster(), sender='a@b.com',
        subject='Soccer practice', body="for Edward")
    assert kid is None


# ------------------- nickname resolver: the shared name list ----------------

def test_registered_first_names_off_is_byte_identical(flags_off):
    assert _registered_first_names(meg_roster()) == [
        ('louie', 'Louie'), ('charlie', 'Charlie'), ('eddie', 'Eddie')]


def test_registered_first_names_on_emits_alias_entries(flags_on):
    fn = _registered_first_names(meg_roster())
    assert ('louie', 'Louie') in fn and ('eddie', 'Eddie') in fn
    # alias key -> ROSTER display (a name the parent never typed is never
    # written back)
    assert ('edward', 'Eddie') in fn
    assert ('charles', 'Charlie') in fn
    assert ('louis', 'Louie') in fn


def test_no_nicknames_column_behaves_identically(flags_on):
    """A roster with no nicknames key at all (pre-migration shape) is
    untouched by the flag."""
    roster = [{'name': 'Ada', 'school': 'PS 6'}]
    assert _registered_first_names(roster) == [('ada', 'Ada')]


def test_alias_colliding_with_roster_name_is_skipped(flags_on):
    """A nickname equal to another kid's roster first name never remaps."""
    roster = [{'name': 'Eddie', 'nicknames': ['Charlie']},
              {'name': 'Charlie', 'nicknames': []}]
    fn = _registered_first_names(roster)
    assert fn == [('eddie', 'Eddie'), ('charlie', 'Charlie')]


def test_alias_claimed_by_two_kids_is_skipped(flags_on):
    roster = [{'name': 'Eddie', 'nicknames': ['Ed']},
              {'name': 'Edith', 'nicknames': ['Ed']}]
    fn = _registered_first_names(roster)
    assert ('ed', 'Eddie') not in fn and ('ed', 'Edith') not in fn


def test_alias_match_requires_naming_frame(flags_on):
    fn = _registered_first_names(meg_roster())
    # frame forms count
    assert _registered_names_in_text(
        "update Edward's Vital Health Record", fn) == ['Eddie']
    assert _registered_names_in_text(
        "Action is required for Edward", fn) == ['Eddie']
    # bare token does NOT (same bar as _COMMON_WORD_NAMES)
    assert _registered_names_in_text("Edward attended today", fn) == []
    # roster names keep their bare-token match (no stricter)
    assert _registered_names_in_text("Eddie attended today", fn) == ['Eddie']


def test_family_funday_dan_negative(flags_on):
    """PINNED false positive (measured on allisonrothbart's real row):
    'Family Funday at Dan & Neha's' — Dan is an adult host; her son
    Daniel's stored nickname is 'Dan'. Bare alias token must not match,
    and the explicit-name fill must leave the row Family."""
    roster = [{'name': 'Daniel', 'school': 'Little School',
               'nicknames': ['Dan']}]
    fn = _registered_first_names(roster)
    assert _registered_names_in_text("Family Funday at Dan & Neha's", fn) == []
    parsed = {'events': [{'title': "Family Funday at Dan & Neha's",
                          'child': 'Family', 'child_name': 'Family'}]}
    before = copy.deepcopy(parsed)
    assert apply_explicit_name_attribution(parsed, roster) == 0
    assert parsed == before


def test_possessive_or_for_names_resolves_alias(flags_on):
    fn = _registered_first_names(meg_roster())
    assert _possessive_or_for_names(
        "Complete Edward's Vital Health Record", fn) == ['Eddie']
    assert _possessive_or_for_names("Edward went home", fn) == []


def test_explicit_name_fill_writes_roster_display(flags_on):
    """A blank item naming the alias fills with the ROSTER name (Eddie),
    never the alias spelling (Edward)."""
    parsed = {'action_items': [
        {'task': "Update Edward's Vital Health Record", 'child_name': ''}]}
    assert apply_explicit_name_attribution(parsed, meg_roster()) == 1
    assert parsed['action_items'][0]['child_name'] == 'Eddie'


def test_title_override_corrects_wrong_kid_via_alias(flags_on):
    """The title-override pass (the one sanctioned label-flip) now catches
    the Edward rows: tagged Charlie, title possessive-names Edward ->
    flipped to Eddie."""
    parsed = {'action_items': [
        {'task': "Complete Edward's Vital Health Record",
         'child_name': 'Charlie', 'source_sender': MAGNUS_SENDER}]}
    assert apply_title_kid_override(parsed, meg_roster()) == 1
    it = parsed['action_items'][0]
    assert it['child_name'] == 'Eddie'
    assert it['_routing_source'] == 'title_explicit'


# ----------------- apply_school_routing end-to-end (the mint) ---------------

def _magnus_item(subject, body, child=''):
    return {'title': 'Update Vital Health Record', 'child_name': child,
            'source_sender': MAGNUS_SENDER, 'source_subject': subject,
            'description': body}


def test_school_routing_off_mints_wrong_label(flags_off):
    subject, body = MAGNUS_SPECIMENS[0]
    items = [_magnus_item(subject, body)]
    assert apply_school_routing(items, meg_roster()) == 1
    assert set(items[0]['child_name'].split(',')) == {'Louie', 'Charlie'}


def test_school_routing_on_routes_to_eddie(flags_on):
    subject, body = MAGNUS_SPECIMENS[0]
    items = [_magnus_item(subject, body)]
    assert apply_school_routing(items, meg_roster()) == 1
    assert items[0]['child_name'] == 'Eddie'


def test_school_routing_on_no_nicknames_leaves_unlabeled(flags_on):
    subject, body = MAGNUS_SPECIMENS[0]
    items = [_magnus_item(subject, body)]
    assert apply_school_routing(items, meg_roster(nicknames=False)) == 0
    assert items[0]['child_name'] == ''


# ------------- evidence classifier: stop certifying the unchecked -----------

def _evidence_args(children, subject, body, tagged):
    it = {'child_name': tagged, 'source_sender': MAGNUS_SENDER,
          'source_subject': subject, 'gmail_id': 'g1'}
    lookup = {'g1': {'subject': subject, 'body': body}}
    fn = _registered_first_names(children)
    return it, fn, lookup


def test_evidence_off_stamps_enrolled_program_blind(flags_off):
    subject, body = MAGNUS_SPECIMENS[0]
    it, fn, lookup = _evidence_args(meg_roster(), subject, body, 'Louie,Charlie')
    ev = classify_attribution_evidence(it, fn, meg_roster(), lookup, None, False)
    assert ev == EVIDENCE_ENROLLED_PROGRAM  # the bug: certified, never checked


def test_evidence_on_no_longer_certifies_wrong_kids(flags_on):
    subject, body = MAGNUS_SPECIMENS[0]
    it, fn, lookup = _evidence_args(meg_roster(), subject, body, 'Louie,Charlie')
    ev = classify_attribution_evidence(it, fn, meg_roster(), lookup, None, False)
    assert ev == EVIDENCE_INFERRED


def test_evidence_on_right_kid_is_grounded(flags_on):
    """A row correctly tagged Eddie with 'Edward's' in the source now stamps
    named_in_source — the alias grounds it in the email itself."""
    subject, body = MAGNUS_SPECIMENS[0]
    it, fn, lookup = _evidence_args(meg_roster(), subject, body, 'Eddie')
    ev = classify_attribution_evidence(it, fn, meg_roster(), lookup, None, False)
    assert ev == EVIDENCE_NAMED_IN_SOURCE


def test_single_kid_household_survives_nickname_entries(flags_on):
    """A one-kid family with a nickname must NOT lose single_kid_household
    evidence to the extra alias entry (kid names are rescue credentials)."""
    roster = [{'name': 'Daniel', 'school': 'Little School',
               'nicknames': ['Dan']}]
    parsed = {'events': [{'title': 'Soccer practice',
                          'child_name': 'Daniel',
                          'source_sender': 'coach@club.com',
                          'source_subject': 'Practice'}]}
    tally = stamp_attribution_evidence(parsed, roster)
    assert tally == {EVIDENCE_SINGLE_KID: 1}


# ---------------- per-kid-count consumers stay per-kid ----------------------

def test_distinct_kid_displays(flags_on):
    fn = _registered_first_names(meg_roster())
    assert _distinct_kid_displays(fn) == ['Louie', 'Charlie', 'Eddie']


def test_single_kid_family_gates_still_hold(flags_on):
    """Coherence + camp-wide '2+ kids' early returns count KIDS, not list
    entries: a one-kid family with a nickname is still a no-op."""
    roster = [{'name': 'Daniel', 'nicknames': ['Dan']}]
    parsed = {'events': [
        {'title': 'A', 'child_name': '', 'gmail_id': 'g1'},
        {'title': 'B', 'child_name': 'Daniel', 'gmail_id': 'g1'}]}
    before = copy.deepcopy(parsed)
    assert apply_source_attribution_coherence(parsed, roster) == 0
    assert parsed == before
    assert apply_camp_wide_kids(parsed, roster) == 0
    assert parsed == before


# ------------------------- guardrails on scope ------------------------------

def test_tier4_dictionary_not_consulted(flags_on, monkeypatch):
    """kid_nicknames.py (the tier-4 curated dictionary) has its own
    conservative philosophy and its own tier — these passes must read ONLY
    children.nicknames, never the dictionary."""
    import kid_nicknames

    def _boom(*a, **k):
        raise AssertionError('kid_nicknames.find_class consulted')

    monkeypatch.setattr(kid_nicknames, 'find_class', _boom)
    subject, body = MAGNUS_SPECIMENS[0]
    fn = _registered_first_names(meg_roster())
    assert _registered_names_in_text(body, fn) == ['Eddie']
    kid, _ = _match_school(meg_roster(), sender=MAGNUS_SENDER,
                           subject=subject, body=body)
    assert kid == 'Eddie'


def test_person_frame_tokens_shapes():
    assert _person_frame_tokens("Action is required for Edward") == ['edward']
    assert _person_frame_tokens("update Edward's record") == ['edward']
    assert _person_frame_tokens("James' backpack") == ['james']
    assert _person_frame_tokens("Register For Fall Programs") == []
    assert _person_frame_tokens("Ms. Johnson's class") == []
    assert _person_frame_tokens("Valentine's Day") == []
    assert _person_frame_tokens("Friday's assembly") == []
    assert _person_frame_tokens("the school's mission") == []  # lowercase


def test_flag_off_and_absent_are_byte_identical(monkeypatch):
    subject, body = MAGNUS_SPECIMENS[0]
    results = []
    for state in ('absent', '0'):
        for flag in (NICK_FLAG, SCHOOL_FLAG):
            if state == 'absent':
                monkeypatch.delenv(flag, raising=False)
            else:
                monkeypatch.setenv(flag, '0')
        results.append((
            _registered_first_names(meg_roster()),
            _match_school(meg_roster(), sender=MAGNUS_SENDER,
                          subject=subject, body=body),
        ))
    assert results[0] == results[1]
