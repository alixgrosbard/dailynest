"""2.0 shadows must look like Alix's 7am digest: calendar first, then a short to-do list."""
import os
import re
import shutil
import sys
import tempfile
from datetime import datetime, date as _date, timedelta as _timedelta


def _future_date(days=3):
    """A run-time future ISO day, so render fixtures never rot (M3)."""
    return (_date.today() + _timedelta(days=days)).isoformat()
from unittest.mock import MagicMock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from database import Database
from digest_sender import DigestSender
import oneshot_digest


def _pinned_now():
    try:
        from zoneinfo import ZoneInfo
        return datetime(2026, 8, 14, 7, 0, tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        return datetime(2026, 8, 14, 7, 0)


_PREHEADER_SPAN = re.compile(r'<div style="display:none.*?</div>', re.S)


def _body_only(html):
    """The letter with the hidden inbox-preview span removed.

    Section-ORDER assertions below locate a row by string position, and since
    BODY_TRUTH_SURFACES the preview line leads with the first rendered row --
    so an unfiltered `find()` hits that span at the very top of the document
    instead of the row it means to find. The span is not part of the body.
    """
    return _PREHEADER_SPAN.sub('', html or '')


def _sender(tmp):
    db = Database(db_path=os.path.join(tmp, 'oneshot_layout.db'))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-oneshot', 'Alix')
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._use_v2_layout = True
    s._oneshot_read_only = True
    s._render_variant = 'new'
    s._force_layout_refresh = True
    s._force_todo_surface = True
    s._force_static_digest_body = True
    s._v2_local_now_cache = _pinned_now()
    return s, db, uid


def _parsed():
    return {
        'summary': 'Camp wraps this week. Funday Sunday.',
        'events': [{
            'title': 'Camp Birchwood: last day',
            'date': '2026-08-14',
            'time': '',
            'child': 'Jack',
            'location': 'Ramapo',
            'description': 'Pack up cubbies.',
            'source_sender': 'Ramapo Country Day Camp <camp@example.com>',
            'source_subject': 'Week 7',
            'gmail_id': 'msg-camp',
        }, {
            'title': 'Family Funday at Dan and Nehas',
            'date': '2026-08-16',
            'time': '12:00 PM',
            'child': 'Jack',
            'location': '',
            'description': 'Noon at their house.',
            'source_sender': 'Dan <dan@example.com>',
            'source_subject': 'Funday',
            'gmail_id': 'msg-funday',
        }, {
            'title': 'Shining Starz gymnastics class',
            'date': '2026-09-02',
            'time': '',
            'child': 'Lucie',
            'location': '',
            'description': 'Fall session starts.',
            'source_sender': 'Shining Starz <starz@example.com>',
            'source_subject': 'Fall',
            'gmail_id': 'msg-gym',
        }, {
            'title': 'Lucie after-school soccer begins',
            'date': '2026-09-14',
            'time': '',
            'child': 'Lucie',
            'location': '',
            'description': 'Mondays after school.',
            'source_sender': 'PS 87 <school@example.com>',
            'source_subject': 'Afterschool',
            'gmail_id': 'msg-afterschool',
        }],
        'action_items': [{
            'task': 'Watch for Ramapo early enrollment',
            'deadline': None,
            'child': 'Jack',
            'parent_actionable': 1,
            'source_subject': 'Ramapo',
            'gmail_id': 'msg-watch',
        }, {
            'task': 'Reply to Shana about a playdate',
            'deadline': '2026-08-21',
            'child': 'Lucie',
            'parent_actionable': 1,
            'source_subject': 'Shana',
            'gmail_id': 'msg-shana',
            'description': 'Evenings work better — Skylar gets home wiped.',
        }, {
            'task': 'Submit SMNS required paperwork',
            'deadline': '2026-08-15',
            'child': 'Lucie',
            'parent_actionable': 1,
            'gmail_id': 'msg-paperwork',
        }],
        'schedule_changes': [],
        'items_to_bring': [],
        'coming_up': [],
    }


def test_oneshot_calendar_then_short_todo_list_like_7am():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        html = s._generate_html_v2(_parsed(), 3)
        assert 'Camp Birchwood: last day' in html
        assert 'Family Funday at Dan and Nehas' in html
        assert 'Shining Starz gymnastics class' in html
        assert 'Reply to Shana about a playdate' in html
        assert 'Watch for Ramapo early enrollment' in html
        # Nested "To do:" subtitle under an event row = wrong buttons.
        assert 'To do:</span>' not in html
        camp = html.lower().find('camp birchwood')
        funday = html.lower().find('family funday')
        gym = html.lower().find('shining starz')
        onlist = html.lower().find('>to do')
        shana = html.lower().find('reply to shana')
        paper = html.lower().find('submit smns')
        watch = html.lower().find('watch for ramapo')
        assert camp != -1 and funday != -1 and gym != -1
        assert 'after-school soccer' in html
        assert onlist != -1 and shana != -1
        assert paper != -1 and watch != -1
        # Calendar first (today, tomorrow, later), then the undated list.
        assert camp < paper < funday < shana < gym < onlist
        assert onlist < watch
        # Dated homework stays on the calendar with + Calendar, like
        # "Reply to Shana" on Alix's 7am Later section. That is the
        # format, not a bug.
        cal_html = html[:onlist]
        assert '+ Calendar' in cal_html
        assert 'See email' in cal_html
        assert 'Hide' in cal_html
        assert 'Submit SMNS required paperwork' in cal_html
        assert 'Reply to Shana about a playdate' in cal_html
        assert 'Watch for Ramapo early enrollment' not in cal_html
        # Header + one context bullet (7am anatomy).
        assert 'Noon at their house.' in cal_html
        assert 'Evenings work better' in cal_html
        # Undated standing tasks: Open / Did it / Hide, not + Calendar.
        todo_html = html[onlist:]
        assert 'Watch for Ramapo early enrollment' in todo_html
        assert 'Reply to Shana about a playdate' not in todo_html
        assert 'Submit SMNS required paperwork' not in todo_html
        assert '+ Calendar' not in todo_html
        assert re.search(r'>Open( form)?<|>RSVP<', todo_html, re.I)
        assert 'Did it' in todo_html
        assert 'Hide' in todo_html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_keeps_undated_kid_events_in_html_oneshot_only():
    """The sketch listed Jack's baseball and Vivi's party. HTML dropped
    anything without a date. 2.0 keeps the undated class as Ongoing;
    1.0 still hides undated events so those letters do not move."""
    d = tempfile.mkdtemp()
    try:
        s2, db, uid = _sender(d)
        parsed = {
            'summary': 'Jack stays in Wednesday baseball. Vivi is Saturday.',
            'events': [{
                'title': 'NY Empire: Wednesday after-school baseball',
                'date': None,
                'time': '',
                'child': 'Jack',
                'location': 'Ethical Culture Fieldston School',
                'description': 'Jack stays in the Wednesday class with school pickup.',
                'gmail_id': 'msg-empire',
            }, {
                'title': "Vivi's 3rd Birthday Party",
                'date': '2026-09-12 10:30',
                'time': '10:30 AM',
                'child': 'Lucie',
                'location': 'The Craft Studio Tribeca',
                'gmail_id': 'msg-vivi',
            }],
            'action_items': [],
            'schedule_changes': [],
            'items_to_bring': [],
            'coming_up': [],
        }
        html2, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, parsed, now=_pinned_now())
        later_at = html2.lower().find('>later<')
        ball_at = html2.lower().find('after-school baseball', later_at)
        vivi_at = html2.lower().find('3rd birthday party', later_at)
        assert later_at != -1 and ball_at != -1 and vivi_at != -1
        assert 'Ongoing' in html2
        assert ball_at > later_at
        assert vivi_at > later_at

        s1 = DigestSender(gmail_client=MagicMock(),
                          base_url='https://dailynest.io',
                          database=db, user_id=uid)
        s1._use_v2_layout = True
        s1._v2_local_now_cache = _pinned_now()
        html1 = s1._generate_html_v2(parsed, 2)
        assert '3rd Birthday Party' in html1 or '3rd birthday party' in html1.lower()
        assert 'after-school baseball' not in html1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_render_oneshot_html_uses_the_live_7am_variant():
    d = tempfile.mkdtemp()
    try:
        _s, db, uid = _sender(d)
        html, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, _parsed(), now=_pinned_now())
        assert 'Family Funday at Dan and Nehas' in html
        assert '+ Calendar' in html
        assert 'To do:</span>' not in html
        funday = html.lower().find('family funday')
        onlist = html.lower().find('>to do')
        assert funday != -1 and onlist != -1
        assert funday < onlist
        assert 'On your list' not in html
        assert "Who's got it" not in html
        assert 'background:#FFFFFF' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _phase_in_events():
    """Lucie's real 2026 ECFS ramp — the rows the 2.0 model emitted
    and `_v2_dedup_events` then collapsed to one HTML line."""
    rows = [
        ('2026-09-10', 'ECFS: Pre-K Transition, Group A (shortened day, no lunch)'),
        ('2026-09-11', 'ECFS: Pre-K Transition, Group A (shortened day, no lunch)'),
        ('2026-09-14', 'ECFS: Pre-K Transition, Whole Group'),
        ('2026-09-15', 'ECFS: Pre-K Transition, Group A (lunch day)'),
        ('2026-09-16', 'ECFS: Pre-K Transition, Group A (lunch day)'),
        ('2026-09-17', 'ECFS: Pre-K Transition, Whole Group (lunch for all)'),
        ('2026-09-18', 'ECFS: Pre-K Transition, Whole Group (lunch for all)'),
        ('2026-09-22', 'ECFS: Pre-K Regular Schedule Begins'),
    ]
    return [{'title': t, 'date': d, 'child': 'Lucie', 'time': ''}
            for d, t in rows]


def test_oneshot_dedup_keeps_every_prek_phase_in_day():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        out = s._v2_dedup_events(_phase_in_events())
        dates = [e['date'] for e in out]
        assert dates == [
            '2026-09-10', '2026-09-11', '2026-09-14', '2026-09-15',
            '2026-09-16', '2026-09-17', '2026-09-18', '2026-09-22',
        ]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_live_dedup_also_keeps_prek_phase_in_grid():
    """1.0 7am used the same 3-day merge and also lost the ramp."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s._oneshot_read_only = False
        out = s._v2_dedup_events(_phase_in_events())
        assert [e['date'] for e in out] == [
            '2026-09-10', '2026-09-11', '2026-09-14', '2026-09-15',
            '2026-09-16', '2026-09-17', '2026-09-18', '2026-09-22',
        ]
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_html_shows_the_phase_in_days():
    d = tempfile.mkdtemp()
    try:
        _s, db, uid = _sender(d)
        parsed = {
            'summary': 'Lucie starts Pre-K next month.',
            'events': _phase_in_events(),
            'action_items': [],
        }
        html, text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, parsed, now=_pinned_now())
        for needle in ('Sep 10', 'Sep 11', 'Sep 14', 'Sep 15',
                       'Sep 16', 'Sep 17', 'Sep 18', 'Sep 22'):
            assert needle in html, needle
        assert html.lower().count('pre-k transition') >= 6
        assert text.lower().count('pre-k transition') >= 6
        assert 'September 10' in text
        assert 'September 22' in text
        # Every event keeps the three visible controls in order even with no
        # source id. Only +Calendar is a live link in a read-only shadow;
        # See email and Hide stay visible but disabled and link-free.
        from bs4 import BeautifulSoup, Comment
        soup = BeautifulSoup(html, 'html.parser')
        markers = soup.find_all(
            string=lambda value: isinstance(value, Comment)
            and value.startswith('dn-acts:'))
        assert len(markers) == 8
        for marker in markers:
            assert marker == 'dn-acts:1'
            row = marker.find_parent('tr')
            controls = [tag for tag in row.select(
                'a, [aria-disabled="true"]')
                        if tag.get_text(strip=True) in
                        ('+Calendar', 'See email', 'Hide')]
            assert [tag.get_text(strip=True) for tag in controls] == [
                '+Calendar', 'See email', 'Hide']
            calendar, source, hide = controls
            assert calendar.has_attr('href')
            assert 'calendar.google.com' in calendar['href']
            for unavailable in (source, hide):
                assert unavailable.get('aria-disabled') == 'true'
                assert not unavailable.has_attr('href')
            assert source.get('title') == 'Original email unavailable'
            assert 'Did it' not in row.get_text(' ', strip=True)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_remember_event_without_gmail_id_still_has_see_email():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        parsed = {
            'summary': 'Chess starts in September.',
            'events': [{
                'title': 'chess lessons begin (every Thursday)',
                'date': '2026-09-10',
                'child': 'Jack',
                'time': '',
            }],
            'action_items': [],
        }
        html = s._generate_html_v2(parsed, 0)
        from bs4 import BeautifulSoup
        from urllib.parse import urlparse, parse_qs
        soup = BeautifulSoup(html, 'html.parser')
        controls = [tag for tag in soup.select('a, [aria-disabled="true"]')
                    if tag.get_text() in ('+Calendar', 'See email', 'Hide')]
        assert [tag.get_text() for tag in controls] == ['+Calendar', 'See email', 'Hide']
        calendar = urlparse(controls[0]['href'])
        assert calendar.netloc == 'calendar.google.com'
        assert parse_qs(calendar.query)['action'] == ['TEMPLATE']
        for control in controls[1:]:
            assert control.get('aria-disabled') == 'true'
            assert not control.has_attr('href')
        assert controls[1]['title'] == 'Original email unavailable'
        assert '<!--dn-acts:1-->' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_does_not_reprint_leftover_pile():
    """2.0 must not reprint the last 25 hours of 1.0 leftover junk.
    Leftover 69 on a paid letter fails the bar."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s._oneshot_read_only = False
        s._oneshot_path = True
        s.db.get_hidden_items_for_user_since = lambda *a, **k: {
            'events': [{'event_id': 'e1', 'title': 'Camp week 7 payment'}],
            'actions': [{'item_id': 'a1', 'task': 'Browse and enroll'}],
        }
        html = s._generate_html_v2(_parsed(), 0)
        assert 'We hid' not in html
        assert 'Left out:' not in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_live_oneshot_path_counts_as_oneshot_render():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s._oneshot_read_only = False
        s._oneshot_path = True
        assert s._is_oneshot_render() is True
        s._oneshot_path = False
        assert s._is_oneshot_render() is False
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_render_oneshot_html_forces_7am_layout_off_allowlist():
    """Andrea/Betty/Meg are live 2.0. Their briefing still has to look
    like Alix's latest digest: white page, Today/Tomorrow/Later, To do,
    Open/Did it, no Who's got it."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'offlist.db'))
        uid = db.create_user('andrea.mana2@gmail.com', 'g-andrea', 'Andrea')
        html, _text, _subj = oneshot_digest.render_oneshot_html(
            db, uid, _parsed(), now=_pinned_now())
        assert 'background:#FFFFFF' in html
        assert 'On your list' not in html
        assert "Who's got it" not in html
        assert 'Coming Up</div>' not in html
        assert '>to do' in html.lower()
        assert 'Did it' in html
        assert '+ Calendar' in html
        assert '>Hide<' in html
        assert any(label in html for label in ('Today', 'Tomorrow', 'Later'))
        assert 'Your daily briefing' in html
        assert 'Your first one' not in html
        assert 'Clear until' not in html
        assert '12 pm' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_parse_clock_and_stamp_onto_date():
    assert oneshot_digest._parse_clock_to_hhmm('6:00 PM') == '18:00'
    assert oneshot_digest._parse_clock_to_hhmm('9:00 AM') == '09:00'
    assert oneshot_digest._parse_clock_to_hhmm('12 pm') == '12:00'
    assert oneshot_digest._parse_clock_to_hhmm('9:00AM') == '09:00'
    assert oneshot_digest._parse_clock_to_hhmm('9:00AM–3:00PM') == '09:00'
    assert oneshot_digest._parse_clock_to_hhmm('10 AM - 2 PM') == '10:00'
    assert oneshot_digest._parse_clock_to_hhmm('time TBD') == ''
    assert oneshot_digest._parse_clock_to_hhmm('') == ''
    assert oneshot_digest._day_and_clock('2026-08-20', '6:00 PM') == '2026-08-20 18:00'
    assert oneshot_digest._day_and_clock('2026-08-20 18:00', '') == '2026-08-20 18:00'
    assert oneshot_digest._day_and_clock('2026-08-20', '') == '2026-08-20'
    assert oneshot_digest._day_and_clock('2026-08-20', '9:00AM–3:00PM') == '2026-08-20 09:00'


def test_oneshot_time_field_renders_product_dot_time():
    """2.0 stores 6:00 PM in `time`. The product title is Title · 6 pm.
    The event date is computed at run time — a pinned '2026-08-20' went
    stale on 2026-08-21 and the row stopped rendering at all (M3, the
    time-bomb fixture class)."""
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'clock.db'))
        uid = db.create_user('andrea.mana2@gmail.com', 'g-andrea', 'Andrea')
        parsed = {
            'summary': '',
            'events': [{
                'title': '5th Grade Parent Orientation',
                'date': _future_date(3),
                'time': '6:00 PM',
                'child': 'Zoe',
                'description': 'Kelly MacLachlan.',
            }],
            'action_items': [],
        }
        html, _text, _subj = oneshot_digest.render_oneshot_html(db, uid, parsed)
        assert '5th Grade Parent Orientation' in html
        assert '6 pm' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_monday_event_is_tomorrow_when_today_is_sunday():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        try:
            from zoneinfo import ZoneInfo
            s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0,
                                             tzinfo=ZoneInfo('America/New_York'))
        except Exception:
            s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0)
        parsed = oneshot_digest._stamp_parsed_clocks({
            'summary': '',
            'events': [{
                'title': 'Gifted class begins',
                'date': '2026-08-17',
                'time': '',
                'child': 'Zoe',
            }, {
                'title': 'Coffee with principals',
                'date': '2026-08-28',
                'time': '9:00 AM',
                'child': 'Family',
            }],
            'action_items': [],
        })
        html = s._generate_html_v2(parsed, 1)
        body = _body_only(html)
        tom = body.find('>Tomorrow<')
        later = body.find('>Later<')
        gifted = body.lower().find('gifted class')
        coffee = body.lower().find('coffee with principals')
        assert tom != -1 and later != -1
        assert tom < gifted < later < coffee
        assert '9 am' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_monday_event_is_tomorrow_even_without_sunday_flag():
    """The lift, not the week-ahead flag, is what keeps Monday out of Later."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        try:
            from zoneinfo import ZoneInfo
            s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0,
                                             tzinfo=ZoneInfo('America/New_York'))
        except Exception:
            s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0)
        s._is_sunday_send = False
        parsed = oneshot_digest._stamp_parsed_clocks({
            'summary': '',
            'events': [{
                'title': 'Gifted class begins',
                'date': '2026-08-17',
                'time': '',
                'child': 'Zoe',
            }, {
                'title': 'Coffee with principals',
                'date': '2026-08-28',
                'time': '9:00 AM',
                'child': 'Family',
            }],
            'action_items': [],
        })
        html = s._generate_html_v2(parsed, 1)
        body = _body_only(html)
        tom = body.find('>Tomorrow<')
        later = body.find('>Later<')
        gifted = body.lower().find('gifted class')
        coffee = body.lower().find('coffee with principals')
        assert tom != -1 and later != -1
        assert tom < gifted < later < coffee
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_short_title_keeps_inline_dot_time():
    d = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(d, 'short.db'))
        uid = db.create_user('andrea.mana2@gmail.com', 'g-andrea', 'Andrea')
        parsed = {
            'summary': '',
            'events': [{
                'title': 'Swim',
                'date': _future_date(3),
                'time': '6:00 PM',
                'child': 'Zoe',
            }],
            'action_items': [],
        }
        html, _text, _subj = oneshot_digest.render_oneshot_html(db, uid, parsed)
        assert '&middot; 6 pm' in html
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_hide_and_see_email_sit_on_the_right():
    """Gmail iOS was parking Hide · See email next to + Calendar. The
    left cell must be width=100% so the mute links sit on the right."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        html = s._generate_html_v2(_parsed(), 2)
        assert 'align="left" width="100%"' in html
        assert 'align="right" nowrap="nowrap"' in html
        cal = html.find('+ Calendar')
        hide = html.find('>Hide<', cal)
        assert cal != -1 and hide != -1
        left_td = html.rfind('align="left" width="100%"', 0, cal)
        right_td = html.rfind('align="right" nowrap="nowrap"', 0, hide)
        assert left_td != -1 and right_td != -1
        assert left_td < cal < right_td < hide
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_without_force_flags_still_uses_live_format():
    """2.0 is the format. Forgetting the force flags must not fall
    back to On your list / Coming Up. Default variant is prod — that
    used to AND with refresh and ship the old letter on test sends."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s._render_variant = 'prod'
        s._force_layout_refresh = False
        s._force_todo_surface = False
        s._force_static_digest_body = False
        s._oneshot_read_only = True
        s._oneshot_path = True
        assert s._is_refresh() is True
        html = s._generate_html_v2(_parsed(), 2)
        assert 'Your daily briefing' in html
        assert 'On your list' not in html
        assert 'Coming Up</div>' not in html
        assert '+ Calendar' in html
        assert '>Hide<' in html
        from oneshot_format import format_drift
        assert format_drift(html) == []
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_typical_2_0_keeps_day_31():
    """Under the byte ceiling, 2.0 stays at 60 days — Mason at day 31
    must not vanish on a normal-size briefing."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        html = s._generate_html_v2(_parsed(), 2)
        assert 'Lucie after-school soccer begins' in html
        assert s._render_horizon_days == 60
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _frances_dupes():
    """The two twin pairs from Frances's 2026-08-16 2.0 shadow."""
    events = [{
        'title': 'Auction winnings pickup – Florence, MA',
        'date': '2026-08-16',
        'child': 'Family',
        'description': 'Last pickup window today; Mon 8/17 10 AM-12 PM '
                       'is the alternate, or arrange shipping.',
        'gmail_id': 'stitch-shared',
    }, {
        'title': 'Collateral session with Dr. Juneja – parent only',
        'date': '2026-08-18',
        'child': 'Carlin',
        'description': 'Parent-only collateral session.',
        'gmail_id': 'stitch-shared',
    }, {
        'title': 'Carlin: first weekly treatment session with Dr. Juneja',
        'date': '2026-08-18',
        'child': 'Carlin',
        'description': 'Carlin\'s own weekly session, not the parent visit.',
        'gmail_id': 'stitch-shared',
    }, {
        'title': "Carlin's Atlantic Open tennis tournament",
        'date': '2026-08-22',
        'child': 'Carlin',
        'gmail_id': 'msg-open',
    }]
    actions = [{
        'task': 'Pick up auction winnings in Florence, MA tomorrow '
                '(2-5 PM) or Monday (10 AM-12 PM)',
        'deadline': '2026-08-17',
        'child': 'Family',
        'gmail_id': 'stitch-shared',
    }, {
        'task': 'Attend collateral session with Dr. Juneja at Mount Sinai '
                'on August 18 – parent only',
        'deadline': '2026-08-18',
        'child': 'Carlin',
        'gmail_id': 'stitch-shared',
    }, {
        'task': 'Register Carlin for the Atlantic Open tennis tournament',
        'deadline': '2026-08-17',
        'child': 'Carlin',
        'gmail_id': 'msg-open',
    }]
    return events, actions


def test_oneshot_keeps_two_real_juneja_appointments():
    """Parent collateral and the kid's weekly treatment are two visits
    on the same day. 2.0 must not fold them as event/event twins."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events, _actions = _frances_dupes()
        out = s._v2_dedup_events(events)
        titles = [e['title'] for e in out]
        assert any('Collateral session' in t for t in titles)
        assert any('weekly treatment' in t for t in titles)
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_oneshot_folds_frances_restatement_todos():
    """Same pickup on two days, and the two Dr. Juneja parent-visit
    rows, collapse. Kid treatment and the register to-do stay."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        events, actions = _frances_dupes()
        kept = s._v2_oneshot_fold_restatement_actions(
            actions, events, '2026-08-16')
        tasks = [a['task'] for a in kept]
        assert not any('Pick up auction winnings' in t for t in tasks)
        assert not any('Attend collateral session' in t for t in tasks)
        assert any('Register Carlin' in t for t in tasks)
        assert len(kept) == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_live_1_0_keeps_frances_twins():
    """1.0 same-email pass needs equal cores + the same date. These
    twins must still render there so 1.0 stays byte-identical."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s._oneshot_read_only = False
        s._oneshot_path = False
        events, actions = _frances_dupes()
        kept = s._v2_dedup_action_event_same_email(
            actions, events, '2026-08-16')
        assert len(kept) == 3
        assert s._v2_oneshot_fold_restatement_actions(
            actions, events, '2026-08-16') == actions
    finally:
        shutil.rmtree(d, ignore_errors=True)


def _visible(html):
    """The letter minus its hidden preheader.

    The preheader is the grey preview line Gmail shows in the inbox list:
    a `display:none;max-height:0;opacity:0` div that repeats the subject,
    which by design names the lead row. Counting occurrences across the
    whole document therefore sees every led-on row twice and calls it a
    duplicate. What these assertions are about is what the PARENT sees, so
    they count the visible body.
    """
    return re.sub(r'<div[^>]*display:\s*none[^>]*>.*?</div>', ' ', html,
                  flags=re.S | re.I)


def test_visible_strips_only_the_preheader_not_the_letter():
    """The helper must not become a way to hide a real duplicate."""
    html = (
        '<body><div style="display:none;overflow:hidden;max-height:0;'
        'opacity:0;">Auction winnings pickup</div>'
        '<table><tr><td>Auction winnings pickup</td></tr></table></body>')
    seen = _visible(html)
    assert seen.lower().count('auction winnings') == 1
    assert 'table' in seen, 'the visible letter must survive'


def test_visible_still_catches_a_genuinely_duplicated_row():
    html = (
        '<body><div style="display:none;max-height:0;">Lead row</div>'
        '<table><tr><td>Soccer practice</td></tr>'
        '<tr><td>Soccer practice</td></tr></table></body>')
    assert _visible(html).lower().count('soccer practice') == 2


def test_frances_html_shows_one_pickup_and_both_juneja_visits():
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        try:
            from zoneinfo import ZoneInfo
            s._v2_local_now_cache = datetime(
                2026, 8, 16, 7, 0, tzinfo=ZoneInfo('America/New_York'))
        except Exception:
            s._v2_local_now_cache = datetime(2026, 8, 16, 7, 0)
        events, actions = _frances_dupes()
        parsed = {
            'summary': 'Pickup today, then Carlin at Sinai.',
            'events': events,
            'action_items': actions,
            'schedule_changes': [],
            'items_to_bring': [],
            'coming_up': [],
        }
        html = s._generate_html_v2(parsed, 4)
        assert 'Auction winnings pickup' in html
        assert 'Pick up auction winnings' not in html
        assert 'Collateral session with Dr. Juneja' in html
        assert 'Attend collateral session' not in html
        assert 'first weekly treatment session' in html
        assert 'Register Carlin' in html
        seen = _visible(html).lower()
        assert seen.count('auction winnings') == 1
        assert seen.count('attend collateral') == 0
        assert seen.count('collateral session with dr. juneja') == 1
    finally:
        shutil.rmtree(d, ignore_errors=True)


def test_whale_2_0_cuts_around_30_days():
    """Packed briefing: drop October Disney, keep a day-20 row. Typical
    60-day window still applies when the letter is not a whale."""
    d = tempfile.mkdtemp()
    try:
        s, _db, _uid = _sender(d)
        s.HARD_FIT_CEILING = 4000
        parsed = _parsed()
        parsed['events'] = list(parsed['events']) + [{
            'title': 'Disney World, Kona Cafe Lunch',
            'date': '2026-10-13',
            'time': '1:15 PM',
            'child': 'Family',
            'description': 'Confirmation 123.',
        }, {
            'title': 'Breck MS Girls Soccer Placement Practice',
            'date': '2026-09-03',
            'time': '',
            'child': 'Mary',
            'description': 'First placement.',
        }]
        html = s._generate_html_v2(parsed, 8)
        assert 'Placement Practice' in html
        assert 'Kona Cafe' not in html
        assert s._render_horizon_days == 30
    finally:
        shutil.rmtree(d, ignore_errors=True)
