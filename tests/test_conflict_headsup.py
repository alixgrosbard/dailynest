"""Conflict heads-up: display-only, founder-only, OFF = byte-identical."""
import os
import sys
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import conflict_heads_up as ch
import oneshot_digest
from tests.test_oneshot_digest import CHILDREN, EMAILS


SEPT8 = [
    {'title': "Jack's baseball", 'date': '2026-09-08', 'time': '3:30',
     'child': 'Jack'},
    {'title': "Lucie's gymnastics", 'date': '2026-09-08', 'time': '3:30-4:30',
     'child': 'Lucie'},
]


def test_sept8_wednesday_330_is_one_conflict():
    hits = ch.find_time_overlaps(SEPT8)
    assert len(hits) == 1
    a, b = hits[0]
    titles = {a['title'], b['title']}
    assert "Jack's baseball" in titles
    assert "Lucie's gymnastics" in titles


def test_back_to_back_is_not_a_conflict():
    events = [
        {'title': 'Piano', 'date': '2026-09-08', 'time': '3:00-3:30'},
        {'title': 'Soccer', 'date': '2026-09-08', 'time': '3:30-4:30'},
    ]
    assert ch.find_time_overlaps(events) == []


def test_two_source_twin_is_not_a_conflict():
    events = [
        {'title': 'Picture day Friday', 'date': '2026-09-08', 'time': '3:30'},
        {'title': 'Picture Day', 'date': '2026-09-08', 'time': '3:30 PM'},
    ]
    assert ch.find_time_overlaps(events) == []


def test_unknown_time_is_not_a_conflict():
    events = [
        {'title': 'Baseball', 'date': '2026-09-08', 'time': '3:30'},
        {'title': 'Gymnastics', 'date': '2026-09-08', 'time': ''},
    ]
    assert ch.find_time_overlaps(events) == []


def test_env_may_only_narrow(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    assert ch.enabled_for('alixgrosbard@gmail.com') is True
    assert ch.enabled_for('jpkafenbaum@gmail.com') is False
    monkeypatch.setenv('CONFLICT_HEADSUP_ACCOUNTS', 'jpkafenbaum@gmail.com')
    assert ch.enabled_for('alixgrosbard@gmail.com') is False
    monkeypatch.setenv('CONFLICT_HEADSUP_ACCOUNTS', 'alixgrosbard@gmail.com')
    assert ch.enabled_for('alixgrosbard@gmail.com') is True


def test_flag_off_prompt_byte_identical(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    profile = {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'}
    a = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    b = oneshot_digest.build_oneshot_prompt(
        profile, CHILDREN, EMAILS, '2026-08-15')
    assert a == b
    assert '"conflicts"' not in a
    assert 'overlapping times' not in a
    # Kid Google Calendar alerts are a standing rule, not this flag.
    import calendar_alert as _cal
    assert _cal.WRITER_RULE in a


def test_flag_on_adds_conflicts_schema(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    monkeypatch.delenv('SCHOOL_CALENDAR_SPINE', raising=False)
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'},
        CHILDREN, EMAILS, '2026-08-15')
    assert '"conflicts"' in prompt
    assert 'overlapping times' in prompt


def test_normalize_drops_empty_summaries():
    out = ch.normalize_conflicts([
        {'summary': '', 'date': '2026-09-08'},
        {'summary': 'Jack baseball overlaps Lucie gymnastics',
         'date': '2026-09-08', 'time_window': '3:30', 'children': ['Jack', 'Lucie']},
        'not a dict',
    ])
    assert len(out) == 1
    assert out[0]['children'] == ['Jack', 'Lucie']


def test_callout_renders_pullquote_when_flag_on(monkeypatch):
    monkeypatch.setenv('CONFLICT_HEADSUP_ENABLED', '1')
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    html = s._v2_conflict_callout({
        'conflicts': [{
            'summary': "Wednesday Sept 8 — Jack's baseball (3:30) overlaps "
                       "Lucie's gymnastics (3:30–4:30).",
        }],
    })
    assert 'Heads up' in html
    assert 'Jack' in html
    assert 'border-left:3px solid' in html
    assert html.count('<a ') == 0  # no buttons on the callout


def test_callout_empty_when_flag_off(monkeypatch):
    monkeypatch.delenv('CONFLICT_HEADSUP_ENABLED', raising=False)
    from digest_sender import DigestSender
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=MagicMock(), user_id='u1')
    s._oneshot_path = True
    s._cached_user_email = 'alixgrosbard@gmail.com'
    html = s._v2_conflict_callout({
        'conflicts': [{'summary': 'should not render'}],
    })
    assert html == ''


# ---- check rubric: a flag is not a synonym for a hide -----------------------

def test_wrong_kid_relabels_and_never_deletes_the_row():
    """The cardinal sin: hiding real kid content. A wrong_kid finding
    must blank the pill and KEEP the event."""
    import oneshot_digest as od
    parsed = {'events': [{'title': 'Swim meet', 'child': 'Eddie',
                          'date': '2026-09-02'}],
              'action_items': []}
    flags = [{'title': 'Swim meet', 'reason': 'Charlie is the swimmer',
              'cls': 'wrong_kid', 'action': 'relabel',
              'severity': 'fixable', 'kind': 'event', 'idx': 0}]
    applied = od.apply_check_actions(parsed, flags)
    assert applied == {'relabel': 1}
    assert len(parsed['events']) == 1          # row survives
    assert parsed['events'][0]['child'] == ''  # pill blanked, not guessed
    # and the hide filter must not remove it
    assert od._title_is_flagged('Swim meet', flags) is False


def test_marketing_still_hides_and_legacy_flags_unchanged():
    import oneshot_digest as od
    hide = [{'title': 'Back to school sale', 'reason': 'retailer',
             'cls': 'marketing', 'action': 'hide', 'severity': 'fixable'}]
    assert od._title_is_flagged('Back to school sale', hide) is True
    legacy = [{'title': 'Gala dinner', 'reason': 'adult'}]  # no action key
    assert od._title_is_flagged('Gala dinner', legacy) is True


def test_date_suspect_keeps_the_row_and_drops_the_date():
    import oneshot_digest as od
    parsed = {'events': [],
              'action_items': [{'task': 'Submit forms',
                                'deadline': '2026-12-31'}]}
    flags = [{'title': 'Submit forms', 'cls': 'date_suspect',
              'action': 'undate', 'severity': 'fixable',
              'kind': 'action', 'idx': 0}]
    od.apply_check_actions(parsed, flags)
    assert len(parsed['action_items']) == 1
    assert parsed['action_items'][0]['deadline'] is None


def test_verdict_ladder():
    import oneshot_digest as od
    assert od.check_verdict([]) == 'clean'
    assert od.check_verdict([{'severity': 'fixable'}]) == 'fixable'
    assert od.check_verdict([{'severity': 'fixable'},
                             {'severity': 'severe'}]) == 'severe'
    # legacy flags carry no severity and must not read as clean
    assert od.check_verdict([{'title': 'x'}]) == 'fixable'


def test_unknown_class_changes_nothing():
    """An unrecognised class must not silently become a hide."""
    import oneshot_digest as od
    flags = [{'title': 'Picture day', 'cls': 'sparkle', 'action': 'report',
              'severity': 'report'}]
    assert od._title_is_flagged('Picture day', flags) is False
    parsed = {'events': [{'title': 'Picture day', 'child': 'Jack'}],
              'action_items': []}
    assert od.apply_check_actions(parsed, flags) == {}
    assert parsed['events'][0]['child'] == 'Jack'


def test_duplicate_fold_hides_the_twin_and_keeps_a_survivor():
    """Fold must be REAL: the twin routes to the Hidden footer and the
    survivor still renders. Twins share a title, so a title-matched hide
    would remove both — the event would vanish entirely."""
    import oneshot_digest as od
    parsed = {'events': [
        {'title': 'Picture day', 'child': 'Jack', 'date': '2026-09-11'},
        {'title': 'Picture day', 'child': 'Jack', 'date': '2026-09-11'},
    ], 'action_items': []}
    flags = [{'title': 'Picture day', 'cls': 'duplicate', 'action': 'fold',
              'severity': 'fixable', 'kind': 'event', 'idx': 1,
              'keep': 'Picture day'}]
    applied = od.apply_check_actions(parsed, flags)
    assert applied == {'fold': 1}
    assert od._row_is_hidden(parsed['events'][1], 'event', flags) is True
    assert od._row_is_hidden(parsed['events'][0], 'event', flags) is False


def test_fold_never_removes_the_last_copy():
    import oneshot_digest as od
    parsed = {'events': [{'title': 'Picture day', 'date': '2026-09-11'}],
              'action_items': []}
    flags = [{'title': 'Picture day', 'cls': 'duplicate', 'action': 'fold',
              'severity': 'fixable', 'kind': 'event', 'idx': 0}]
    assert od.apply_check_actions(parsed, flags) == {}
    assert od._row_is_hidden(parsed['events'][0], 'event', flags) is False


def test_hide_both_twins_keeps_one_copy():
    """Two hide findings on the same title must not delete the event."""
    import oneshot_digest as od
    parsed = {'events': [
        {'title': 'OWSC July Newsletter', 'child': 'Family'},
        {'title': 'OWSC July Newsletter', 'child': 'Family'},
    ], 'action_items': []}
    flags = [
        {'title': 'OWSC July Newsletter', 'cls': 'marketing',
         'action': 'hide', 'severity': 'fixable', 'kind': 'event', 'idx': 0},
        {'title': 'OWSC July Newsletter', 'cls': 'marketing',
         'action': 'hide', 'severity': 'fixable', 'kind': 'event', 'idx': 1},
    ]
    od.apply_check_actions(parsed, flags)
    hidden = sum(1 for e in parsed['events']
                 if od._row_marked_hidden(e))
    assert hidden == 1
    assert od._row_marked_hidden(parsed['events'][0]) is True
    assert od._row_marked_hidden(parsed['events'][1]) is False
    assert od._row_is_hidden(parsed['events'][1], 'event', flags) is False


def test_hide_resolves_to_one_row_not_every_same_title_row():
    import oneshot_digest as od
    parsed = {'events': [
        {'title': 'Book fair', 'child': 'Jack'},
        {'title': 'Book fair', 'child': 'Lucie'},
    ], 'action_items': []}
    flags = [{'title': 'Book fair', 'cls': 'marketing', 'action': 'hide',
              'severity': 'fixable', 'kind': 'event', 'idx': 0}]
    od.apply_check_actions(parsed, flags)
    assert od._row_is_hidden(parsed['events'][0], 'event', flags) is True
    assert od._row_is_hidden(parsed['events'][1], 'event', flags) is False


def test_all_unknown_classes_is_not_clean():
    import oneshot_digest as od
    assert od.check_verdict([{'severity': 'report'}]) == 'fixable'
