"""Thread-aware event grouping (2026-06-06, Tier A of the parser-consolidation work).

A back-and-forth scheduling thread (an orthodontist's "here are times" -> "confirmed
1pm") produces a VAGUE placeholder row ("Appointment at Upper East Side office", often
all-day) alongside its SPECIFIC twin ("Dr. Goldman, retainer, 1pm"). They share a Gmail
thread_id and a calendar day, but their titles barely overlap and their times differ
(all-day vs 1pm) -- so neither the title-overlap path nor the exact-datetime dedup can
safely collapse them.

The safe signal: SAME thread_id + SAME day + one side is a generic PLACEHOLDER title.
That keeps two *specific* same-day events in one threaded newsletter (Field Day 9am +
PTA 7pm) apart, and keeps three appointments in one thread (different days) as three
rows -- while folding the vague twin into the real appointment and KEEPING its time.
"""
from event_consolidation import group_events, select_survivor


def _e(title, date, thread='', child='Family', sender='', desc='',
       created='2026-06-04 00:00:00'):
    return {'title': title, 'child': child, 'child_name': child,
            'start_time': date, 'thread_id': thread, 'sender': sender,
            'description': desc, 'activity_type': '', 'created_at': created}


ORTHO = 'scheduling@nyorthodonticgroup.com'


def test_orthodontist_vague_allday_folds_into_timed_twin():
    rows = [
        _e('Appointment at Upper East Side office', '2026-06-06',
           thread='T-ortho', sender=ORTHO, created='2026-06-02 09:00:00'),
        _e('Orthodontic Appointment with Dr. Goldman (retainer tightening)',
           '2026-06-06 13:00', thread='T-ortho', sender=ORTHO,
           desc='Retainer tightening with Dr. Goldman.',
           created='2026-06-03 09:00:00'),
    ]
    groups = group_events(rows)
    assert len(groups) == 1
    surv = select_survivor(groups[0])
    assert 'Goldman' in surv['title']            # the specific title wins, not the placeholder
    assert '13:00' in (surv['start_time'] or '')  # the 1pm time is preserved


def test_two_specific_same_day_events_in_one_thread_stay_separate():
    # A school newsletter threads by subject; one threaded email lists TWO real
    # same-day events. Neither is a placeholder -> never merged.
    rows = [
        _e('Field Day', '2026-06-12 09:00', thread='T-news', sender='news@school.edu'),
        _e('PTA Meeting', '2026-06-12 19:00', thread='T-news', sender='news@school.edu'),
    ]
    assert len(group_events(rows)) == 2


def test_two_specific_all_day_events_in_one_thread_stay_separate():
    rows = [
        _e('Picture Day', '2026-06-12', thread='T-news', sender='news@school.edu'),
        _e('Pajama Day', '2026-06-12', thread='T-news', sender='news@school.edu'),
    ]
    assert len(group_events(rows)) == 2


def test_same_thread_different_days_stay_separate():
    # Three appointments in one long thread, on three different days -> three rows.
    # (Distinct specific titles so the existing title-overlap path doesn't merge
    # them on its own -- this isolates the thread rule's same-DAY gate.)
    rows = [
        _e('Appointment at the office', '2026-06-06', thread='T-ortho', sender=ORTHO),
        _e('Dr. Goldman retainer adjustment', '2026-06-20 13:00', thread='T-ortho', sender=ORTHO),
        _e('Dr. Goldman wire change', '2026-07-04 13:00', thread='T-ortho', sender=ORTHO),
    ]
    assert len(group_events(rows)) == 3


def test_placeholder_without_thread_does_not_merge():
    # A vague "Appointment" and a specific event on the same day but from DIFFERENT
    # threads/senders are NOT merged by the thread rule (no shared thread).
    rows = [
        _e('Appointment at the office', '2026-06-06', thread='T-a', sender='a@x.com'),
        _e('Dr. Goldman, retainer', '2026-06-06 13:00', thread='T-b', sender='b@y.com'),
    ]
    assert len(group_events(rows)) == 2
