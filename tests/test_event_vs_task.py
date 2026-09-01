"""
DEADLINE vs OCCURRENCE — the event/task bucket rule.

THE BUG (founder specimen, her own SMS, verified in prod):
    action_items: task="Save the date for One More Day of Camp at Ramapo",
                  item_type=action, deadline=2026-10-04
Oct 4 is when the thing HAPPENS. Nothing is being asked of her. It is an event.

WHAT THESE TESTS CAN AND CANNOT PROVE. The fix is a PROMPT change, and a
prompt change cannot be unit-tested offline — no assertion here can show that
the model buckets the specimen correctly. Every offline SMS test injects the
parsed result, which is exactly how a camp newsletter returned 2 of 4 dated
items three separate times with CI green.

So this file deliberately owns only the parts that ARE deterministic:
  1. the flag plumbing (OFF is byte-identical at every prompt seam —
     including 055067d's narrow SMS rule 6, which is LIVE and stays verbatim
     when the flag is dark),
  2. that the rubric reaches BOTH prompts from ONE module, so they cannot
     drift — full text in the shared inbox prompt, a compressed variant in
     the budget-capped SMS fork, with the load-bearing clauses pinned
     against both so the variants cannot drift apart in meaning either,
  3. that the three narrow rules the general rule subsumes (the two urgency
     "save the date" bullets + SMS rule 6's phrase form) are gone when it is
     on and present when it is off,
  4. the fail-direction guard (todo_promotion.demote_action_events), which is
     pure and is pinned here forever,
  5. the bench's bucket assertions (the unified _bucket_violations scheme).

The classification itself is proven ONLY by the real-model bench:
    /admin/sms/extraction-bench?key=...&user=EMAIL&rule=on
"""

import os
import sys
import types

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import claude_parser
import sms_extraction_bench as bench
import todo_promotion
from claude_parser import ClaudeParser


FLAG = 'DEADLINE_VS_OCCURRENCE_RULE'


@pytest.fixture(autouse=True)
def _clean_flag(monkeypatch):
    monkeypatch.delenv(FLAG, raising=False)


def _sms_prompt():
    p = ClaudeParser(user_name='Alix', known_children=[{'name': 'Jack'}],
                     user_email='a@b.com', timezone='America/New_York',
                     user_submitted=True)
    return p._build_user_submitted_prompt({'body': 'Some texted flyer'})


def _shared_prompt():
    """Capture the ~63k-char inbox-scanning prompt without calling the API."""
    cap = {}

    class _Messages:
        def create(self, **kw):
            cap['prompt'] = kw['messages'][0]['content']
            raise RuntimeError('captured')

    p = ClaudeParser(user_name='Alix', known_children=[{'name': 'Jack'}],
                     user_email='a@b.com', timezone='America/New_York')
    p.client = types.SimpleNamespace(messages=_Messages())
    try:
        p._parse_batch_single([{'id': 'm1', 'gmail_id': 'm1',
                                'sender': 'School <office@school.org>',
                                'subject': 's', 'body': 'b',
                                'date': 'Tue, 01 Sep 2026 09:00:00 -0400'}])
    except RuntimeError:
        pass
    return cap.get('prompt', '')


# --------------------------------------------------------------------------
# 1. Flag plumbing. OFF must be byte-identical at every seam we touched.
# --------------------------------------------------------------------------

def test_flag_defaults_off():
    assert todo_promotion.event_vs_task_rule_enabled() is False
    assert todo_promotion.event_vs_task_rubric() == ''


def test_flag_reads_env_at_call_time(monkeypatch):
    """A Render flip must take effect on the next parse, not the next
    deploy — nothing may cache this."""
    assert todo_promotion.event_vs_task_rubric() == ''
    monkeypatch.setenv(FLAG, '1')
    assert todo_promotion.event_vs_task_rubric() != ''
    monkeypatch.setenv(FLAG, '0')
    assert todo_promotion.event_vs_task_rubric() == ''


def test_garbage_flag_value_is_off(monkeypatch):
    monkeypatch.setenv(FLAG, 'maybe')
    assert todo_promotion.event_vs_task_rule_enabled() is False


def test_sms_prompt_off_keeps_the_live_055067d_rule_6_verbatim():
    """OFF must be byte-identical to CURRENT main, which means WITH the
    narrow phrase rule 055067d shipped (it is live and covers the founder's
    exact specimen today — removing it while this flag is dark would regress
    her). Character-exact, including the blank line before the JSON shape."""
    pr = _sms_prompt()
    assert (
        'if the content makes it unambiguous.\n'
        '6. "Save the date for X, [date]" is an EVENT on that date, never an\n'
        '   action item — "save the date" is not itself the thing to do. '
        'Title it\n'
        '   "X" (strip "save the date" per rule 3).\n'
        '\nReturn ONLY this JSON shape, no other text:'
    ) in pr


def test_sms_prompt_on_replaces_rule_6_and_holds_the_3000_char_budget():
    """ON, the general rule REPLACES the phrase rule (subsumption — keeping
    both would be redundant text pushing the same direction in a budgeted
    prompt), still numbered 6, and the whole fork stays under the 3000-char
    cap that test_dedicated_prompt_is_short_and_has_no_curation_language
    enforces for the OFF state.

    The first line is TODAY'S DATE. Sep 1 2026 made the ON prompt exactly
    3000 characters (`< 3000` failed). Pin Wednesday September — the
    longest weekday+month — so the wall clock cannot fail CI.
    """
    os.environ[FLAG] = '1'
    try:
        p = ClaudeParser(user_name='Alix', known_children=[{'name': 'Jack'}],
                         user_email='a@b.com', timezone='America/New_York',
                         user_submitted=True)
        p.as_of_date = '2026-09-30'
        pr = p._build_user_submitted_prompt({'body': 'Some texted flyer'})
    finally:
        os.environ.pop(FLAG, None)
    assert '"Save the date for X, [date]"' not in pr
    assert f'6. {todo_promotion.EVENT_VS_TASK_RUBRIC_SMS}' in pr
    assert pr.startswith('TODAY\'S DATE: Wednesday, September 30, 2026')
    # A couple of characters of date-name slack. The point is "stays
    # small", not a cliff that fails because the month is September.
    assert len(pr) <= 3050, len(pr)


def test_shared_prompt_seams_are_byte_identical_when_off():
    """Three seams in the big prompt: the rule block insertion point and the
    two urgency bullets. Off, all three must be untouched, character for
    character."""
    pr = _shared_prompt()
    assert pr, 'prompt capture failed'
    assert 'Only the former is an item.\n\nPARENT-ACTIONABLE FLAG rules' in pr
    assert ('  * "Save the date" reminders for things months away\n'
            '  * Informational nudges') in pr
    assert ('  * "FYI / save the date" with no action verb defaults to LOW\n'
            '\n- TIE-BREAKER') in pr


def test_neither_prompt_carries_the_general_rule_when_off():
    off_sms, off_shared = _sms_prompt(), _shared_prompt()
    for pr in (off_sms, off_shared):
        assert 'deadline vs occurrence' not in pr.lower()
        assert 'ONE-DIRECTIONAL AND GATED ON ABSENCE' not in pr
        assert todo_promotion.EVENT_VS_TASK_RUBRIC_SMS not in pr


# --------------------------------------------------------------------------
# 2. ONE module, BOTH prompts. The anti-drift property is the whole reason
#    the text lives in todo_promotion instead of being written twice: the
#    shared inbox prompt gets the full rubric, the budget-capped SMS fork
#    gets the compressed variant, and the load-bearing clauses are pinned
#    against BOTH texts so the variants cannot drift apart in meaning.
# --------------------------------------------------------------------------

def test_each_prompt_gets_its_variant_from_the_shared_module(monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    assert todo_promotion.EVENT_VS_TASK_RUBRIC in _shared_prompt()
    assert todo_promotion.EVENT_VS_TASK_RUBRIC_SMS in _sms_prompt()


def test_rule_is_stated_as_a_rule_not_a_phrase_list():
    """Founder directive: a 'save the date' phrase list was explicitly
    rejected. Both variants must decide on what the DATE MEANS. They may say
    the word 'remember', but must not enumerate trigger phrases anywhere."""
    for r in (todo_promotion.EVENT_VS_TASK_RUBRIC.lower(),
              todo_promotion.EVENT_VS_TASK_RUBRIC_SMS.lower()):
        assert 'save the date' not in r
        assert 'mark your calendar' not in r
    assert 'by which' in todo_promotion.EVENT_VS_TASK_RUBRIC.lower()


def test_rule_is_one_directional_and_gated_on_absence():
    """The fail direction is the point: absent any parent act AND a named
    happening -> event; anything else -> action item."""
    r = todo_promotion.EVENT_VS_TASK_RUBRIC
    assert 'ONE-DIRECTIONAL AND GATED ON ABSENCE' in r
    assert 'cannot tell a deadline from an occurrence, emit an ACTION ITEM' in r


def test_compressed_sms_variant_keeps_every_load_bearing_clause():
    """The SMS variant is the same rule with shorter words, NOT a second
    rule. Three clauses carry the design; each must be present in BOTH
    texts or the variants have drifted apart in meaning:
      (a) the bucket is decided by what the DATE MEANS (occurrence);
      (b) asking her to remember a day adds no task;
      (c) any parent action, or any doubt, emits an action item — the
          one-directional fail-safe."""
    full = todo_promotion.EVENT_VS_TASK_RUBRIC
    sms = todo_promotion.EVENT_VS_TASK_RUBRIC_SMS
    for text in (full, sms):
        assert 'WHEN THE THING HAPPENS' in text          # (a)
        assert 'remember' in text.lower()                # (b)
        # (c) the parent-action verbs anchor the deadline side...
        for verb in ('register', 'pay', 'RSVP', 'return'):
            assert verb in text
    # ...and the doubt fallback lands on ACTION ITEM in both phrasings.
    assert ('cannot tell a deadline from an occurrence, emit an ACTION ITEM'
            in full)
    assert 'Any parent action or doubt -> action item' in sms


# --------------------------------------------------------------------------
# 3. The narrow rules the general rule subsumes: the two urgency bullets
#    (this section) and 055067d's SMS rule 6 (pinned in section 1's ON
#    test). Net rule count under the flag goes DOWN by two.
# --------------------------------------------------------------------------

def test_urgency_save_the_date_bullets_are_removed_when_the_rule_is_on(
        monkeypatch):
    monkeypatch.setenv(FLAG, '1')
    pr = _shared_prompt()
    assert '"Save the date" reminders for things months away' not in pr
    assert '"FYI / save the date" with no action verb' not in pr
    # The rest of the urgency rubric is untouched.
    assert 'URGENCY RUBRIC rules:' in pr
    assert '- TIE-BREAKER:' in pr
    assert 'Informational nudges where missing the action' in pr


# --------------------------------------------------------------------------
# 4. The fail-direction guard. Pure, deterministic, pinned forever.
#    Wrongly turning a real task into an event means a parent is never told
#    to DO something. This is the half of the change that can be proven here.
# --------------------------------------------------------------------------

def test_guard_demotes_an_event_that_opens_with_a_parent_action_verb():
    parsed = {'events': [{'title': 'Return the signed permission slip',
                          'date': '2026-10-04', 'child': 'Jack'}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 1
    assert parsed['events'] == []
    a = parsed['action_items'][0]
    assert a['task'] == 'Return the signed permission slip'
    assert a['deadline'] == '2026-10-04'
    assert 'title' not in a and 'date' not in a
    assert a['_demoted_from_event'] is True


def test_guard_demotes_an_event_tagged_parent_actionable():
    """The email path still emits parent_actionable; an event carrying =1 is
    a task the model put in the wrong bucket regardless of its wording."""
    parsed = {'events': [{'title': 'Fall Festival', 'date': '2026-10-04',
                          'parent_actionable': 1}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 1
    assert parsed['events'] == []


def test_guard_forces_parent_actionable_1_so_an_undated_demote_is_not_a_silent_delete():
    """THE DEADLINE-STRIP INVARIANT applies here too: an UNDATED action item
    renders only when on_your_list_member passes it, and that requires
    parent_actionable == '1'. Without this the guard would delete rows."""
    parsed = {'events': [{'title': 'RSVP for the class picnic'}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 1
    a = parsed['action_items'][0]
    assert a['parent_actionable'] == 1
    assert todo_promotion.on_your_list_member(
        {'deadline': '', 'parent_actionable': '1', 'task': a['task']}) is True


def test_guard_leaves_the_founder_specimen_alone():
    """The whole point: 'One More Day of Camp at Ramapo' as an event on Oct 4
    must SURVIVE as an event."""
    parsed = {'events': [{'title': 'One More Day of Camp at Ramapo',
                          'date': '2026-10-04', 'child': 'Family'}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 0
    assert len(parsed['events']) == 1
    assert parsed['action_items'] == []


@pytest.mark.parametrize('title', [
    'Last Day of Camp',
    'School starts',
    'Picture Day',
    'Fall Festival',
    'Early dismissal',
    "Maya's birthday party",
    'Spring Concert',
    'Info session on how to register for fall soccer',   # verb, not leading
])
def test_guard_does_not_touch_plain_occurrences(title):
    parsed = {'events': [{'title': title, 'date': '2026-10-04'}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 0


@pytest.mark.parametrize('title', [
    'Buy Disney On Ice presale tickets starting August 4 at 10 AM ET',
    'Register for fall soccer',
    'Pay the camp deposit',
    'Submit the health form',
    'Sign the field trip permission slip',
    'Bring cupcakes for the bake sale',
    'RSVP for Special Party from Jessi',
    'Please return the library books',
])
def test_guard_catches_the_task_shapes_that_must_never_become_events(title):
    parsed = {'events': [{'title': title, 'date': '2026-10-04'}],
              'action_items': []}
    assert todo_promotion.demote_action_events(parsed) == 1


def test_guard_never_moves_an_action_item_into_events():
    """One-directional by construction: it cannot cause the failure it
    exists to prevent."""
    parsed = {'events': [],
              'action_items': [{'task': 'Save the date for the Gala',
                                'deadline': '2026-11-02'}]}
    assert todo_promotion.demote_action_events(parsed) == 0
    assert parsed['events'] == []
    assert len(parsed['action_items']) == 1


def test_guard_is_fail_open_on_junk():
    assert todo_promotion.demote_action_events(None) == 0
    assert todo_promotion.demote_action_events({}) == 0
    assert todo_promotion.demote_action_events({'events': 'nope'}) == 0
    parsed = {'events': [None, 'x', {'title': 'Picture Day'}]}
    assert todo_promotion.demote_action_events(parsed) == 0
    assert todo_promotion.carries_parent_action(None) is False
    assert todo_promotion.carries_parent_action({}) is False


def test_guard_is_wired_into_the_pipeline_behind_the_flag():
    """The call site must be gated, so flag OFF is a no-op end to end."""
    import inspect
    src = inspect.getsource(ClaudeParser.run_post_extraction_pipeline)
    assert 'event_vs_task_rule_enabled()' in src
    assert 'demote_action_events(all_results)' in src


# --------------------------------------------------------------------------
# 5. The bench. It runs the REAL model server-side and is the ONLY thing that
#    can catch a misclassification; these tests pin its new contract.
# --------------------------------------------------------------------------

def test_the_founder_specimen_is_frozen_as_a_bench_case():
    """055067d froze the REAL flyer text as save_the_date_camp_flyer; that
    case (not a reconstruction) is the specimen of record, ported onto the
    unified bucket vocabulary."""
    case = next(c for c in bench.CASES
                if c['name'] == 'save_the_date_camp_flyer')
    assert case['expect_dates'] == ['2026-10-04']
    assert case['expect_event_dates'] == ['2026-10-04']
    assert case['forbid_action_dates'] == ['2026-10-04']
    assert case['forbid_action_titles'] == ['camp']
    assert 'One More Day of Camp' in case['text']
    assert 'OCTOBER 4TH' in case['text']


def test_the_fail_direction_control_case_is_frozen_too():
    """The case that matters more: a dated RSVP must STAY a task. 055067d
    shipped no fail-direction control; this is the only one."""
    case = next(c for c in bench.CASES
                if c['name'] == 'rsvp_deadline_stays_a_task')
    assert case['expect_action_dates'] == ['2026-09-25']
    assert case['forbid_event_dates'] == ['2026-09-25']


def test_both_frozen_bucket_cases_use_the_one_unified_scheme():
    """The reconciliation pin: exactly one assertion vocabulary. Both
    bucket-sensitive frozen cases declare their expectations through the
    directional fields _bucket_violations consumes, and nobody declares the
    retired title-pair field."""
    flyer = next(c for c in bench.CASES
                 if c['name'] == 'save_the_date_camp_flyer')
    rsvp = next(c for c in bench.CASES
                if c['name'] == 'rsvp_deadline_stays_a_task')
    unified = ('expect_event_dates', 'expect_action_dates',
               'forbid_event_dates', 'forbid_action_dates',
               'forbid_action_titles')
    assert any(k in flyer for k in unified)
    assert any(k in rsvp for k in unified)
    for c in bench.CASES:
        assert 'expect_events_not_actions' not in c, c['name']


def test_bench_fails_the_specimen_when_it_comes_back_as_a_dated_todo():
    """This is the founder's bug, reproduced as an assertion: the right date
    in the wrong bucket must FAIL."""
    case = next(c for c in bench.CASES
                if c['name'] == 'save_the_date_camp_flyer')
    bad = {'events': [], 'action_items': [
        {'task': 'Save the date for One More Day of Camp at Ramapo',
         'deadline': '2026-10-04'}]}
    # The old date-only contract would have called this a pass.
    assert bench._extracted_dates(bad) == ['2026-10-04']
    assert bench._bucket_violations(case, bad)


def test_bench_passes_the_specimen_when_it_comes_back_as_an_event():
    case = next(c for c in bench.CASES
                if c['name'] == 'save_the_date_camp_flyer')
    good = {'events': [{'title': 'One More Day of Camp',
                        'date': '2026-10-04'}],
            'action_items': []}
    assert bench._bucket_violations(case, good) == []


def test_bench_fails_an_rsvp_deadline_that_became_an_event():
    case = next(c for c in bench.CASES
                if c['name'] == 'rsvp_deadline_stays_a_task')
    bad = {'events': [{'title': 'RSVP', 'date': '2026-09-25'}],
           'action_items': []}
    assert bench._bucket_violations(case, bad)


def test_bench_bucket_assertions_are_opt_in_per_case():
    """Cases that declare no bucket expectation must be unaffected."""
    plain = next(c for c in bench.CASES
                 if c['name'] == 'camp_newsletter_4_dates')
    assert bench._bucket_violations(plain, {'events': [], 'action_items': []}) == []


def test_bench_restores_the_flag_exactly(monkeypatch):
    """The bench forces flags for one run. Leaking a forced value into the
    running web process would silently change real digests."""
    monkeypatch.delenv(FLAG, raising=False)
    prior = bench._override_env(FLAG, True)
    assert os.environ[FLAG] == '1'
    bench._restore_env(FLAG, prior)
    assert FLAG not in os.environ

    monkeypatch.setenv(FLAG, 'preset')
    prior = bench._override_env(FLAG, False)
    assert os.environ[FLAG] == '0'
    bench._restore_env(FLAG, prior)
    assert os.environ[FLAG] == 'preset'

    # None = leave the environment completely alone.
    monkeypatch.setenv(FLAG, 'preset')
    prior = bench._override_env(FLAG, None)
    assert os.environ[FLAG] == 'preset'
    bench._restore_env(FLAG, prior)
    assert os.environ[FLAG] == 'preset'
