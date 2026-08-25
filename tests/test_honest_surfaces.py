"""Subject and preheader may only name what the body actually showed.

Courtney 2026-08-25: subject/preheader named this-morning orientation;
the HTML had no Today. Alix: the subject may only promise the final
rendered rows.
"""
import datetime
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from digest_sender import DigestSender
import oneshot_digest


TODAY = datetime.datetime(2026, 8, 25, 10, 0, 0)
TODAY_STR = '2026-08-25'
TOMORROW_STR = '2026-08-26'


def _sender():
    s = DigestSender(None, 'https://dailynest.io', None, user_id=None)
    s._v2_local_now_cache = TODAY
    s._cached_user_email = 'courtney.glickman@gmail.com'
    return s


def test_subject_skips_today_row_that_never_rendered():
    leaked = {
        'event_id': 'ev-orient',
        'title': 'New Student Orientation',
        'child': 'Family',
        'date': TODAY_STR,
    }
    survived = {
        'event_id': 'ev-geffen',
        'title': 'Geffen Academy: 9th-Grade Off-Campus',
        'child': 'Family',
        'date': TOMORROW_STR,
    }
    s = _sender()
    s._v2_last_buckets = ([], [], [leaked, survived], [])
    s._v2_rendered_op_items = [('event', survived)]
    s._v2_rendered_count_available = True
    s._v2_rendered_op_row_count = 1
    subj = s._v2_subject_lead({})
    assert 'Orientation' not in subj
    assert 'Geffen' in subj
    assert subj.startswith('Tomorrow:')


def test_subject_without_render_tracker_still_uses_buckets():
    """Unit tests that never rendered HTML keep the old bucket path."""
    today_ev = {
        'title': 'Picture day',
        'child': 'Family',
        'date': TODAY_STR,
    }
    s = _sender()
    s._v2_last_buckets = ([], [], [today_ev], [])
    assert not hasattr(s, '_v2_rendered_op_items') or \
        getattr(s, '_v2_rendered_op_items', None) is None
    subj = s._v2_subject_lead({})
    assert 'Picture day' in subj
    assert subj.startswith('Today:')


def test_rendered_today_events_helper():
    s = _sender()
    today_ev = {'title': 'First Day of School', 'date': TODAY_STR}
    later = {'title': 'Picnic', 'date': '2026-09-08'}
    s._v2_rendered_op_items = [
        ('event', today_ev),
        ('event', later),
        ('action', {'task': 'Sign form', 'deadline': TODAY_STR}),
    ]
    assert s._v2_rendered_today_events(TODAY_STR) == [today_ev]


def test_prompt_names_a_kid_only_when_the_email_does():
    text = oneshot_digest.build_oneshot_prompt(
        {'email': 'alixgrosbard@gmail.com'},
        [{'name': 'Jack', 'grade': '1st'}, {'name': 'Lucie', 'grade': 'Pre-K'}],
        [{'gmail_id': 'g1', 'sender': 'school@ecfs.org',
          'subject': 'Welcome', 'date': 'Mon, 24 Aug 2026 12:00:00 -0400',
          'body': 'Picnic is September 8.'}],
        '2026-08-25')
    assert 'blank is better than the' in text
    assert 'guess from the sender, a camp' in text


def test_claude_check_covers_courtney_when_flag_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_CLAUDE_CHECK', '1')
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK_ACCOUNTS', raising=False)
    assert oneshot_digest.claude_check_for('courtney.glickman@gmail.com')
    assert oneshot_digest.claude_check_for('jacob.alissa@gmail.com')
    monkeypatch.delenv('ONESHOT_CLAUDE_CHECK', raising=False)
    assert not oneshot_digest.claude_check_for('courtney.glickman@gmail.com')
