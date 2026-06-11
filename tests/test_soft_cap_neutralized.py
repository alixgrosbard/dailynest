"""P0 follow-up (2026-06-10): the legacy soft byte cap silently trimmed
NEAR-TERM Coming Up rows.

Reviewer repro: with the today/rest sections already past the soft cap's 72KB
budget, `_v2_byte_cap_coming_up` trimmed 6 of 8 coming-up events dated only
days out — with NO signpost ('_v2_overflow_link' returns '' since 2026-06-05)
and no rescue (the completeness floor only re-adds items mirrored in
parsed_data['coming_up'], and these came in via parsed_data['events']).

Since 3ca04c9 the FINAL byte-budget pass (`_v2_enforce_final_byte_budget`)
measures the real shipped bytes, protects everything <=14d, trims
farthest-first and signposts accurately. The old soft cap is therefore
redundant AND unsafe — fix under test: it is a no-op that returns its input
unchanged, and the final pass alone keeps oversized renders under budget
(tests/test_final_byte_budget.py).
"""
import os
import random
import shutil
import sys
import tempfile
from datetime import timedelta

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from digest_sender import DigestSender


def _sender_with_db(tmp):
    from database import Database
    db = Database(db_path=os.path.join(tmp, 't.db'))
    uid = db.create_user('parent@example.com', 'g-1', 'Test Parent')
    return DigestSender(gmail_client=None, base_url='https://dailynest.io',
                        database=db, user_id=uid)


def _fat_word(rng, n=9):
    return ''.join(rng.choice('bcdfghjklmnpqrstvwz') for _ in range(n))


def _repro_parsed(s):
    """The reviewer's repro shape: today-section rows alone blow past the old
    soft cap's 72KB budget, then 8 near-term coming-up events follow. Days
    8-13 are used (instead of the reviewer's ~5) so the events land in the
    Coming Up bucket on EVERY weekday the test runs, while staying inside the
    <=14d never-trim window. Titles are mutually dissimilar random words so
    no dedup pass collapses them; all-day rows on shared dates are never
    merged by _v2_dedup_exact_datetime."""
    rng = random.Random(7)
    today = s._v2_now_local()
    events = []
    for i in range(25):
        title = ' '.join(_fat_word(rng) for _ in range(40))     # ~400 chars
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'  # ~3KB, one sentence
        events.append({'title': title, 'date': today.strftime('%Y-%m-%d'),
                       'child': 'Jack', 'description': desc,
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    near_titles = []
    for i in range(8):
        d = (today + timedelta(days=8 + (i % 6))).strftime('%Y-%m-%d')
        title = ' '.join(_fat_word(rng) for _ in range(3))
        near_titles.append(title)
        events.append({'title': title, 'date': d, 'child': 'Jack'})
    parsed = {'summary': '', 'events': events, 'action_items': [],
              'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
    return parsed, near_titles


def test_near_term_coming_up_rows_all_render_in_oversized_prod_digest():
    """All 8 near-term coming-up events must ship in the 'prod' variant even
    when the rest of the digest is oversized. Before the fix, the soft cap
    trimmed 6 of them with no signpost."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed, near_titles = _repro_parsed(s)
        html = s._generate_html_v2(parsed, email_count=33)
        missing = [t for t in near_titles if t not in html]
        assert not missing, (
            f'{len(missing)} of 8 near-term coming-up events silently '
            f'trimmed from the prod render: {missing}')
        # nothing >14d exists, so no "+N more" signpost should appear either
        assert 'more coming up' not in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_soft_byte_cap_is_a_no_op():
    """The neutralized soft cap returns its input unchanged (trimmed=0) even
    when used_bytes is absurdly over its old 72KB budget."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        rows = [{'title': f'Event {i}', 'date': '2026-07-01', 'child': 'Jack'}
                for i in range(10)]
        kept, trimmed = s._v2_byte_cap_coming_up(rows, used_bytes=10_000_000)
        assert kept == rows
        assert trimmed == 0
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
