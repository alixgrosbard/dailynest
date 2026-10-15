"""A new ask stays past the five-limit for a week, not one morning.

Alix's letter, sent 2026-10-13 at 7:02am ET (Resend HTML): the build log
said the writer wrote "Sign up as a Pre-K lunch guest" and "Sign up for
Pre-K Mystery Reader" again, and the five-limit cut them again (14 cut,
5 kept). The newsletter came Oct 9, so the one-morning rule from PR 631
no longer protected them. Alix 2026-10-14: keep five, protect a new ask
for a week.
"""

from datetime import date, datetime

from digest_sender import DigestSender
import todo_cap


TUE = date(2026, 10, 13)


def test_first_seen_recently_is_one_week():
    for days in range(7):
        assert todo_cap.first_seen_recently(
            date(2026, 10, 13 - days), TUE), days
    assert not todo_cap.first_seen_recently(date(2026, 10, 6), TUE)
    assert not todo_cap.first_seen_recently(None, TUE)
    # A clock in the future is not trusted.
    assert not todo_cap.first_seen_recently(date(2026, 10, 14), TUE)
    assert todo_cap.first_seen_recently(datetime(2026, 10, 9, 19, 15), TUE)


OLD = [{'task': f'RSVP {n}', 'deadline': f'2026-10-{16 + n}',
        '_action_id': f'old{n}'} for n in range(5)]
LUNCH = {'task': 'Sign up as a Pre-K lunch guest', 'child': 'Lucie',
         '_action_id': 'lunch', 'gmail_id': 'prek'}
MYSTERY = {'task': 'Sign up for Pre-K Mystery Reader', 'child': 'Lucie',
           '_action_id': 'mystery', 'gmail_id': 'prek'}


class _DB:
    def __init__(self, items, sources=None):
        self.items, self.sources, self.calls = items, sources or {}, 0

    def get_action_first_seen(self, user_id, item_ids, source_ids):
        self.calls += 1
        return {'items': {i: self.items[i] for i in item_ids
                          if i in self.items},
                'sources': {s: self.sources[s] for s in source_ids
                            if s in self.sources}}

    def get_user(self, user_id):
        return {'timezone': 'America/New_York'}


def _first_seen(day):
    items = {f'old{n}': '2026-09-20 12:00:00' for n in range(5)}
    items.update({'lunch': day, 'mystery': day})
    return items


def _shown(db, todos, monkeypatch):
    monkeypatch.delenv('TODO_CAP', raising=False)
    monkeypatch.delenv('TODO_LAYOUT_V2', raising=False)
    sender = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                          database=db, user_id='u1')
    sender._v2_local_now_cache = datetime(2026, 10, 13, 7, 0)
    sender._evening_letter_active_cache = False
    sender._since_yesterday_note = None
    sender._since_yesterday_since = None
    parsed = {'_one_brain_two_layer': True, 'events': [],
              'action_items': [dict(a) for a in todos]}
    rows = sender._one_brain_chronological_sections(parsed)[-1][1]
    return [item['task'] for _k, item in rows]


def test_oct_13_sign_ups_stay_four_days_later(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    db = _DB(_first_seen('2026-10-09 19:20:00'))
    shown = _shown(db, OLD + [LUNCH, MYSTERY], monkeypatch)
    assert LUNCH['task'] in shown and MYSTERY['task'] in shown
    assert len(shown) == 7
    # One store read per letter, however often the projection runs.
    assert db.calls == 1


def test_after_a_week_they_compete_like_any_other(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    shown = _shown(_DB(_first_seen('2026-10-05 19:20:00')),
                   OLD + [LUNCH, MYSTERY], monkeypatch)
    assert LUNCH['task'] not in shown and len(shown) == 5


def test_a_reworded_copy_of_an_old_ask_is_not_new(monkeypatch):
    # The writer reworded it, so the store saved a new row today, but its
    # email was first seen three weeks ago. The earliest clock wins.
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    items = _first_seen('2026-10-13 06:00:00')
    db = _DB(items, sources={'prek': '2026-09-22 10:00:00'})
    shown = _shown(db, OLD + [LUNCH, MYSTERY], monkeypatch)
    assert LUNCH['task'] not in shown and len(shown) == 5


def test_no_clock_is_never_new(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)
    bare = [{k: v for k, v in a.items() if k not in ('_action_id', 'gmail_id')}
            for a in (LUNCH, MYSTERY)]
    shown = _shown(_DB(_first_seen('2026-10-09 19:20:00')),
                   OLD + bare, monkeypatch)
    assert len(shown) == 5


def test_switch_off_is_the_plain_five(monkeypatch):
    monkeypatch.setenv('NEW_ASKS_ALWAYS_SHOW', '0')
    shown = _shown(_DB(_first_seen('2026-10-09 19:20:00')),
                   OLD + [LUNCH, MYSTERY], monkeypatch)
    assert LUNCH['task'] not in shown and len(shown) == 5


def test_store_read_failure_keeps_the_plain_five(monkeypatch):
    monkeypatch.delenv('NEW_ASKS_ALWAYS_SHOW', raising=False)

    class _Broken(_DB):
        def get_action_first_seen(self, *a, **k):
            raise RuntimeError('db down')
    shown = _shown(_Broken({}), OLD + [LUNCH, MYSTERY], monkeypatch)
    assert len(shown) == 5


def test_store_reads_first_seen_for_one_family(tmp_path):
    from database import Database
    db = Database(db_path=str(tmp_path / 'first_seen.db'))
    with db._connection() as conn:
        conn.executemany(
            "INSERT INTO action_items (item_id, task, user_id, "
            "source_email_id, created_at) VALUES (?, ?, ?, ?, ?)",
            [('a1', 'Sign up as lunch guest', 'u1', 'prek',
              '2026-10-09 19:20:00'),
             ('a2', 'Sign up as a Pre-K lunch guest', 'u1', 'prek',
              '2026-10-13 06:00:00'),
             ('b1', 'Someone else', 'u2', 'prek', '2026-09-01 00:00:00')])
        conn.commit()
    got = db.get_action_first_seen('u1', ['a2', 'b1'], ['prek'])
    assert got['items'] == {'a2': '2026-10-13 06:00:00'}
    # Earliest for this family only; another family's row never counts.
    assert got['sources'] == {'prek': '2026-10-09 19:20:00'}
    assert db.get_action_first_seen('u1', [], []) == {'items': {},
                                                      'sources': {}}
