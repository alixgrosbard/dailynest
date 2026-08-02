"""Participant floor — the parent-addressed / child-is-the-subject class.

LIVE REGRESSION, 2026-08-02: 1,740 rows hidden with hidden_reason
'judge_relevance' across 49 users. A judge dry-run over two marker accounts
returned 57 relevance='drop' verdicts, 100% flagged maybe_real_dropped.

The titles below are REAL rows that were hidden in production (Laura's and
Meg's households), and the three at the bottom are REAL rows that were
correctly hidden. Both directions are pinned: the real kid content must
survive the floor, the adult/news content must still drop.

The floor is keep-only and gated by default-OFF JUDGE_PARTICIPANT_FLOOR. With
the flag off, apply_judge must be byte-identical to today (the drop still
hides).
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import pytest

import judge_consumer as jc
import judge_sweep as js


# ---------------------------------------------------------------------------
# The flag — default OFF, read at call time, fail-open
# ---------------------------------------------------------------------------

def test_flag_default_off(monkeypatch):
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    assert jc._judge_participant_floor_enabled() is False


@pytest.mark.parametrize('val', ['1', 'true', 'yes', 'on', 'TRUE', 'On'])
def test_flag_on_values(monkeypatch, val):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', val)
    assert jc._judge_participant_floor_enabled() is True


@pytest.mark.parametrize('val', ['0', 'false', 'no', 'off', ''])
def test_flag_off_values(monkeypatch, val):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', val)
    assert jc._judge_participant_floor_enabled() is False


# ---------------------------------------------------------------------------
# Real production rows — Laura's household (kids Eleanor, Sawyer, Nora)
# ---------------------------------------------------------------------------

LAURA_KIDS = ['Eleanor', 'Sawyer', 'Nora']
LAURA_ORGS = ['Precision Gymnastics', 'The Little Gym of Spring House']

# (title, child_name, description, sender) — every one of these was HIDDEN in
# prod with reason judge_relevance.
LAURA_REAL = [
    ('4-5YO PreSchool (Co-ed) Gymnastics Class at Precision Gymnastics',
     'Eleanor',
     'Your class schedule for the session. Registration questions? Reply here.',
     'info@precisiongymnastics.com'),
    ('Red/White Olympic Finale & Song Fest! (Week 8)', 'Sawyer',
     'Join us for the finale on Friday afternoon.', 'news@daycamp.org'),
    ('Junior Camper Cookout #2', 'Sawyer',
     'Junior campers cookout at the pavilion.', 'news@daycamp.org'),
    ('Cheers and Tears - Last Day of Camp (Week 8 End)', 'Sawyer',
     'Our last day together. Pickup at noon.', 'news@daycamp.org'),
    ('Under the Sea Camp / Crazy Carnival Camp / Maui\'s Mystical Camp / '
     'Mermaid & Pirate Camp - The Little Gym of Spring House',
     'Eleanor,Sawyer,Nora',
     'Camp themes by week at The Little Gym of Spring House.',
     'springhouse@thelittlegym.com'),
]

# Meg's household (kid Eddie). Two of these carry NO kid attribution, which is
# the case the sweep's registered-kid rail alone cannot save.
MEG_KIDS = ['Eddie']
MEG_ORGS = ['Ethical Culture Fieldston School', 'NORY']

MEG_REAL = [
    ('Flag Football League Season Start', '',
     'First games kick off this weekend at the field.',
     'commissioner@youthflagfootball.org'),
    ('Fall After School Classes Begin at ECFS, Fieldston Lower', 'Eddie',
     'After school classes begin the week of September 8.',
     'afterschool@ecfs.org'),
    ('2026 Fall Sunday Club League - Single-A Majors (Ages 6-8)', '',
     'Sunday club league games begin in the fall.',
     'league@sundayclub.org'),
    ('Week Start - Explorers: Woodworking NORY-lympics', '',
     'This week the Explorers group does woodworking.', 'hello@nory.co'),
    ('Masters Week End: Digital Media Innovation', '',
     'Masters group wraps up digital media this week.', 'hello@nory.co'),
]


@pytest.mark.parametrize('title,child,desc,sender', LAURA_REAL)
def test_laura_real_content_survives(title, child, desc, sender):
    r = jc.participation_reason(title, description=desc, sender=sender,
                                kid_names=LAURA_KIDS, child_name=child,
                                org_names=LAURA_ORGS)
    assert r, f"participation signal missing for {title!r}"


@pytest.mark.parametrize('title,child,desc,sender', MEG_REAL)
def test_meg_real_content_survives(title, child, desc, sender):
    r = jc.participation_reason(title, description=desc, sender=sender,
                                kid_names=MEG_KIDS, child_name=child,
                                org_names=MEG_ORGS)
    assert r, f"participation signal missing for {title!r}"


def test_unattributed_camp_rows_survive_without_a_kid_pill():
    """The rows with NO kid attribution are the ones the sweep's existing
    registered-kid rail cannot protect. They must still survive."""
    for title, child, desc, sender in MEG_REAL:
        if child:
            continue
        r = jc.participation_reason(title, description=desc, sender=sender,
                                    kid_names=MEG_KIDS, child_name='Family',
                                    org_names=MEG_ORGS)
        assert r and r != 'attributed_kid', \
            f"{title!r} relied on an attribution it does not have ({r})"


def test_worst_case_coverage_without_attribution_or_known_orgs():
    """Depth-of-defence pin. Strip BOTH strong signals a household may not have
    (no kid attribution, no roster/detected org) and 9 of the 10 real hidden
    rows still survive on the weak signals alone.

    The one that does not is documented, not accidental: the gymnastics class
    body says 'Registration questions? Reply here', which trips the weak-tier
    cold-join veto. With no attributed child and no evidence the family is
    enrolled at that studio, a 'Class' title over a 'Registration' body is
    genuinely indistinguishable from an ad. In production that row IS
    attributed to Eleanor, so it is protected by attributed_kid. If this count
    ever drops below 9, the weak signals have eroded."""
    survived = []
    for title, _child, desc, sender in LAURA_REAL:
        if jc.participation_reason(title, desc, sender, LAURA_KIDS,
                                   'Family', []):
            survived.append(title)
    for title, _child, desc, sender in MEG_REAL:
        if jc.participation_reason(title, desc, sender, MEG_KIDS,
                                   'Family', []):
            survived.append(title)
    assert len(survived) >= 9, \
        f"only {len(survived)}/10 survived on weak signals: {survived}"


# ---------------------------------------------------------------------------
# Real production rows that were CORRECTLY hidden — must still drop
# ---------------------------------------------------------------------------

CORRECT_DROPS = [
    ('Meet Susan Skerritt Mayoral Candidate', 'Family',
     'Meet the candidate for mayor at a neighborhood reception.',
     'campaign@skerrittformayor.com'),
    ("Raebo's Rooftop Bar & Grille Summerfest 2.0", 'Family',
     'Live music, drinks and food on the rooftop all evening.',
     'events@raebos.com'),
    ('AM: Budget vote, Hegseth showdown and a crypto breakthrough', 'Family',
     'Your morning briefing: the budget vote, a school funding fight, '
     'and markets.', 'newsletter@newsdigest.com'),
]


@pytest.mark.parametrize('title,child,desc,sender', CORRECT_DROPS)
def test_adult_and_news_still_drop_for_laura(title, child, desc, sender):
    assert jc.participation_reason(title, description=desc, sender=sender,
                                   kid_names=LAURA_KIDS, child_name=child,
                                   org_names=LAURA_ORGS) == ''


@pytest.mark.parametrize('title,child,desc,sender', CORRECT_DROPS)
def test_adult_and_news_still_drop_for_meg(title, child, desc, sender):
    assert jc.participation_reason(title, description=desc, sender=sender,
                                   kid_names=MEG_KIDS, child_name=child,
                                   org_names=MEG_ORGS) == ''


def test_news_body_mentioning_school_does_not_trip_the_context_word():
    """The context word is read off the TITLE only. A news digest body says
    'school' constantly; that must not become a participation signal."""
    assert jc.participation_reason(
        'AM: Budget vote, Hegseth showdown and a crypto breakthrough',
        description='The school funding bill, the class-action ruling, and '
                    'a camp for displaced families.',
        sender='newsletter@newsdigest.com', kid_names=MEG_KIDS,
        child_name='Family', org_names=MEG_ORGS) == ''


# ---------------------------------------------------------------------------
# The founder's week-counter-is-noise ruling stands
# ---------------------------------------------------------------------------

BARE_MARKERS = ['Week 5 ends', 'Week 3 begins', 'Session 2 starts',
                'Week 8 ends Friday', 'Week 3 wraps up Friday',
                'Week 1 Start', 'Session 4 End']


@pytest.mark.parametrize('title', BARE_MARKERS)
def test_bare_week_marker_is_not_a_participation_signal(title):
    assert jc._marker_with_named_activity(title) is False


NAMED_MARKERS = ['Red/White Olympic Finale & Song Fest! (Week 8)',
                 'Week Start - Explorers: Woodworking NORY-lympics',
                 'Masters Week End: Digital Media Innovation',
                 'Flag Football League Season Start',
                 'Week 3: Wacky Day', 'Magic Show (Week 5)']


@pytest.mark.parametrize('title', NAMED_MARKERS)
def test_marker_plus_named_activity_is_a_participation_signal(title):
    assert jc._marker_with_named_activity(title) is True


def test_bare_marker_still_drops_end_to_end():
    assert jc.participation_reason(
        'Week 5 ends', description='Week 5 ends Friday.',
        sender='news@somecamp.org', kid_names=MEG_KIDS, child_name='Family',
        org_names=[]) == ''


# ---------------------------------------------------------------------------
# Vetoes — the floor must not resurrect marketing / retail / adult items
# ---------------------------------------------------------------------------

def test_retail_veto_beats_a_registered_kid():
    assert jc.participation_reason(
        'Your CVS order for Sawyer is ready for curbside pickup',
        description='Prescription pickup at the pharmacy.',
        sender='noreply@cvs.com', kid_names=LAURA_KIDS, child_name='Sawyer',
        org_names=LAURA_ORGS) == ''


def test_catalog_price_veto_beats_a_registered_kid():
    assert jc.participation_reason(
        'Summer Camp openings for Sawyer', description='$550/week, all ages.',
        sender='info@somecamp.com', kid_names=LAURA_KIDS, child_name='Sawyer',
        org_names=LAURA_ORGS) == ''


def test_adult_birthday_rsvp_still_drops():
    assert jc.participation_reason(
        "RSVP for Dan's 40th birthday", description='Adults only, 8pm.',
        sender='dan@example.com', kid_names=LAURA_KIDS, child_name='Family',
        org_names=[]) == ''


def test_cold_join_veto_applies_to_a_weak_signal_only():
    """A cold-join ad with only a program CONTEXT word drops; the same word on
    a row attributed to a registered kid is protected, because the body of a
    confirmation for an enrolled class routinely says 'registration'."""
    ad = ('Register now for our new gymnastics class',
          'Registration is open for the fall class. Reserve your spot.')
    assert jc.participation_reason(ad[0], description=ad[1],
                                   sender='info@newgym.com',
                                   kid_names=LAURA_KIDS, child_name='Family',
                                   org_names=[]) == ''
    assert jc.participation_reason(
        '4-5YO PreSchool (Co-ed) Gymnastics Class at Precision Gymnastics',
        description='Registration questions? Reply here.',
        sender='info@precisiongymnastics.com', kid_names=LAURA_KIDS,
        child_name='Eleanor', org_names=LAURA_ORGS) == 'attributed_kid'


def test_camp_recap_newsletter_still_drops():
    assert jc.participation_reason(
        'Week 4 Camp Recap', description='Photos and highlights from week 4.',
        sender='news@daycamp.org', kid_names=LAURA_KIDS, child_name='Family',
        org_names=LAURA_ORGS) == ''


def test_generic_org_token_is_not_enrollment_evidence():
    """'Camp'/'School'/'Academy' alone must not match a family org — otherwise
    every camp-shaped ad in the world looks like the family's own camp."""
    assert jc._org_match('Summer Camp Open Day', 'info@unrelated.com',
                         ['Camp', 'The School']) is False
    assert jc._org_match('Fall After School Classes Begin at ECFS, '
                         'Fieldston Lower', 'afterschool@ecfs.org',
                         ['Ethical Culture Fieldston School']) is True


def test_participation_reason_is_fail_open_on_bad_input():
    assert jc.participation_reason(None) == ''
    assert jc.participation_reason('') == ''
    assert jc.participation_reason('Camp day', kid_names=None,
                                   org_names=None) == 'program_context'


def test_family_org_names_reads_roster_and_detected_camps():
    kids = [{'name': 'Eddie', 'school': 'Ethical Culture Fieldston School',
             'camp': 'NORY; Camp Ramapo'}]
    orgs = jc.family_org_names(kids)
    assert 'NORY' in orgs and 'Camp Ramapo' in orgs
    assert 'Ethical Culture Fieldston School' in orgs


# ---------------------------------------------------------------------------
# End-to-end through apply_judge — OFF is byte-identical, ON keeps
# ---------------------------------------------------------------------------

class _FakeResp:
    def __init__(self, text):
        self.content = [type('B', (), {'text': text})()]


class _DropClient:
    """Every call returns relevance='drop' — the incident's verdict."""
    class _M:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            return _FakeResp(json.dumps({
                'relevance': 'drop', 'relevance_confidence': 0.9,
                'audience': 'parent', 'kids': [], 'privacy_sensitive': False,
                'self_sufficient': True, 'reasoning': 'parent-addressed'}))

    def __init__(self):
        self.calls = []

    @property
    def messages(self):
        return _DropClient._M(self)


class _FakeDB:
    def __init__(self):
        self.hidden = []

    def mark_event_hidden(self, user_id, eid, reason):
        self.hidden.append(('event', eid, reason))
        return True

    def mark_action_hidden(self, user_id, iid, reason):
        self.hidden.append(('action', iid, reason))
        return True

    def mark_event_judge_reviewed(self, user_id, eid):
        return True

    def mark_action_judge_reviewed(self, user_id, iid):
        return True


SAWYER_KIDS_CTX = [{'name': 'Sawyer', 'grade': '2', 'school': '',
                    'camp': 'Riverside Day Camp'}]


def _incident_row():
    return {'event_id': 'e-cheers',
            'title': 'Cheers and Tears - Last Day of Camp (Week 8 End)',
            'child_name': 'Sawyer',
            'description': 'Our last day together. Pickup at noon.',
            'source_sender': 'news@daycamp.org'}


def test_apply_judge_flag_off_still_hides(monkeypatch):
    """OFF = byte-identical to today: the live regression reproduces."""
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    db = _FakeDB()
    pd = {'events': [_incident_row()]}
    s = jc.apply_judge(db, 'u1', pd, SAWYER_KIDS_CTX, _DropClient(), 'm',
                       shadow=False)
    assert s['hidden'] == 1
    assert db.hidden == [('event', 'e-cheers', 'judge_relevance')]
    assert pd['events'] == []
    assert s['participant_floor_kept'] == 0


def test_apply_judge_flag_on_keeps_the_incident_row(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    db = _FakeDB()
    pd = {'events': [_incident_row()]}
    s = jc.apply_judge(db, 'u1', pd, SAWYER_KIDS_CTX, _DropClient(), 'm',
                       shadow=False)
    assert s['hidden'] == 0
    assert db.hidden == []
    assert s['participant_floor_kept'] == 1
    assert len(pd['events']) == 1
    assert s['items'][0]['action'] == 'participant_floor_kept'


def test_apply_judge_flag_on_still_hides_the_adult_event(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    monkeypatch.delenv('JUDGE_FULFILL_FLOOR', raising=False)
    db = _FakeDB()
    pd = {'events': [{'event_id': 'e-bar',
                      'title': "Raebo's Rooftop Bar & Grille Summerfest 2.0",
                      'child_name': 'Family',
                      'description': 'Live music and drinks on the rooftop.',
                      'source_sender': 'events@raebos.com'}]}
    s = jc.apply_judge(db, 'u1', pd, SAWYER_KIDS_CTX, _DropClient(), 'm',
                       shadow=False)
    assert s['hidden'] == 1
    assert s['participant_floor_kept'] == 0
    assert db.hidden == [('event', 'e-bar', 'judge_relevance')]


def test_apply_judge_participant_floor_never_creates_a_drop(monkeypatch):
    """Keep-only: a 'show' verdict is untouched whether the flag is on or off."""
    class _ShowClient(_DropClient):
        class _M:
            def __init__(self, outer):
                self.o = outer

            def create(self, **kw):
                self.o.calls.append(kw)
                return _FakeResp(json.dumps({
                    'relevance': 'show', 'audience': 'kid', 'kids': [],
                    'privacy_sensitive': False, 'self_sufficient': True}))

        @property
        def messages(self):
            return _ShowClient._M(self)

    for val in ('1', '0'):
        monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', val)
        db = _FakeDB()
        pd = {'events': [_incident_row()]}
        s = jc.apply_judge(db, 'u1', pd, SAWYER_KIDS_CTX, _ShowClient(), 'm',
                           shadow=False)
        assert s['hidden'] == 0 and db.hidden == []
        assert len(pd['events']) == 1


def test_apply_judge_floor_is_fail_open(monkeypatch):
    """A detector that raises must not block the send and must not floor."""
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')

    def _boom(*a, **kw):
        raise RuntimeError('detector exploded')

    monkeypatch.setattr(jc, 'participation_reason', _boom)
    db = _FakeDB()
    pd = {'events': [_incident_row()]}
    s = jc.apply_judge(db, 'u1', pd, SAWYER_KIDS_CTX, _DropClient(), 'm',
                       shadow=False)
    assert s['hidden'] == 1          # normal judge behavior, no crash
    assert s['participant_floor_kept'] == 0


# ---------------------------------------------------------------------------
# The after-send sweep honors the same floor (otherwise the fix leaks)
# ---------------------------------------------------------------------------

class _SweepDB:
    def __init__(self, events):
        self._events = events
        self.hidden = []
        self.reviewed = []

    def get_user_children(self, user_id):
        return [{'name': 'Sawyer'}]

    def get_renderable_items_for_critic_sweep(self, user_id, limit=40,
                                              marker_col=None):
        return {'events': self._events, 'actions': []}

    def mark_event_hidden(self, user_id, eid, reason):
        self.hidden.append(('event', eid, reason))
        return True

    def mark_action_hidden(self, user_id, iid, reason):
        self.hidden.append(('action', iid, reason))
        return True

    def mark_event_judge_reviewed(self, user_id, eid):
        self.reviewed.append(('event', eid))

    def mark_action_judge_reviewed(self, user_id, iid):
        self.reviewed.append(('action', iid))


def _drop_judge(ent, kids, source_fetcher):
    return {'relevance': 'drop', 'audience': 'parent', 'attribution_kids': [],
            'attribution_blank': True, 'privacy_sensitive': False,
            'self_sufficient': True}


UNATTRIBUTED_SWEEP_ROW = [{
    'event_id': 'e-nory',
    'title': 'Week Start - Explorers: Woodworking NORY-lympics',
    'child_name': 'Family',
    'description': 'This week the Explorers group does woodworking.',
    'source_sender': 'hello@nory.co', 'source_email_id': 'g1'}]


def test_sweep_flag_off_hides_the_unattributed_row(monkeypatch):
    monkeypatch.delenv('JUDGE_PARTICIPANT_FLOOR', raising=False)
    db = _SweepDB([dict(r) for r in UNATTRIBUTED_SWEEP_ROW])
    s = js.sweep_user(db, 'u1', 'meg@example.com', judge_fn=_drop_judge)
    assert s['hidden'] == 1
    assert db.hidden == [('event', 'e-nory', 'judge_relevance')]


def test_sweep_flag_on_keeps_the_unattributed_row(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    db = _SweepDB([dict(r) for r in UNATTRIBUTED_SWEEP_ROW])
    s = js.sweep_user(db, 'u1', 'meg@example.com', judge_fn=_drop_judge)
    assert s['hidden'] == 0
    assert db.hidden == []
    assert s['participant_floor_kept'] == 1
    assert ('event', 'e-nory') in db.reviewed


def test_sweep_flag_on_still_hides_the_political_fundraiser(monkeypatch):
    monkeypatch.setenv('JUDGE_PARTICIPANT_FLOOR', '1')
    db = _SweepDB([{
        'event_id': 'e-mayor',
        'title': 'Meet Susan Skerritt Mayoral Candidate',
        'child_name': 'Family',
        'description': 'Meet the candidate at a neighborhood reception.',
        'source_sender': 'campaign@skerrittformayor.com',
        'source_email_id': 'g2'}])
    s = js.sweep_user(db, 'u1', 'meg@example.com', judge_fn=_drop_judge)
    assert s['hidden'] == 1
    assert s['participant_floor_kept'] == 0
