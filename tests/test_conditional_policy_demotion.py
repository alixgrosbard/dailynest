"""Conditional POLICY clauses extracted as dated events with invented dates.

Founder catch 2026-08-02. Nine rows visible in customer digests in 45 days, each
a conditional "If X, then do Y" POLICY sentence lifted verbatim out of an email
body and handed a date. The bus-policy row was dated 2027-05-01 — a date that
appears nowhere in its source email; the extractor invented one to fill the
field. September school mail is overwhelmingly this shape (medication
authorization, pickup permission, bus policy, extended-day requirements), so the
class multiplies in the founder's most important month.

The ten real titles are the corpus for this file (REAL_TITLES below). They are
also the evidence for WHY the fix is a generalization rather than a new rule:
the incumbent `is_conditional_fineprint_task` already polices this class, but
through an ad-hoc list of OPENERS, and it catches four of the ten. The six it
misses are missed for no statable reason — "if you need" is on the list, "if you
have" is not; "if enrolling" is on it, "if enrolled" is not. See
`test_incumbent_opener_list_is_the_gap`, which PINS that split so nobody
re-derives it.

THE PASS HIDES NOTHING, and the tests below enforce that as an invariant rather
than as a behavior of one branch. The first cut had a second destination: hide
the conditionals whose apodosis was declarative, on the theory that a
consequence with no instruction is reference material. It was removed for two
reasons, both recorded in `test_hide_branch_stays_dead`:

  1. The founder pulled the bus row's full text out of prod and its apodosis is
     "fill out and submit the Transportation Release Permission Form" — an
     instruction, and a child-safety one. That left the branch with zero real
     specimens out of ten, and an unexercised suppression path going into
     September is how you get a surprise.
  2. Worse, the shapes it WOULD have fired on are ones a parent needs: "If it
     rains, the Field Day rain date is June 12." The grammar signal conflates
     "nothing to DO" with "nothing to KNOW", and this product's job includes the
     second.

We spent the same week fixing an over-suppression incident in the judge. This
must not become its mirror image, so the only thing a row can lose here is a
date the source email does not support.

Flag: CONDITIONAL_POLICY_DEMOTION (default OFF, read at call time).
OFF must be byte-identical.
"""
import os
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from family_filters import (
    apply_conditional_fineprint_guard,
    apply_conditional_policy_demotion,
    conditional_policy_split,
    is_conditional_fineprint_task,
    is_conditional_policy_clause,
)

FLAG = 'CONDITIONAL_POLICY_DEMOTION'

# The founder's rows, verbatim where she quoted them in full and completed from
# the obvious continuation where her console truncated at ~70 chars. The
# truncation point is marked in the comment so a later reader knows which half
# of the sentence is quoted evidence and which is reconstruction.
REAL_TITLES = [
    # The founder pulled this one's FULL text out of prod after the first cut
    # of the fix classified its (unseen) apodosis as declarative. It is not:
    # "fill out and submit the Transportation Release Permission Form". That
    # correction is what removed the hide branch. Verbatim, not reconstructed.
    ('bus', 'If no adult will be meeting the bus in the afternoon and your '
            'child will be received by a doorman, appointed guardian, or '
            'allowed home unsupervised, fill out and submit the '
            'Transportation Release Permission Form at ramaquois.com/parent'),
    # truncated at "...submit a writte|"
    ('medication', 'If your child needs medication administered at school, '
                   'submit a written authorization from the prescribing '
                   'physician'),
    # truncated at "...provi|"
    ('pickup', 'If someone other than a parent/guardian will pick up your '
               'child, provide written notice to the front office'),
    # truncated at "...appointment,|"
    ('dental', "If you need to cancel Levi's or Ari's September 15 dental "
               'appointment, call the office 24 hours ahead'),
    # truncated at "...(avai|"
    ('extended_day', 'If enrolled in Extended Day, bring required nap items: '
                     'cot sheet (available at the office)'),
    # truncated at "...STEM Summer Cam|"
    ('stem', 'If your child is interested in the Unbound Innovations STEM '
             'Summer Camp, register through the district portal'),
    # truncated at "...Innovation Grant, |"
    ('grant', 'If you have a GHS student interested in the Student Innovation '
              'Grant, apply before the fall deadline'),
    # truncated at "...complete the evaluatio|"
    ('evaluation', 'If you want to be evaluated during summer camp, complete '
                   'the evaluation form'),
    # truncated at "...immediately -|"
    ('baggage', 'If address change is needed, reply to Camp Baggage email '
                'immediately'),
    # already hidden in prod; truncated at "...at least|"
    ('cancellation', 'If cancellation is needed, notify US Sports Camps at '
                     'least 30 days prior'),
]

# Genuine dated school events that share vocabulary with the class above. None
# of these may move, in either flag state. This is the half of the test that
# stops the fix becoming an over-correction.
GENUINE_TITLES = [
    'Picture Day is August 15',
    'Back to School Night, September 4',
    'Medication authorization forms due September 8',
    'Extended Day begins September 8',
    'Bus routes posted, check the portal',
    'Kindergarten pickup begins at 2:45',
    "Levi's dental appointment, September 15",
    'Student Innovation Grant applications open',
    'Camp Baggage pickup, June 20',
    'Nap items due for Extended Day',
    'If/Then Math Night',
    'Summer camp evaluation forms are ready',
]


# ---------------------------------------------------------------------------
# Root cause: what the incumbent mechanism does and does not see.
# ---------------------------------------------------------------------------

def test_incumbent_opener_list_is_the_gap():
    """PIN the exact four-of-ten split of the incumbent opener list.

    This is the finding, not a nice-to-have: the guard that is SUPPOSED to own
    this class is a vocabulary list, and its coverage of the real corpus is
    arbitrary. If someone later extends the list instead of the grammar, this
    test tells them how many rows a list buys.
    """
    caught = {name for name, title in REAL_TITLES
              if is_conditional_fineprint_task(title)}
    assert caught == {'medication', 'dental', 'stem', 'evaluation'}
    # ...and the misses are not distinguishable from the hits by anything a
    # person could state. "if you need" is listed, "if you have" is not.
    assert is_conditional_fineprint_task('If you need to cancel X, call us')
    assert not is_conditional_fineprint_task('If you have a student, apply')
    assert is_conditional_fineprint_task('If enrolling in Swim, bring a towel')
    assert not is_conditional_fineprint_task('If enrolled in Swim, bring a towel')


def test_grammar_covers_every_real_title():
    """The protasis test catches all ten, including the six the list missed."""
    for name, title in REAL_TITLES:
        assert is_conditional_policy_clause(title), name


def test_genuine_events_are_never_conditionals():
    for title in GENUINE_TITLES:
        assert not is_conditional_policy_clause(title), title


# ---------------------------------------------------------------------------
# The split itself.
# ---------------------------------------------------------------------------

@pytest.mark.parametrize('title,protasis,apodosis', [
    ('If enrolled in Extended Day, bring required nap items',
     'If enrolled in Extended Day', 'bring required nap items'),
    ('Should you need to cancel, call the office',
     'Should you need to cancel', 'call the office'),
    ('In the event of snow, school closes at noon',
     'In the event of snow', 'school closes at noon'),
])
def test_split_finds_the_comma_boundary(title, protasis, apodosis):
    assert conditional_policy_split(title) == (protasis, apodosis)


def test_no_comma_is_not_a_protasis():
    """The comma is the grammatical marker of the boundary. Without it we
    abstain rather than guess where the condition ends."""
    assert conditional_policy_split('If it rains field day moves inside') \
        == (None, None)
    assert not is_conditional_policy_clause('If it rains field day moves inside')


def test_sentence_ends_before_the_comma():
    """'If' opened a sentence that closed with no comma; a later sentence's
    comma must not be mistaken for the protasis boundary."""
    assert conditional_policy_split(
        'If you can make it. Bring snacks, drinks and a chair') == (None, None)


def test_protasis_length_ceiling():
    long_protasis = 'If ' + ('x' * 200) + ', do the thing'
    assert conditional_policy_split(long_protasis) == (None, None)


# ---------------------------------------------------------------------------
# One destination, and the removed one stays removed.
# ---------------------------------------------------------------------------

# Plausible school mail that the DELETED apodosis-is-declarative hide branch
# would have suppressed. Every one is dated, real, and something a parent wants.
WOULD_HAVE_BEEN_HIDDEN = [
    'If it rains, the Field Day rain date is June 12',
    'If school is closed Monday, the make-up day is January 15',
    'If the bus is delayed more than 20 minutes, the office will call you',
    'If we cancel, your deposit rolls to the spring session',
]


def test_hide_branch_stays_dead():
    """The invariant, not a branch's behavior: this pass NEVER hides.

    The removed branch fired on a declarative apodosis. Two of these four are
    dated schedule information a parent needs, which is why "no instruction" was
    the wrong proxy for "no value". Each still gets its content kept, as a to-do.
    """
    for title in WOULD_HAVE_BEEN_HIDDEN:
        pd = {'events': [{'title': title, 'date': '2026-09-15',
                          'gmail_id': 'g1'}]}
        demoted, stripped = apply_conditional_policy_demotion(pd, [_email()])
        assert demoted == 1, title
        assert not pd.get('_hidden_events'), title
        assert pd['action_items'][0]['task'] == title


def test_no_real_specimen_ever_carries_a_filter_reason():
    """Across all ten prod titles, nothing is marked for hiding anywhere."""
    for name, title in REAL_TITLES:
        pd = {'events': [{'title': title, 'date': '2027-05-01',
                          'gmail_id': 'g1'}]}
        apply_conditional_policy_demotion(pd, [_email()])
        assert not pd.get('_hidden_events'), name
        assert all('_filter_reason' not in a for a in pd['action_items']), name


def test_the_bus_row_apodosis_is_an_instruction():
    """Correction one that killed the hide branch. The founder's prod pull shows
    the real apodosis is 'fill out and submit the Transportation Release
    Permission Form' — a child-safety task, not reference material. The branch
    had assumed it was a declarative consequence."""
    bus = dict(REAL_TITLES)['bus']
    assert 'fill out and submit the Transportation Release Permission Form' in bus


def test_the_split_point_is_not_a_reliable_apodosis_boundary():
    """Correction two, found while writing correction one, and the reason the
    hide branch was unsound even on its own terms.

    The bus row contains a three-item list, so the FIRST comma lands mid-list.
    The removed branch read the head word after that comma to decide declarative
    vs imperative, which on the founder's own anchor row meant classifying the
    word 'appointed' — a fragment of the protasis, not the apodosis at all. It
    happened to land on 'to-do', by luck rather than by working.

    Nothing depends on the boundary now: is_conditional_policy_clause needs only
    the opener and the fact that a comma exists.
    """
    opening, remainder = conditional_policy_split(dict(REAL_TITLES)['bus'])
    assert opening == ('If no adult will be meeting the bus in the afternoon '
                       'and your child will be received by a doorman')
    assert remainder.startswith('appointed guardian')
    assert 'fill out and submit' in remainder
    assert is_conditional_policy_clause(dict(REAL_TITLES)['bus'])


# ---------------------------------------------------------------------------
# The pass, end to end.
# ---------------------------------------------------------------------------

def _email(gid='g1', subject='', body='', date='Mon, 03 Aug 2026 08:00:00 -0400'):
    return {'id': gid, 'subject': subject, 'body': body, 'date': date}


def test_bus_policy_event_loses_its_fabricated_date_and_becomes_a_todo():
    """The anchor. A bus-policy line dated 2027-05-01 off an email that names no
    such date. It stops being an event, keeps every word of a child-safety
    instruction, and drops the invented date."""
    bus = dict(REAL_TITLES)['bus']
    pd = {'events': [{'title': bus, 'date': '2027-05-01', 'gmail_id': 'g1',
                      'child': 'Family'}]}
    emails = [_email(body='Afternoon bus procedures for the coming year.')]
    assert apply_conditional_policy_demotion(pd, emails) == (1, 1)
    assert pd['events'] == []
    assert not pd.get('_hidden_events')
    todo = pd['action_items'][0]
    assert todo['task'] == bus
    assert todo['deadline'] == ''
    assert todo['parent_actionable'] == 1


def test_medication_policy_becomes_an_undated_todo_not_a_dated_event():
    """The founder's stated want: this one is genuinely useful in September and
    must not vanish. It stops being an event, keeps its text, and loses the date
    the source email never contained."""
    med = dict(REAL_TITLES)['medication']
    pd = {'events': [{'title': med, 'date': '2026-08-15', 'gmail_id': 'g1',
                      'child': 'Ari'}]}
    emails = [_email(subject='Health office reminders',
                     body='Medication cannot be given without authorization.')]
    assert apply_conditional_policy_demotion(pd, emails) == (1, 1)
    assert pd['events'] == []
    todo = pd['action_items'][0]
    assert todo['task'] == med
    assert todo['deadline'] == ''
    assert todo['child'] == 'Ari'
    assert todo['parent_actionable'] == 1


def test_a_grounded_date_survives_the_demotion_as_a_deadline():
    """We drop INVENTED dates, not real ones. 'register by October 30' with
    Oct 30 in the body keeps Oct 30 as the to-do's deadline."""
    pd = {'events': [{'title': 'If your child is interested in the STEM Camp, '
                               'register by October 30',
                      'date': '2026-10-30', 'gmail_id': 'g1', 'child': 'Levi'}]}
    emails = [_email(body='Registration closes October 30.')]
    assert apply_conditional_policy_demotion(pd, emails) == (1, 0)
    assert pd['action_items'][0]['deadline'] == '2026-10-30'


def test_an_undated_conditional_event_still_becomes_a_todo():
    """No date to judge means nothing to strip, but it is still not an event."""
    bus = dict(REAL_TITLES)['bus']
    pd = {'events': [{'title': bus, 'date': '', 'gmail_id': 'g1'}]}
    assert apply_conditional_policy_demotion(pd, [_email()]) == (1, 0)
    assert pd['events'] == []
    assert pd['action_items'][0]['deadline'] == ''


def test_ungrounded_todo_deadline_is_stripped_so_promotion_cannot_relaunder_it():
    """The deeper bug in one test. todo_promotion.promote_dated_todos_to_events
    mints an event from any dated to-do, and date_provenance.strip_guessed_dates
    SKIPS `_promoted_from_todo` rows on the assumption that a promoted to-do's
    date came from a real deadline — an assumption nothing validates, because
    strip_guessed_dates only ever walks `events`. A to-do with no deadline is
    never promoted, so stripping the ungrounded deadline closes the loop."""
    from todo_promotion import promote_dated_todos_to_events
    task = dict(REAL_TITLES)['cancellation']
    pd = {'action_items': [{'task': task, 'deadline': '2026-12-06',
                            'gmail_id': 'g1', 'urgency': 'high'}],
          'events': []}
    emails = [_email(body='Cancellations require 30 days notice.')]
    assert apply_conditional_policy_demotion(pd, emails) == (0, 1)
    # Falsy, not a specific falsy value: the strip goes through the shared
    # todo_promotion.strip_action_deadline chokepoint, which nulls. What every
    # downstream consumer tests is truthiness ("(row.get('deadline') or '')").
    assert not pd['action_items'][0]['deadline']
    assert promote_dated_todos_to_events(pd) == 0
    assert pd['events'] == []


def test_stripping_a_deadline_forces_parent_actionable_so_the_row_still_renders():
    """A DATED action renders whatever its parent_actionable value; an UNDATED
    one renders only if todo_promotion.on_your_list_member passes it, which
    requires parent_actionable == '1'. Without this the strip would delete the
    row from the digest outright — suppression through a side door, in a pass
    that promises to suppress nothing.

    The pairing is enforced by routing this strip through the shared chokepoint
    todo_promotion.strip_action_deadline (which nulls rather than blanking —
    both are undated to every consumer). tests/test_deadline_strip_invariant.py
    is what stops a fourth site open-coding it again."""
    from todo_promotion import on_your_list_member
    task = dict(REAL_TITLES)['cancellation']
    pd = {'action_items': [{'task': task, 'deadline': '2026-12-06',
                            'gmail_id': 'g1', 'parent_actionable': 0}]}
    apply_conditional_policy_demotion(pd, [_email(body='30 days notice.')])
    row = pd['action_items'][0]
    assert not row['deadline']
    assert str(row['parent_actionable']) == '1'
    # The assertion that matters: the row is a member of the undated surface,
    # asserted on the row AS THE PASS LEFT IT (no repair in the test).
    assert on_your_list_member(row) is True


def test_grounded_todo_deadline_is_left_alone():
    pd = {'action_items': [{'task': 'If you want to be evaluated during summer '
                                    'camp, complete the form by June 1',
                            'deadline': '2026-06-01', 'gmail_id': 'g1'}]}
    emails = [_email(body='Forms are due June 1.')]
    assert apply_conditional_policy_demotion(pd, emails) == (0, 0)
    assert pd['action_items'][0]['deadline'] == '2026-06-01'


def test_genuine_events_are_untouched_by_the_pass():
    pd = {'events': [{'title': t, 'date': '2026-09-04', 'gmail_id': 'g1'}
                     for t in GENUINE_TITLES]}
    before = [dict(e) for e in pd['events']]
    assert apply_conditional_policy_demotion(pd, [_email()]) == (0, 0)
    assert pd['events'] == before
    assert not pd.get('_hidden_events')
    assert not pd.get('action_items')


def test_pass_never_raises_on_garbage():
    for bad in (None, [], {'events': 'nope'}, {'events': [None, 3, 'x']},
                {'action_items': [{'task': None}]}):
        assert apply_conditional_policy_demotion(bad, None) == (0, 0)


def test_already_hidden_and_user_recovered_rows_are_left_alone():
    bus = dict(REAL_TITLES)['bus']
    for key in ('hidden_at', 'user_unhidden_at'):
        pd = {'events': [{'title': bus, 'date': '2027-05-01', key: 'x'}]}
        assert apply_conditional_policy_demotion(pd, [_email()]) == (0, 0)
        assert len(pd['events']) == 1


# ---------------------------------------------------------------------------
# Interaction with the mechanism this generalizes.
# ---------------------------------------------------------------------------

def test_fineprint_guard_does_not_re_judge_a_routed_row():
    """The demoted to-do must not then be hidden by 6b.3's opener list — that
    would put us back where we started for the four titles the list covers."""
    med = dict(REAL_TITLES)['medication']
    routed = {'task': med, '_conditional_policy_handled': True}
    kept, filtered = apply_conditional_fineprint_guard([routed], item_kind='action')
    assert kept == [routed]
    assert filtered == []


def test_fineprint_guard_is_byte_identical_without_the_breadcrumb():
    """Flag OFF, nothing sets `_conditional_policy_handled`, so 6b.3 behaves
    exactly as it did before this change."""
    med = dict(REAL_TITLES)['medication']
    kept, filtered = apply_conditional_fineprint_guard(
        [{'task': med}], item_kind='action')
    assert kept == []
    assert len(filtered) == 1
    assert filtered[0]['_filter_reason'] == 'boilerplate_fineprint'


# ---------------------------------------------------------------------------
# The flag.
# ---------------------------------------------------------------------------

def test_flag_defaults_off_and_reads_at_call_time(monkeypatch):
    from claude_parser import _conditional_policy_demotion_enabled as gate
    monkeypatch.delenv(FLAG, raising=False)
    assert gate() is False
    for on in ('1', 'true', 'yes', 'on', 'TRUE'):
        monkeypatch.setenv(FLAG, on)
        assert gate() is True, on
    for off in ('0', 'false', 'no', 'off', ''):
        monkeypatch.setenv(FLAG, off)
        assert gate() is False, off


def test_flag_is_registered_on_admin_flags():
    """A flag /admin/flags cannot see is a flag whose prod state gets guessed."""
    import re as _re
    src = open(os.path.join(os.path.dirname(__file__), '..',
                            'web_server.py')).read()
    assert _re.search(r"\('CONDITIONAL_POLICY_DEMOTION',\s*'bool'", src)


# ---------------------------------------------------------------------------
# Wiring: the pass runs inside the real post-extraction pipeline, and OFF is
# byte-identical there.
# ---------------------------------------------------------------------------

def _pipeline_results(title, date='2026-09-15'):
    return {'events': [{'title': title, 'date': date, 'gmail_id': 'g1',
                        'source_email_id': 'g1', 'child': 'Family',
                        'source_email_num': 1}],
            'action_items': [], 'schedule_changes': [], 'items_to_bring': []}


def _pipeline_parser():
    from claude_parser import ClaudeParser
    p = ClaudeParser(model='test-model')
    p.as_of_date = '2026-08-03'
    return p


def test_pipeline_leaves_the_row_as_a_dated_event_when_the_flag_is_off(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)
    med = dict(REAL_TITLES)['medication']
    out = _pipeline_parser().run_post_extraction_pipeline(
        _pipeline_results(med), [_email(subject='Health office')])
    assert [e['title'] for e in out['events']] == [med]
    assert not out.get('action_items')


def test_pipeline_demotes_the_row_when_the_flag_is_on(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    med = dict(REAL_TITLES)['medication']
    out = _pipeline_parser().run_post_extraction_pipeline(
        _pipeline_results(med), [_email(subject='Health office')])
    assert out['events'] == []
    assert [a['task'] for a in out['action_items']] == [med]
    assert out['action_items'][0]['deadline'] == ''


def test_pipeline_keeps_a_genuine_event_in_both_flag_states(monkeypatch):
    for state in (None, '1'):
        if state is None:
            monkeypatch.delenv(FLAG, raising=False)
        else:
            monkeypatch.setenv(FLAG, state)
        out = _pipeline_parser().run_post_extraction_pipeline(
            _pipeline_results('Back to School Night'),
            [_email(subject='Back to School Night')])
        assert [e['title'] for e in out['events']] == ['Back to School Night'], state
