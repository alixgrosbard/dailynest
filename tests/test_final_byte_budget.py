"""Defect 5 (2026-06-10 QA spot-check): Gmail clipping returned on 3 accounts.

The retired soft cap measured only today + rest-of-week row bytes against a
72KB budget. The rest of the email was not counted, so the final rendered
email could still exceed Gmail's clip threshold.

Fix under test: a final-size enforcement pass measures the FULL rendered HTML
against a ~95KB hard budget and trims ONLY far-future (>14d) Looking Ahead
rows, farthest first, replacing them with a "+N more" signpost. Near-term
content is never trimmed.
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


def _oversized_parsed(s):
    """~30 far-future fat rows + one near-term event. Titles are mutually
    dissimilar random words so the dedup passes can't collapse them."""
    rng = random.Random(42)
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    events = [{'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'}]
    for i in range(30):
        d = (today + timedelta(days=16 + (i % 13))).strftime('%Y-%m-%d')
        title = ' '.join(_fat_word(rng) for _ in range(40))   # ~400 chars
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'  # ~3KB
        events.append({'title': title, 'date': d, 'child': 'Jack',
                       'description': desc,
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    # Far-future to-dos: rendered in Looking Ahead via late_actions, which the
    # soft byte cap neither counts nor caps — the production leak shape.
    actions = []
    for i in range(25):
        d = (today + timedelta(days=16 + (i % 13))).strftime('%Y-%m-%d')
        task = ' '.join(_fat_word(rng) for _ in range(35))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        actions.append({'task': task, 'deadline': d, 'urgency': 'low',
                        'child': 'Jack', 'description': desc})
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_final_rendered_email_stays_under_gmail_clip():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _oversized_parsed(s)
        html = s._generate_html_v2(parsed, email_count=31)
        size = len(html.encode('utf-8'))
        assert size < 100000, (
            f'final rendered email is {size} bytes — past the ~95KB hard '
            f'target that clears Gmail\'s ~102KB clip')
        # the trimmed tail is signposted, never silently dropped
        assert 'more coming up' in html, 'missing the +N more signpost'
        # near-term content is never trimmed
        assert 'Soccer Practice Cleats Reminder' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_oversized_precondition_without_enforcement():
    """Sanity: the fixture genuinely renders past the budget when the final
    enforcement is bypassed (variant 'old' keeps the legacy clip-prone path)."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        s._render_variant = 'old'
        parsed = _oversized_parsed(s)
        html = s._generate_html_v2(parsed, email_count=31)
        assert len(html.encode('utf-8')) > 100000, (
            'fixture too small to exercise the byte budget — fatten the rows')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _within_14d_flood_parsed(s):
    """The 2026-06-11 leak shape: a camp-season flood of Looking Ahead rows
    that are all WITHIN 14 days (days 8-13 — beyond this calendar week, so
    they land in Looking Ahead, but inside the old trim pass's near_cut
    protection). The original budget pass refused to touch any of them and
    shipped >102KB."""
    rng = random.Random(7)
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    events = [{'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'}]
    for i in range(30):
        d = (today + timedelta(days=8 + (i % 6))).strftime('%Y-%m-%d')
        title = ' '.join(_fat_word(rng) for _ in range(40))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        events.append({'title': title, 'date': d, 'child': 'Jack',
                       'description': desc,
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    actions = []
    for i in range(25):
        d = (today + timedelta(days=8 + (i % 6))).strftime('%Y-%m-%d')
        task = ' '.join(_fat_word(rng) for _ in range(35))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        actions.append({'task': task, 'deadline': d, 'urgency': 'low',
                        'child': 'Jack', 'description': desc})
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_within_14d_looking_ahead_flood_stays_under_clip():
    """2026-06-11: digests still shipped >102KB AFTER the final byte budget
    landed, because every Looking Ahead row sat inside the 14-day protection
    window (camp season) and the trim ladder had nothing it was allowed to
    cut. When the protected tier alone overflows, the budget must extend to
    the rest of the Looking Ahead section (farthest-first) rather than ship
    a clipped email — Gmail's clip silently cuts the BOTTOM of the email
    (hidden-items footer, unsubscribe), which is strictly worse than a
    signposted trim."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _within_14d_flood_parsed(s)
        html = s._generate_html_v2(parsed, email_count=31)
        size = len(html.encode('utf-8'))
        assert size < 100000, (
            f'final rendered email is {size} bytes — the within-14d Looking '
            f'Ahead flood was not trimmed')
        assert 'more coming up' in html, 'missing the +N more signpost'
        # This-week content is never trimmed.
        assert 'Soccer Practice Cleats Reminder' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_per_recipient_rerender_stays_capped_and_snapshot_equals_sent(monkeypatch):
    """The full send path: every recipient's HTML (base render AND the
    personalized per-recipient re-render) must be under the budget, the
    digest_history snapshot must be byte-identical to what the account
    holder was sent, and the [digest-bytes] log line must record the sent
    size per recipient (prod truth is one log-grep away)."""
    import email_service

    tmp = tempfile.mkdtemp()
    try:
        monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
        s = _sender_with_db(tmp)
        # A named co-parent forces the per-recipient personalization
        # re-render path for nanny@.
        s.db.get_user_recipients = lambda uid: [
            {'email': 'nanny@example.com', 'name': 'Dana Smith'}]

        sent = []  # [(to, html_body)]
        def _fake_send(to=None, subject=None, html_body=None, text_body=None,
                       extra_headers=None, idempotency_key=None, **kw):
            sent.append((to, html_body))
            return {'id': f'msg-{len(sent)}'}
        monkeypatch.setattr(email_service, 'send_email', _fake_send)

        parsed = _oversized_parsed(s)
        ok = s.generate_and_send(['parent@example.com', 'nanny@example.com'],
                                 parsed, email_count=31)
        assert ok is True
        assert len(sent) == 2
        for to, html in sent:
            size = len((html or '').encode('utf-8'))
            assert size < 100000, (
                f'sent HTML for {to} is {size} bytes — a send path bypassed '
                f'the final byte budget')

        # digest_history snapshot == the bytes the account holder received,
        # so the nightly length(digest_content) self-check measures the
        # real sent email.
        hist = s.db.get_user_digest_history(s.user_id, 1)
        assert hist, 'no digest_history row written'
        parent_html = dict(sent)['parent@example.com']
        # The account holder's mailed copy carries their own signed
        # unsubscribe link (2026-10-07); the stored snapshot keeps the bare
        # footer. Nothing else may differ.
        import re as _re
        assert hist[0]['digest_content'] == _re.sub(
            r'/unsubscribe\?u=[^&"]+&t=[0-9a-f]+', '/unsubscribe', parent_html)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_digest_bytes_log_line_emitted_per_recipient(monkeypatch, capsys):
    import email_service

    tmp = tempfile.mkdtemp()
    try:
        monkeypatch.setenv('DIGEST_SAFETY_GATE_ENABLED', '0')
        s = _sender_with_db(tmp)
        monkeypatch.setattr(email_service, 'send_email',
                            lambda **kw: {'id': 'msg-1'})
        today = s._v2_now_local()
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        parsed = {'summary': '', 'events': [
            {'title': 'Soccer Practice Cleats Reminder', 'date': near,
             'child': 'Jack'}], 'action_items': [], 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': []}
        s.generate_and_send(['parent@example.com'], parsed, email_count=1)
        out = capsys.readouterr().out
        assert '[digest-bytes] user=parent@example.com' in out
        assert 'bytes=' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ====================================================== tier 3: This Week trim
#
# 2026-06-11 pm: 3 customer digests HELD (gmail_clip) and the 2h auto-rerun
# re-failed, because during camp season the bulk of a whale digest sits in
# Today / Tomorrow / This Week — sections tiers 1-2 refuse to touch — so the
# trim ladder ran out of trimmable rows and shipped >102KB. Tier 3 trims
# This-Week rows farthest-first (never today/tomorrow) behind an honest
# "+N more this week" link to the family timeline (/history), the same
# surface the old never-clip cap pointed at.

def _pin_monday(s):
    """Pin the render clock to a Monday morning so days 2-5 are guaranteed
    to fall inside 'this calendar week' (the section split is Mon-Sun)."""
    from datetime import datetime
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 6, 15, 7, 0)
    return s._v2_local_now_cache


def _becky_shaped_parsed(s):
    """Camp-season whale: EVERYTHING within 7 days (Today + Tomorrow +
    This Week), >130KB rendered — the 2026-06-11 held-digest shape. No
    Looking Ahead rows at all, so tiers 1-2 have nothing to trim."""
    rng = random.Random(11)
    today = s._v2_now_local()

    def d(n):
        return (today + timedelta(days=n)).strftime('%Y-%m-%d')

    events = [
        {'title': 'Crazy Hat Parade', 'date': d(0), 'child': 'Jack'},
        {'title': 'Swim Carnival Finals', 'date': d(1), 'child': 'Jack'},
    ]
    for i in range(30):
        title = ' '.join(_fat_word(rng) for _ in range(40))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        events.append({'title': title, 'date': d(2 + (i % 4)), 'child': 'Jack',
                       'description': desc,
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    actions = []
    for i in range(8):
        task = ' '.join(_fat_word(rng) for _ in range(35))
        desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
        actions.append({'task': task, 'deadline': d(2 + (i % 4)),
                        'urgency': 'low', 'child': 'Jack', 'description': desc})
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_becky_shaped_precondition_renders_past_clip_without_enforcement():
    """Sanity: the all-within-7-days whale genuinely renders >130KB when the
    final enforcement is bypassed (the held digests were 107/121/133KB and
    the becky test-bed render was 132,585 bytes on the pre-fix code)."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        _pin_monday(s)
        s._render_variant = 'old'
        html = s._generate_html_v2(_becky_shaped_parsed(s), email_count=40)
        assert len(html.encode('utf-8')) > 130000, (
            'fixture too small to reproduce the camp-season whale — fatten it')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_becky_shaped_this_week_flood_lands_under_budget_with_signpost():
    """The held-digest shape must now land under 100KB, with the trimmed
    This-Week tail behind an honest '+N more this week' link to the family
    timeline, and today/tomorrow rows untouched."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        _pin_monday(s)
        html = s._generate_html_v2(_becky_shaped_parsed(s), email_count=40)
        size = len(html.encode('utf-8'))
        assert size < 100000, (
            f'final rendered email is {size} bytes — the This-Week camp flood '
            f'was not trimmed (tier 3 missing)')
        assert 'more this week' in html, 'missing the tier-3 signpost'
        assert '/history' in html, (
            'tier-3 signpost must link to the family timeline so trimmed '
            'rows stay reachable')
        # Today and Tomorrow rows are NEVER trimmed.
        assert 'Crazy Hat Parade' in html
        assert 'Swim Carnival Finals' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_today_tomorrow_alone_over_budget_now_rescued_by_hard_fit(capsys):
    """SUPERSEDED 2026-06-13 by tier 5 (hard-fit). This shape — today+tomorrow
    rows alone past the budget — used to ship OVERSIZED (the old last resort),
    because tiers 1-3 won't trim near-term rows and tier 4 (compact) keeps the
    full per-row affordance cluster. Tier 5 now strips that cluster (keeps
    See email per row) so even a near-term-only whale lands under Gmail's clip.
    The digest no longer ships oversized; it fits."""
    rng = random.Random(3)
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = _pin_monday(s)

        def d(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        events = []
        for i in range(15):
            desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
            events.append({'title': ' '.join(_fat_word(rng) for _ in range(40)),
                           'date': d(0), 'child': 'Jack', 'description': desc})
        for i in range(30):
            desc = ' '.join(_fat_word(rng) for _ in range(300)) + '.'
            events.append({'title': ' '.join(_fat_word(rng) for _ in range(40)),
                           'date': d(1), 'child': 'Jack', 'description': desc})
        parsed = {'summary': '', 'events': events, 'action_items': [],
                  'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}
        html = s._generate_html_v2(parsed, email_count=45)
        size = len(html.encode('utf-8'))
        assert size <= 100000, (
            'tier 5 hard-fit must land even a near-term-only whale under '
            'Gmail\'s clip')
        out = capsys.readouterr().out
        assert '[v2 hard-fit]' in out, 'hard-fit rescue must log loudly'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_tier3_trims_farthest_first_and_protects_today_tomorrow():
    """Direct unit test of the tier-3 ladder: This-Week rows go farthest
    date first; rows dated today/tomorrow are never candidates."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        def tw_row(n, i):
            return (k(n), f'<tr><td>tw-day{n}-{i} ' + 'y' * 2800 + '</td></tr>')

        protected = [tw_row(0, 0), tw_row(1, 0)]
        trimmable = [tw_row(2, 0), tw_row(3, 0), tw_row(4, 0), tw_row(5, 0)]
        rows = protected + trimmable
        # Sized so trimming the two farthest rows (day 5 + day 4) is enough;
        # day 2 must survive (farthest-FIRST, not indiscriminate). Recalibrated
        # 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 48000
        html = ('<html><body>' + filler
                + '<table>' + ''.join(r for _, r in rows) + '</table>'
                + '</body></html>')
        out = s._v2_enforce_final_byte_budget(html, [], tw_rows=rows)
        size = len(out.encode('utf-8'))
        assert size <= s.FINAL_BYTE_BUDGET
        # Farthest-first: day 5 (and 4) trimmed before day 2.
        assert 'tw-day5-0' not in out
        assert 'tw-day2-0' in out
        # Today/tomorrow rows always survive.
        assert 'tw-day0-0' in out
        assert 'tw-day1-0' in out
        assert 'more this week' in out
        assert '/history' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_tier3_general_school_rows_are_trimmable():
    """General-School/Schoolwide block rows dated beyond tomorrow are
    tier-3-trimmable the same way; tomorrow's and undated lines are not."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        gs_far = [(k(3 + i), f'<div>gs-far-{i} ' + 'z' * 3000 + '</div>')
                  for i in range(4)]
        gs_tomorrow = (k(1), '<div>gs-tomorrow-protected</div>')
        gs_undated = ('9999', '<div>gs-undated-protected</div>')
        gs_rows = gs_far + [gs_tomorrow, gs_undated]
        # Recalibrated 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 50000
        html = ('<html><body>' + filler
                + ''.join(r for _, r in gs_rows) + '</body></html>')
        out = s._v2_enforce_final_byte_budget(html, [], gs_rows=gs_rows)
        assert len(out.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
        assert 'gs-far-3' not in out, 'farthest GS row must trim first'
        assert 'gs-tomorrow-protected' in out
        assert 'gs-undated-protected' in out
        assert 'more this week' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_under_budget_render_is_untouched():
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()
        near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
        parsed = {'summary': '', 'events': [
            {'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'},
        ], 'action_items': [], 'schedule_changes': [], 'items_to_bring': [],
            'coming_up': []}
        html = s._generate_html_v2(parsed, email_count=1)
        assert 'more coming up' not in html  # no signpost when nothing trimmed
        assert 'Soccer Practice Cleats Reminder' in html
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---------------------------------------------------------------------------
# Camp reserve (2026-06-14): a far-future camp start date is trimmed LAST,
# after generic far-future rows, so it stays visible in the body.
# ---------------------------------------------------------------------------

def test_camp_reserve_keeps_camp_start_date_visible():
    """The farthest-future row is a camp start date; generic far rows sit
    nearer. Old logic would trim the camp row first (farthest-first). The
    reserve must keep it and sacrifice the nearer generic far rows instead."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        pad = 'q' * 3000
        # Camp is the FARTHEST row (day 40); generics are nearer (days 30-22).
        camp = (k(40), f'<tr><td>CAMP-START-ramaquois {pad}</td></tr>',
                'ramaquois.com')
        generics = [(k(30 - 2 * i), f'<tr><td>generic-far-{i} {pad}</td></tr>',
                     None) for i in range(5)]   # days 30,28,26,24,22
        la_rows = [camp] + generics
        # Size so trimming ~2 rows fits. Recalibrated 2026-08-06 for the
        # corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 45000
        html = ('<html><body>' + filler + '<table>'
                + ''.join(r for _, r, _ in la_rows) + '</table></body></html>')
        out = s._v2_enforce_final_byte_budget(html, la_rows)
        assert len(out.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
        # Camp start date survives even though it was the farthest row.
        assert 'CAMP-START-ramaquois' in out
        # The nearest-to-cut generic far rows are sacrificed first.
        assert 'generic-far-0' not in out   # day 30, farthest generic
        assert 'more coming up' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_camp_reserve_only_protects_two_per_camp():
    """The reserve caps at 2 rows per camp — a single camp's flood of
    far-future theme days can't all be protected, so the rest stay trimmable
    and the email still fits."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        pad = 'q' * 3000
        # 8 far-future rows, ALL the same camp. Only the soonest 2 are reserved.
        la_rows = [(k(20 + i), f'<tr><td>camp-themeday-{i} {pad}</td></tr>',
                    'vega.com') for i in range(8)]
        # Recalibrated 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 40000
        html = ('<html><body>' + filler + '<table>'
                + ''.join(r for _, r, _ in la_rows) + '</table></body></html>')
        out = s._v2_enforce_final_byte_budget(html, la_rows)
        # Reserve never blocks fit.
        assert len(out.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
        # The soonest theme day (day 20) is among the reserved 2 -> survives.
        assert 'camp-themeday-0' in out
        # The farthest theme days are trimmable despite being camp rows.
        assert 'camp-themeday-7' not in out


    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_camp_reserve_releases_when_nothing_else_left_to_trim():
    """Bounded reserve: when the camp rows are the ONLY far rows and the
    email is still over budget, the reserved rows themselves get trimmed —
    the never-clip guarantee outranks the reserve."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        pad = 'q' * 6000
        # Two camp rows only (both reserved), but together far over budget.
        la_rows = [(k(20), f'<tr><td>camp-only-0 {pad}</td></tr>', 'vega.com'),
                   (k(25), f'<tr><td>camp-only-1 {pad}</td></tr>', 'vega.com')]
        # Recalibrated 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 50000
        html = ('<html><body>' + filler + '<table>'
                + ''.join(r for _, r, _ in la_rows) + '</table></body></html>')
        out = s._v2_enforce_final_byte_budget(html, la_rows)
        # The reserve does not prevent the trim that keeps us under the clip.
        assert len(out.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
        assert 'more coming up' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _oversized_with_farthest_camp(s):
    """A generic far-future flood (days 15-25, all >14d so far-tier and inside
    the 30-day render horizon) PLUS a same-source camp pile dated FARTHEST
    (day 29). The camp pile folds (camp first-day cross-bin) into one parent;
    being the farthest Looking-Ahead row, a plain farthest-first trim would
    cut it first."""
    rng = random.Random(11)
    today = s._v2_now_local()
    near = (today + timedelta(days=2)).strftime('%Y-%m-%d')
    events = [{'title': 'Soccer Practice Cleats Reminder', 'date': near, 'child': 'Jack'}]
    actions = []
    for i in range(34):
        d = (today + timedelta(days=15 + (i % 11))).strftime('%Y-%m-%d')
        events.append({'title': ' '.join(_fat_word(rng) for _ in range(40)),
                       'date': d, 'child': 'Jack',
                       'description': ' '.join(_fat_word(rng) for _ in range(300)) + '.',
                       'location': ' '.join(_fat_word(rng) for _ in range(12))})
    for i in range(20):
        d = (today + timedelta(days=15 + (i % 11))).strftime('%Y-%m-%d')
        actions.append({'task': ' '.join(_fat_word(rng) for _ in range(35)),
                        'deadline': d, 'urgency': 'low', 'child': 'Jack',
                        'description': ' '.join(_fat_word(rng) for _ in range(300)) + '.'})
    camp_day = (today + timedelta(days=29)).strftime('%Y-%m-%d')
    CAMP = 'office@campvega.com'          # camp-domain sender
    SUBJ = 'Camp Vega Summer Schedule Details'
    events.append({'title': 'Camp Vega first day orientation', 'date': camp_day,
                   'child': 'Jack', 'gmail_id': 'campvega-1', 'event_id': 'cv0',
                   'source_sender': CAMP, 'source_subject_full': SUBJ})
    actions.extend([
        {'task': 'Pack a labeled water bottle and towel for camp',
         'deadline': camp_day, 'child': 'Jack', 'urgency': 'low',
         'gmail_id': 'campvega-1', 'source_sender': CAMP, 'source_subject_full': SUBJ},
        {'task': 'Send in the signed camp health form before drop-off',
         'deadline': camp_day, 'child': 'Jack', 'urgency': 'low',
         'gmail_id': 'campvega-1', 'source_sender': CAMP, 'source_subject_full': SUBJ},
    ])
    return {'summary': '', 'events': events, 'action_items': actions,
            'schedule_changes': [], 'items_to_bring': [], 'coming_up': []}


def test_folded_camp_pile_survives_byte_budget_via_reserve():
    """STACK-SAFETY (founder ask): fold + camp reserve + byte-budget together,
    not each in isolation. A same-source camp pile folds into ONE parent that
    is the FARTHEST Looking-Ahead row. A plain farthest-first trim would cut
    it first; the reserve must keep the folded camp row in the body while the
    generic flood is trimmed — i.e. the folded parent carried its camp key
    from the fold all the way into the reserve."""
    import copy
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        parsed = _oversized_with_farthest_camp(s)
        # Precondition: without the byte budget this genuinely overflows AND
        # the camp content renders (so survival below is meaningful).
        s._render_variant = 'old'
        raw = s._generate_html_v2(copy.deepcopy(parsed), email_count=55)
        assert len(raw.encode('utf-8')) > 100000, 'fixture must overflow'
        assert 'Camp Vega' in raw, 'camp must render before any trim'

        s2 = _sender_with_db(tempfile.mkdtemp())
        html = s2._generate_html_v2(copy.deepcopy(parsed), email_count=55)
        size = len(html.encode('utf-8'))
        assert size < 100000, f'must clear Gmail clip, got {size} bytes'
        assert 'more coming up' in html, 'byte budget must have trimmed (signpost)'
        # The folded camp row survived the trim even though it was the farthest
        # Looking-Ahead row — the camp key reached the reserve through the fold.
        assert 'Camp Vega' in html, (
            'folded camp start date must survive the per-camp reserve')
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def test_byte_budget_tolerates_legacy_two_tuple_la_rows():
    """Older callers pass (key, html) 2-tuples; the pass must still trim."""
    tmp = tempfile.mkdtemp()
    try:
        s = _sender_with_db(tmp)
        today = s._v2_now_local()

        def k(n):
            return (today + timedelta(days=n)).strftime('%Y-%m-%d')

        pad = 'q' * 3000
        la_rows = [(k(30 - 2 * i), f'<tr><td>legacy-far-{i} {pad}</td></tr>')
                   for i in range(5)]
        # Recalibrated 2026-08-06 for the corrected (lower) FINAL_BYTE_BUDGET.
        filler = 'x' * 48000
        html = ('<html><body>' + filler + '<table>'
                + ''.join(r for _, r in la_rows) + '</table></body></html>')
        out = s._v2_enforce_final_byte_budget(html, la_rows)
        assert len(out.encode('utf-8')) <= s.FINAL_BYTE_BUDGET
        assert 'more coming up' in out
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
