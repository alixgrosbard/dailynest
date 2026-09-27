"""provenance_floor + brownout wiring (2026-08-14, the spend-cap incident).

INCIDENT: the Anthropic account hit its monthly spend cap 2026-08-12T21:00Z.
Every model call failed 400, the classifier failed OPEN, and the first-digest
AI review's fail-open was counted as "0 findings -> PASS" — so brand-new
customers received a U-Haul quote, an S.F. Chronicle salary article, a tech
newsletter, and another app's "your daily digest has arrived" email rendered
as kid events.

What this file pins:
  - the four incident items evaluate as UNPROVEN against a realistic vocab;
  - a kid-named item, a school-vocab item, a watched-sender item, a
    .edu-sender item, and a user-submitted item all pass;
  - stored kid attribution (item['child']) alone is NOT proof;
  - flag OFF / enforce=False = apply_floor NEVER mutates parsed_data
    (byte-identical pin) and never calls a mark_* method;
  - enforce hides RECOVERABLY via db.mark_*_hidden and KEEPS items when the
    mark returns False, raises, or the item has no persisted id;
  - brownout: review usage carrying call_failed=True + the flag ON triggers
    the deterministic floor in both digest_safety_gate paths; flag OFF does
    not;
  - AI_REVIEW_ALL_DIGESTS_ENABLED gating (should_run_pre_render_review):
    the two first-digest flags stay prerequisites, the new flag only widens
    the trigger beyond the sentinel.
"""
import copy
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import digest_safety_gate as gate                               # noqa: E402
import provenance_floor as pf                                   # noqa: E402
from digest_spotcheck import review_first_digest                # noqa: E402


# ---------------------------------------------------------------- fixtures

def _children():
    """Realistic roster: two kids, a school, a camp, activities, keywords —
    the shape db.get_user_children returns (list fields already decoded)."""
    return [
        {'name': 'Jack', 'nicknames': ['Jackie'],
         'school': 'Hillcrest Elementary School',
         'camp': 'Camp Birchwood',
         'programs': [{'name': 'Camp Birchwood', 'type': 'day_camp'}],
         'activities': ['Tennis', 'Swim Team'],
         'keywords': ['Room 204', 'Ms. Rivera'],
         'class_identifier': 'Rivera'},
        {'name': 'Lucie', 'nicknames': [],
         'school': 'Hillcrest Elementary School',
         'camp': '', 'programs': [], 'activities': ['Ballet'],
         'keywords': []},
    ]


def _detected_camps():
    return [{'domain': 'campbirchwood.org', 'camp_name': 'Camp Birchwood',
             'confidence': 0.9}]


def _watched_senders():
    return [{'sender_pattern': 'teacher@hillcrest.org', 'label': 'Teacher'},
            {'sender_pattern': 'pta-hillcrest.com', 'label': 'PTA'}]


@pytest.fixture
def vocab():
    return pf.build_vocabulary(_children(), _detected_camps(),
                               _watched_senders())


class _FakeDB:
    """Just enough Database for apply_floor + the gate paths."""

    def __init__(self, children=None, camps=None, watched=None,
                 mark_result=True, mark_raises=False):
        self.children = _children() if children is None else children
        self.camps = _detected_camps() if camps is None else camps
        self.watched = _watched_senders() if watched is None else watched
        self.mark_result = mark_result
        self.mark_raises = mark_raises
        self.hidden = []
        self.claude_calls = []

    def get_user_children(self, user_id):
        return self.children

    def get_detected_camps(self, user_id):
        return self.camps

    def get_user_watched_senders(self, user_id):
        return self.watched

    def mark_event_hidden(self, user_id, pid, reason):
        if self.mark_raises:
            raise RuntimeError('db down')
        self.hidden.append(('event', pid, reason))
        return self.mark_result

    def mark_action_hidden(self, user_id, pid, reason):
        if self.mark_raises:
            raise RuntimeError('db down')
        self.hidden.append(('action', pid, reason))
        return self.mark_result

    def record_claude_call(self, *a, **k):
        self.claude_calls.append((a, k))

    def log_quality_event(self, *a, **k):
        pass


# The four real incident items, verbatim shape (title + sender), each with a
# persisted id so enforcement has a recoverable row to act on.
def _incident_items():
    return [
        {'title': 'U-Haul truck rental quote',
         'description': 'Your reservation quote for a 15ft truck',
         'source_sender': 'U-Haul <noreply@uhaul.com>',
         'event_id': 'ev-uhaul'},
        {'title': 'What tech workers earn in San Francisco',
         'source_sender': 'S.F. Chronicle <newsletters@sfchronicle.com>',
         'event_id': 'ev-chronicle'},
        {'title': 'This week in cloud infrastructure',
         'source_sender': 'TechBrief <hello@techbrief.io>',
         'event_id': 'ev-techbrief'},
        {'title': 'Your daily digest has arrived',
         'source_sender': 'OtherApp <digest@otherapp.com>',
         'event_id': 'ev-otherapp'},
    ]


# ------------------------------------------------- incident items: unproven

def test_all_four_incident_items_are_unproven(vocab):
    for item in _incident_items():
        assert pf.item_provenance(item, vocab) is None, item['title']


def test_evaluate_partitions_incident_items_as_unproven(vocab):
    proven = {'title': "Jack's swim meet", 'event_id': 'ev-jack'}
    kept, unproven = pf.evaluate(_incident_items() + [proven], vocab)
    assert kept == [proven]
    assert len(unproven) == 4


def test_incident_junk_misattributed_to_a_real_kid_is_still_unproven(vocab):
    """The core incident lesson: during the outage junk got mis-attributed
    to real kids, so the stored kid pill is the corrupted signal, never the
    proof."""
    for item in _incident_items():
        poisoned = dict(item, child='Jack', child_name='Jack')
        assert pf.item_provenance(poisoned, vocab) is None, item['title']


# --------------------------------------------------------- proven signals

def test_kid_name_in_text_passes(vocab):
    assert pf.item_provenance(
        {'title': "Jack's swim meet Saturday"}, vocab) == 'kid_name'


def test_kid_nickname_passes(vocab):
    assert pf.item_provenance(
        {'title': 'Pick up Jackie early today'}, vocab) == 'kid_name'


def test_school_vocabulary_token_passes(vocab):
    assert pf.item_provenance(
        {'title': 'Book fair volunteers needed',
         'description': 'Hillcrest families welcome'},
        vocab) == 'family_vocabulary'


def test_activity_and_teacher_keyword_pass(vocab):
    assert pf.item_provenance(
        {'task': 'Sign up for tennis clinic'}, vocab) == 'family_vocabulary'
    assert pf.item_provenance(
        {'title': 'Note from Ms. Rivera'}, vocab) == 'family_vocabulary'


def test_camp_name_in_sender_display_passes(vocab):
    assert pf.item_provenance(
        {'title': 'Week 3 wrap-up',
         'source_sender': 'Camp Birchwood <news@mailer.example.com>'},
        vocab) == 'family_vocabulary'


def test_watched_sender_email_passes(vocab):
    assert pf.item_provenance(
        {'title': 'A note about next week',
         'source_sender': 'Ms. Teacher <teacher@hillcrest.org>'},
        vocab) == 'known_sender'


def test_watched_sender_domain_pattern_passes(vocab):
    assert pf.item_provenance(
        {'title': 'Meeting minutes',
         'sender': 'news@pta-hillcrest.com'},
        vocab) == 'known_sender'


def test_detected_camp_domain_passes_including_subdomain(vocab):
    assert pf.item_provenance(
        {'title': 'Bus pickup moved',
         'source_sender': 'office@campbirchwood.org'},
        vocab) == 'known_sender'
    assert pf.item_provenance(
        {'title': 'Bus pickup moved',
         'source_sender': 'office@mail.campbirchwood.org'},
        vocab) == 'known_sender'


def test_edu_and_k12_senders_pass(vocab):
    assert pf.item_provenance(
        {'title': 'Orientation packet',
         'source_sender': 'registrar@university.edu'},
        vocab) == 'known_sender'
    assert pf.item_provenance(
        {'title': 'Bus route change',
         'source_sender': 'transport@lincoln.k12.ca.us'},
        vocab) == 'known_sender'


def test_user_submitted_sms_and_forward_pass(vocab):
    assert pf.item_provenance(
        {'title': 'Randomly worded note with no vocab',
         'source_email_id': 'sms-SM123abc'},
        vocab) == 'user_submitted'
    assert pf.item_provenance(
        {'title': 'Another note', 'gmail_id': 'fwd-9f2c'},
        vocab) == 'user_submitted'


def test_k12_district_domain_without_state_suffix_passes(vocab):
    """Cobb County (GA) mails from cobbk12.org, not name.k12.ga.us."""
    assert pf.item_provenance(
        {'title': 'Band glove pick-up at Spirit Shack',
         'source_sender': 'Harrison High <noreply@cobbk12.org>'},
        vocab) == 'known_sender'
    assert pf.item_provenance(
        {'title': 'Glove pickup', 'source_sender': 'lmms@mail.cobbk12.org'},
        vocab) == 'known_sender'


def test_school_life_rows_are_never_unproven(vocab):
    """Kristin Pinnell, 2026-09-02: the brownout floor hid these from a
    high-schooler's first letter because her kids had no vocabulary on
    file. School life by its own words is proof enough."""
    for title in (
        'First Band Concert of the Year',
        'Band football game (polos and shorts)',
        'ASVAB Career Assessment',
        'Music College Fair',
        'Register and pay $15 for the PSAT on MyPaymentsPlus',
        'Register student for Dual Enrollment Chat & Chew',
        'Picture Day at Harrison High',
        'Virtual Financial Aid Night',
        'Submit marching band field trip form',
    ):
        assert pf.item_provenance({'title': title}, vocab) == 'school_life', title


def test_school_life_regex_does_not_admit_the_incident_junk(vocab):
    for title in (
        'Your U-Haul quote is ready',
        'S.F. Chronicle: what tech salaries look like now',
        'Your daily digest has arrived',
        'Weekly tech newsletter: 10 tools to try',
        'Summer day camp for kids: family fun at school!',
    ):
        assert pf.item_provenance({'title': title}, vocab) is None, title


def test_generic_tokens_alone_never_prove(vocab):
    """'school', 'camp', 'kids', 'summer', 'day', 'family' are in half the
    marketing on the internet — the stoplist keeps them out of the vocab."""
    assert pf.item_provenance(
        {'title': 'Summer day camp for kids — family fun at school!'},
        vocab) is None


# ------------------------------------------------------------- vocabulary

def test_build_vocabulary_applies_stoplist_and_min_length():
    v = pf.build_vocabulary(_children(), _detected_camps(),
                            _watched_senders())
    assert 'hillcrest' in v['vocab_tokens']
    assert 'birchwood' in v['vocab_tokens']
    assert 'tennis' in v['vocab_tokens']
    # generic / short / numeric tokens excluded
    for generic in ('school', 'camp', 'elementary', 'day', 'room', '204'):
        assert generic not in v['vocab_tokens'], generic
    assert {'jack', 'jackie', 'lucie'} <= v['kid_names']
    assert 'teacher@hillcrest.org' in v['sender_patterns']
    assert {'hillcrest.org', 'pta-hillcrest.com',
            'campbirchwood.org'} <= v['sender_domains']


def test_build_vocabulary_never_raises_on_garbage_rows():
    v = pf.build_vocabulary([None, 'x', {}, {'nicknames': 'solo-string'}],
                            [None, {}], ['bad', None, {}])
    assert isinstance(v, dict)


# -------------------------------------------------- flag OFF: byte-identical

def test_floor_enabled_reads_env(monkeypatch):
    monkeypatch.delenv('PROVENANCE_FLOOR_ENABLED', raising=False)
    assert pf.floor_enabled() is False
    for raw in ('1', 'true', 'yes', 'on', 'ON', ' 1 '):
        monkeypatch.setenv('PROVENANCE_FLOOR_ENABLED', raw)
        assert pf.floor_enabled() is True, raw
    for raw in ('0', 'false', 'no', 'off', '', 'banana'):
        monkeypatch.setenv('PROVENANCE_FLOOR_ENABLED', raw)
        assert pf.floor_enabled() is False, raw


def _parsed_with_junk():
    items = _incident_items()
    return {
        'summary': 'A busy week.',
        'events': [items[0], items[1],
                   {'title': "Jack's swim meet", 'event_id': 'ev-jack'}],
        'coming_up': [items[2]],
        'action_items': [
            {'task': 'Claim your U-Haul discount',
             'source_sender': 'promo@uhaul.com', '_action_id': 'ac-junk'},
            {'task': 'Sign Lucie permission slip', '_action_id': 'ac-lucie'},
        ],
        'items_to_bring': [
            {'item': 'Your daily digest has arrived',
             'source_sender': 'OtherApp <digest@otherapp.com>',
             'item_id': 'it-otherapp'},
        ],
        'schedule_changes': [],
    }


def test_shadow_never_mutates_parsed_data_byte_identical_pin(capsys):
    """The OFF pin: enforce=False logs and changes NOTHING — parsed_data is
    deep-equal AND no mark_* call is ever made."""
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    hidden = pf.apply_floor(db, 'u1', 'parent@example.com', parsed,
                            enforce=False)
    assert hidden == 0
    assert parsed == before
    assert db.hidden == []
    out = capsys.readouterr().out
    assert '[provenance-floor] SHADOW would-hide' in out


def test_shadow_is_what_the_pipeline_runs_when_flag_off(monkeypatch):
    """floor_enabled() is the enforce argument at the B4.7 call site — flag
    unset means enforce=False, the byte-identical path above."""
    monkeypatch.delenv('PROVENANCE_FLOOR_ENABLED', raising=False)
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    pf.apply_floor(db, 'u1', 'p@example.com', parsed,
                   enforce=pf.floor_enabled())
    assert parsed == before and db.hidden == []


# ----------------------------------------------------------------- enforce

def test_enforce_hides_recoverably_and_keeps_proven(capsys):
    db = _FakeDB()
    parsed = _parsed_with_junk()
    hidden = pf.apply_floor(db, 'u1', 'parent@example.com', parsed,
                            enforce=True)
    assert hidden == 5
    assert [e['title'] for e in parsed['events']] == ["Jack's swim meet"]
    assert parsed['coming_up'] == []
    assert [a['task'] for a in parsed['action_items']] == [
        'Sign Lucie permission slip']
    assert parsed['items_to_bring'] == []
    assert ('event', 'ev-uhaul', 'unproven') in db.hidden
    assert ('event', 'ev-chronicle', 'unproven') in db.hidden
    assert ('event', 'ev-techbrief', 'unproven') in db.hidden
    assert ('action', 'ac-junk', 'unproven') in db.hidden
    assert ('action', 'it-otherapp', 'unproven') in db.hidden
    assert '[provenance-floor] HIDE' in capsys.readouterr().out


def test_enforce_keeps_item_when_mark_returns_false():
    db = _FakeDB(mark_result=False)
    parsed = {'events': [_incident_items()[0]], 'coming_up': [],
              'action_items': [], 'items_to_bring': []}
    hidden = pf.apply_floor(db, 'u1', 'p@example.com', parsed, enforce=True)
    assert hidden == 0
    assert len(parsed['events']) == 1  # False = can't recover = keep


def test_enforce_keeps_item_when_mark_raises():
    db = _FakeDB(mark_raises=True)
    parsed = {'events': [_incident_items()[0]], 'coming_up': [],
              'action_items': [], 'items_to_bring': []}
    hidden = pf.apply_floor(db, 'u1', 'p@example.com', parsed, enforce=True)
    assert hidden == 0
    assert len(parsed['events']) == 1


def test_enforce_keeps_item_with_no_persisted_id():
    db = _FakeDB()
    parsed = {'events': [{'title': 'Totally unproven junk',
                          'source_sender': 'x@junk.com'}],
              'coming_up': [], 'action_items': [], 'items_to_bring': []}
    hidden = pf.apply_floor(db, 'u1', 'p@example.com', parsed, enforce=True)
    assert hidden == 0
    assert len(parsed['events']) == 1 and db.hidden == []


def test_empty_vocabulary_skips_entirely(capsys):
    """A profile-less account (no kids, no senders) gives the floor nothing
    to prove against — enforcing would hide EVERYTHING, so it must skip."""
    db = _FakeDB(children=[], camps=[], watched=[])
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    hidden = pf.apply_floor(db, 'u1', 'p@example.com', parsed, enforce=True)
    assert hidden == 0 and parsed == before and db.hidden == []
    assert 'no vocabulary on file' in capsys.readouterr().out


def test_apply_floor_fails_open_on_internal_error(capsys):
    """Any internal exception leaves parsed_data untouched and logs the
    non-fatal skip line."""
    db = _FakeDB()
    hidden = pf.apply_floor(db, 'u1', 'p@example.com', None, enforce=True)
    assert hidden == 0
    assert '[provenance-floor] skipped (non-fatal)' in capsys.readouterr().out


def test_apply_floor_fails_open_when_db_reads_raise():
    class _BrokenDB:
        def get_user_children(self, uid):
            raise RuntimeError('locked')

        def get_detected_camps(self, uid):
            raise RuntimeError('locked')

        def get_user_watched_senders(self, uid):
            raise RuntimeError('locked')

    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    # All three reads failing = empty vocab = skip, nothing hidden.
    assert pf.apply_floor(_BrokenDB(), 'u1', 'p@x.com', parsed,
                          enforce=True) == 0
    assert parsed == before


# ------------------------------------------------- call_failed marker (3a)

class _RaisingClient:
    """Stands in for anthropic.Anthropic() during the brownout: every call
    raises the 400 the spend cap produces."""

    def __init__(self):
        self.messages = self

    def create(self, **kwargs):
        raise RuntimeError(
            '400 You have reached your specified API usage limits.')


class _CleanClient:
    def __init__(self, text='{"findings": []}'):
        self._text = text
        self.messages = self

    def create(self, **kwargs):
        class _U:
            input_tokens, output_tokens = 100, 10

        class _B:
            text = self._text

        class _M:
            content = [_B()]
            usage = _U()
        return _M()


def test_review_failure_sets_call_failed_marker():
    findings, verdicts, usage = review_first_digest(
        _RaisingClient(), 'digest text', _children(), user='p@x.com')
    assert findings == [] and verdicts == []
    assert usage.get('call_failed') is True
    assert usage['input_tokens'] == 0 and usage['output_tokens'] == 0


def test_review_success_does_not_set_call_failed():
    findings, verdicts, usage = review_first_digest(
        _CleanClient(), 'digest text', _children(), user='p@x.com')
    assert findings == []
    assert 'call_failed' not in usage


# ----------------------------------------------------- brownout floor (3b)

def _mock_failed_review(monkeypatch):
    import digest_spotcheck

    def _failed(client, text, children, parsed_data=None, user='',
                model='m', today=None):
        return [], [], {'input_tokens': 0, 'output_tokens': 0,
                        'call_failed': True}
    monkeypatch.setattr(digest_spotcheck, 'review_first_digest', _failed)
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: object())


def _mock_unreadable_review(monkeypatch):
    """The call SUCCEEDED but the verdict could not be read (garbage JSON,
    wrong shape, or max_tokens truncation) — the parse_failed marker.
    2026-08-17: prod hit this daily and only call_failed engaged the floor."""
    import digest_spotcheck

    def _unreadable(client, text, children, parsed_data=None, user='',
                    model='m', today=None):
        return [], [], {'input_tokens': 900, 'output_tokens': 4096,
                        'parse_failed': True}
    monkeypatch.setattr(digest_spotcheck, 'review_first_digest', _unreadable)
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: object())


class _FakeSender:
    def generate_and_send(self, recipients, parsed_data, email_count,
                          dry_run=False):
        assert dry_run is True
        return {'text': 'rendered digest text'}


def test_prerender_brownout_flag_on_enforces_floor(monkeypatch, capsys):
    _mock_failed_review(monkeypatch)
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    db = _FakeDB()
    parsed = _parsed_with_junk()
    gate.run_first_digest_review_with_autofix(
        db, 'u-brownout-1', _FakeSender(), parsed, 5,
        user_email='p@example.com')
    assert ('event', 'ev-uhaul', 'unproven') in db.hidden
    assert [e['title'] for e in parsed['events']] == ["Jack's swim meet"]
    out = capsys.readouterr().out
    assert ('BROWNOUT: AI unavailable, deterministic floor enforced'
            in out)


def test_prerender_brownout_flag_off_does_nothing(monkeypatch):
    _mock_failed_review(monkeypatch)
    monkeypatch.delenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', raising=False)
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    gate.run_first_digest_review_with_autofix(
        db, 'u-brownout-2', _FakeSender(), parsed, 5,
        user_email='p@example.com')
    assert parsed == before and db.hidden == []


def test_prerender_parse_failure_enforces_floor(monkeypatch, capsys):
    """An unreadable verdict is the same outage shape as a failed call:
    the model's opinion never reached us, so the deterministic floor is
    the fallback (2026-08-17, after daily prod parse failures shipped
    with zero review effect and zero fallback)."""
    _mock_unreadable_review(monkeypatch)
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    db = _FakeDB()
    parsed = _parsed_with_junk()
    gate.run_first_digest_review_with_autofix(
        db, 'u-parsefail-1', _FakeSender(), parsed, 5,
        user_email='p@example.com')
    assert ('event', 'ev-uhaul', 'unproven') in db.hidden
    assert ('BROWNOUT: AI unavailable, deterministic floor enforced'
            in capsys.readouterr().out)


def test_gate_path_parse_failure_enforces_floor(monkeypatch, capsys):
    _mock_unreadable_review(monkeypatch)
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    db = _FakeDB()
    parsed = _parsed_with_junk()
    findings = gate.check_first_digest_ai_review(
        db, 'u-parsefail-gate-1', 'digest text', _children(),
        user_email='p@example.com', parsed_data=parsed)
    assert findings == []                      # never blocks the send
    assert ('event', 'ev-uhaul', 'unproven') in db.hidden


def test_prerender_parse_failure_flag_off_does_nothing(monkeypatch):
    _mock_unreadable_review(monkeypatch)
    monkeypatch.delenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', raising=False)
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    gate.run_first_digest_review_with_autofix(
        db, 'u-parsefail-2', _FakeSender(), parsed, 5,
        user_email='p@example.com')
    assert parsed == before and db.hidden == []


def test_prerender_clean_review_never_touches_floor(monkeypatch):
    """A review that RAN (no call_failed) must not trigger the floor even
    with the brownout flag on — the flag covers outages only."""
    import digest_spotcheck

    def _clean(client, text, children, parsed_data=None, user='',
               model='m', today=None):
        return [], [], {'input_tokens': 100, 'output_tokens': 10}
    monkeypatch.setattr(digest_spotcheck, 'review_first_digest', _clean)
    monkeypatch.setattr(gate, '_build_first_digest_review_client',
                        lambda: object())
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    gate.run_first_digest_review_with_autofix(
        db, 'u-brownout-3', _FakeSender(), parsed, 5,
        user_email='p@example.com')
    assert parsed == before and db.hidden == []


def test_gate_path_brownout_flag_on_enforces_floor(monkeypatch, capsys):
    """check_first_digest_ai_review (the gate's own review call) also
    enforces the floor on call_failed + flag on. Recoverable DB hides only;
    findings still resolve to [] so the send is never blocked."""
    _mock_failed_review(monkeypatch)
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    db = _FakeDB()
    parsed = _parsed_with_junk()
    findings = gate.check_first_digest_ai_review(
        db, 'u-brownout-gate-1', 'digest text', _children(),
        user_email='p@example.com', parsed_data=parsed)
    assert findings == []                      # never blocks the send
    assert ('event', 'ev-uhaul', 'unproven') in db.hidden
    assert ('BROWNOUT: AI unavailable, deterministic floor enforced'
            in capsys.readouterr().out)


def test_gate_path_brownout_flag_off_does_nothing(monkeypatch):
    _mock_failed_review(monkeypatch)
    monkeypatch.delenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', raising=False)
    db = _FakeDB()
    parsed = _parsed_with_junk()
    before = copy.deepcopy(parsed)
    findings = gate.check_first_digest_ai_review(
        db, 'u-brownout-gate-2', 'digest text', _children(),
        user_email='p@example.com', parsed_data=parsed)
    assert findings == []
    assert parsed == before and db.hidden == []


def test_gate_path_tolerates_call_failed_with_no_parsed_data(monkeypatch):
    """Both call sites must tolerate the extra usage key — the gate can be
    called without parsed_data and must still fail open, never raise."""
    _mock_failed_review(monkeypatch)
    monkeypatch.setenv('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED', '1')
    findings = gate.check_first_digest_ai_review(
        _FakeDB(), 'u-brownout-gate-3', 'digest text', _children(),
        user_email='p@example.com', parsed_data=None)
    assert findings == []


# ------------------------------------------ AI_REVIEW_ALL_DIGESTS gating (3c)

def _set_flags(monkeypatch, review=None, autofix=None, all_digests=None):
    for name, val in (('FIRST_DIGEST_AI_REVIEW_ENABLED', review),
                      ('FIRST_DIGEST_AI_AUTOFIX_ENABLED', autofix),
                      ('AI_REVIEW_ALL_DIGESTS_ENABLED', all_digests)):
        if val is None:
            monkeypatch.delenv(name, raising=False)
        else:
            monkeypatch.setenv(name, val)


def test_all_digests_flag_reads_env(monkeypatch):
    monkeypatch.delenv('AI_REVIEW_ALL_DIGESTS_ENABLED', raising=False)
    assert gate.ai_review_all_digests_enabled() is False
    monkeypatch.setenv('AI_REVIEW_ALL_DIGESTS_ENABLED', '1')
    assert gate.ai_review_all_digests_enabled() is True


def test_first_digest_behavior_unchanged_when_new_flag_off(monkeypatch):
    _set_flags(monkeypatch, review='1', autofix='1', all_digests=None)
    assert gate.should_run_pre_render_review(
        gate.FIRST_DIGEST_SENTINEL) is True
    assert gate.should_run_pre_render_review(None) is False
    assert gate.should_run_pre_render_review('scheduled') is False


def test_all_digests_on_widens_trigger_to_every_send(monkeypatch):
    _set_flags(monkeypatch, review='1', autofix='1', all_digests='1')
    assert gate.should_run_pre_render_review(None) is True
    assert gate.should_run_pre_render_review('scheduled') is True
    assert gate.should_run_pre_render_review(
        gate.FIRST_DIGEST_SENTINEL) is True


def test_existing_flags_stay_prerequisites(monkeypatch):
    # all-digests on, but the review flag dark: nothing runs.
    _set_flags(monkeypatch, review=None, autofix='1', all_digests='1')
    assert gate.should_run_pre_render_review(None) is False
    assert gate.should_run_pre_render_review(
        gate.FIRST_DIGEST_SENTINEL) is False
    # all-digests on, but autofix dark: nothing runs.
    _set_flags(monkeypatch, review='1', autofix=None, all_digests='1')
    assert gate.should_run_pre_render_review(None) is False
    # everything dark: nothing runs, sentinel or not.
    _set_flags(monkeypatch)
    assert gate.should_run_pre_render_review(
        gate.FIRST_DIGEST_SENTINEL) is False


def test_new_flags_are_registered_in_admin_flags():
    """House rule: /admin/flags is the only sanctioned readout of live flag
    state, so every new flag must be in the registry, with the all-digests
    flag chained to the autofix chain it depends on."""
    import web_server
    reg = {name: (kind, chain) for name, kind, chain
           in web_server._KNOWN_FLAGS}
    assert reg.get('PROVENANCE_FLOOR_ENABLED') == ('bool', None)
    assert reg.get('FIRST_DIGEST_BROWNOUT_FLOOR_ENABLED') == ('bool', None)
    assert reg.get('AI_REVIEW_ALL_DIGESTS_ENABLED') == (
        'bool', 'FIRST_DIGEST_AI_AUTOFIX_ENABLED')
