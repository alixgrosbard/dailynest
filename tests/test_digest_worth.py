"""The one thing + receipt line. OFF = byte-identical. Allowlist-gated."""
import os
import re
import html
from datetime import datetime
from unittest.mock import MagicMock

import pytest

import digest_worth as dw
from digest_sender import DigestSender
from database import Database
import oneshot_format


FOUNDER = 'alixgrosbard@gmail.com'
JORDAN = 'jpkafenbaum@gmail.com'
STRANGER = 'random.parent@gmail.com'
TODAY = '2026-08-15'

BETTY_CANCEL = {
    'task': 'Cancel KSD spot before August 15 if needed '
            '(cancellation fee $100; no refunds at all starting August 16)',
    'deadline': TODAY,
    'urgency': 'high',
}

_LAME_QUIET = (
    'nothing needs you', 'next up:', 'enjoy', 'relax',
    'quiet day', 'all clear', "you're on top", "you are on top",
)


def _assert_not_lame(sentence):
    low = (sentence or '').lower()
    for phrase in _LAME_QUIET:
        assert phrase not in low, sentence


@pytest.fixture(autouse=True)
def _clean_env():
    for k in (
        'ONE_THING_ENABLED', 'ONE_THING_ACCOUNTS',
        'RECEIPT_LINE_ENABLED', 'RECEIPT_LINE_ACCOUNTS',
    ):
        os.environ.pop(k, None)
    yield
    for k in (
        'ONE_THING_ENABLED', 'ONE_THING_ACCOUNTS',
        'RECEIPT_LINE_ENABLED', 'RECEIPT_LINE_ACCOUNTS',
    ):
        os.environ.pop(k, None)


def _strip(html):
    return re.sub(r'<[^>]+>', '', html or '').strip()


def test_flag_off_nobody_gets_it():
    assert dw.one_thing_enabled_for(FOUNDER) is False
    assert dw.receipt_line_enabled_for(FOUNDER) is False
    assert dw.one_thing_enabled_for(JORDAN) is False


def test_flag_on_allowlist_only(monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    monkeypatch.setenv('RECEIPT_LINE_ENABLED', '1')
    assert dw.one_thing_enabled_for(FOUNDER) is True
    assert dw.one_thing_enabled_for(JORDAN) is True
    assert dw.one_thing_enabled_for('beckykatzdavis@gmail.com') is True
    assert dw.one_thing_enabled_for('lcfreeman@gmail.com') is True
    assert dw.one_thing_enabled_for(STRANGER) is False
    assert dw.receipt_line_enabled_for(STRANGER) is False


def test_env_may_only_narrow(monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    monkeypatch.setenv('ONE_THING_ACCOUNTS', FOUNDER)
    assert dw.one_thing_enabled_for(FOUNDER) is True
    assert dw.one_thing_enabled_for(JORDAN) is False
    monkeypatch.setenv('ONE_THING_ACCOUNTS', STRANGER)
    assert dw.one_thing_enabled_for(FOUNDER) is False
    assert dw.one_thing_enabled_for(STRANGER) is False


def test_alix_only_narrow_hides_the_sentence_from_jordan(tmp_path, monkeypatch):
    """Day-one test can be Alix alone. Jordan stays on today's letter."""
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    monkeypatch.setenv('ONE_THING_ACCOUNTS', FOUNDER)
    jordan, _, _ = _sender(tmp_path / 'j', email=JORDAN)
    assert jordan._v2_narrative_html(
        {'summary': ''}, [], [BETTY_CANCEL], [], []) == ''
    alix, _, _ = _sender(tmp_path / 'a', email=FOUNDER)
    html = alix._v2_narrative_html(
        {'summary': ''}, [], [BETTY_CANCEL], [], [])
    assert 'Cancel KSD' in html


def test_betty_money_due_today_is_the_one_thing():
    sentence = dw.one_thing_sentence(
        actions=[BETTY_CANCEL],
        this_week=[{'title': 'Soccer practice', 'date': TODAY, 'child': 'Mary'}],
        today_iso=TODAY)
    assert sentence.startswith('One thing today:')
    assert 'Cancel KSD' in sentence
    _assert_not_lame(sentence)


def test_watch_for_loses_to_a_real_form():
    sentence = dw.one_thing_sentence(
        actions=[
            {'task': 'Watch for mid-August email about pickup',
             'deadline': TODAY, 'urgency': 'high'},
            {'task': "Sign Lucie's field-trip form",
             'deadline': TODAY, 'urgency': 'medium'},
        ],
        today_iso=TODAY)
    assert "field-trip form" in sentence
    assert 'Watch for' not in sentence


def test_nanny_hiring_is_never_the_one_thing():
    sentence = dw.one_thing_sentence(
        actions=[
            {'task': 'Confirm Tuesday caregiver trial with Sarah',
             'deadline': TODAY, 'urgency': 'high'},
            {'task': 'CGPS: 6th Grade Dean call with Brooke Waldman',
             'deadline': TODAY, 'urgency': 'medium'},
        ],
        today_iso=TODAY)
    assert 'Dean call' in sentence
    assert 'caregiver' not in sentence.lower()
    assert 'trial' not in sentence.lower()


def test_quiet_day_is_still_the_one_thing():
    sentence = dw.one_thing_sentence(
        actions=[{'task': 'Submit physical', 'deadline': '2026-08-20'}],
        this_week=[{'title': 'Chess lessons begin', 'date': '2026-09-10'}],
        today_iso=TODAY)
    assert sentence == 'One thing Thursday: Submit physical.'
    _assert_not_lame(sentence)


def test_tomorrow_is_named_tomorrow():
    sentence = dw.one_thing_sentence(
        actions=[{'task': 'Pack the green shirt', 'deadline': '2026-08-16'}],
        today_iso=TODAY)
    assert sentence == 'One thing tomorrow: Pack the green shirt.'
    _assert_not_lame(sentence)


def test_far_date_uses_the_month_not_a_weekday():
    sentence = dw.one_thing_sentence(
        this_week=[{'title': 'Chess lessons begin', 'date': '2026-09-10'}],
        today_iso=TODAY)
    assert sentence == 'One thing coming Sep 10: Chess lessons begin.'
    _assert_not_lame(sentence)


def test_same_weekday_next_week_is_the_date():
    """Today is Saturday Aug 15. Next Saturday is Aug 22, not 'Saturday'."""
    assert dw.coming_when(TODAY, '2026-08-22') == 'Aug 22'
    sentence = dw.one_thing_sentence(
        this_week=[{'title': 'Soccer', 'date': '2026-08-22'}],
        today_iso=TODAY)
    assert sentence == 'One thing coming Aug 22: Soccer.'
    _assert_not_lame(sentence)


def test_empty_lists_invent_nothing():
    assert dw.one_thing_sentence(today_iso=TODAY) is None
    assert dw.one_thing_sentence(
        actions=[{'task': '', 'deadline': TODAY}], today_iso=TODAY) is None


def test_today_schedule_change_beats_a_later_to_do():
    sentence = dw.one_thing_sentence(
        actions=[{'task': 'Pay camp', 'deadline': '2026-08-22'}],
        schedule_changes=[{'change': 'Early dismissal at 1pm', 'date': TODAY}],
        today_iso=TODAY)
    assert sentence.startswith('One thing today:')
    assert 'Early dismissal' in sentence


def test_prep_event_beats_a_plain_today_event():
    sentence = dw.one_thing_sentence(
        this_week=[
            {'title': 'Soccer practice', 'date': TODAY},
            {'title': 'Theme Day: Green Out', 'date': TODAY},
        ],
        today_iso=TODAY)
    assert 'Theme Day' in sentence


def test_day_ahead_wrapper_is_not_the_one_thing():
    """Alix 2026-08-21: opener named the newsletter, then a fake confirm.

    Founder: tipping is the important action. The tip half of the
    confused row survives; the confirm-in-session half does not.
    """
    friday = '2026-08-21'
    sentence = dw.one_thing_sentence(
        actions=[
            {'task': 'Camp Ramapo: Last Day of Summer Session',
             'deadline': None},
            {'task': 'Confirm Camp Ramapo is in session today and tip camp staff',
             'deadline': None},
        ],
        this_week=[{
            'title': 'Your Day Ahead 08/21/2026',
            'date': friday,
            'child': 'Jack, Lucie',
        }],
        today_iso=friday)
    assert sentence == 'One thing today: Tip camp staff.'
    assert 'Day Ahead' not in sentence
    assert 'in session' not in sentence
    _assert_not_lame(sentence)


def test_alix_real_friday_rows_pick_the_tip():
    """The actual rows from her 2026-08-21 letter (via Gmail replay).

    The last-day event leads the Today card, but the ONE THING is the
    urgent tip to-do (founder: 'tipping is actually an important
    action'). The confirm half of that row is dropped as the letter
    arguing with itself.
    """
    friday = '2026-08-21'
    sentence = dw.one_thing_sentence(
        actions=[{
            'task': 'Confirm Camp Ramapo is in session today and tip camp staff',
            'deadline': None,
            'urgency': 'high',
        }],
        this_week=[
            {'title': 'Camp Ramapo: Last Day of Summer Session',
             'date': friday, 'child': 'Jack'},
            {'title': 'Camp Ramapo: Last Day of Summer Session',
             'date': friday, 'child': 'Lucie'},
        ],
        today_iso=friday)
    assert sentence == 'One thing today: Tip camp staff.'


def test_green_out_morning_still_says_wear_green():
    """Thu Aug 20: the theme day (prep) beats urgent undated admin."""
    thursday = '2026-08-20'
    sentence = dw.one_thing_sentence(
        actions=[{
            'task': "Upload Jack's OTC Medication Form to Magnus Health",
            'deadline': None,
            'urgency': 'high',
        }],
        this_week=[{'title': 'Camp Ramapo: Green Out Theme Day',
                    'date': thursday, 'child': 'Jack'}],
        today_iso=thursday)
    assert 'Green Out' in sentence
    assert sentence.startswith('One thing today:')


def test_salvage_keeps_the_tip_and_drops_the_confirm():
    assert dw.salvage_confused_title(
        'Confirm Camp Ramapo is in session today and tip camp staff'
    ) == 'Tip camp staff'
    assert dw.salvage_confused_title(
        'Final day of summer camp, confirm whether camp is in session '
        'today given conflicting'
    ) == 'Final day of summer camp'
    # A row that is ALL confusion is skipped, not invented around.
    assert dw.salvage_confused_title(
        'Confirm whether camp is in session today given conflicting') == ''
    # A normal confirm is untouched.
    assert dw.salvage_confused_title(
        'Confirm pickup time') == 'Confirm pickup time'


def test_all_confused_row_is_skipped():
    friday = '2026-08-21'
    assert dw.one_thing_sentence(
        actions=[{
            'task': 'Confirm Camp Ramapo is in session today',
            'deadline': None,
        }],
        this_week=[{'title': 'Your Day Ahead 08/21/2026', 'date': friday}],
        today_iso=friday) is None


def test_nested_last_day_under_day_ahead_still_wins():
    friday = '2026-08-21'
    sentence = dw.one_thing_sentence(
        actions=[],
        this_week=[{
            'title': 'Your Day Ahead 08/21/2026',
            'date': friday,
            '_attached_actions': [{
                'task': 'Camp Ramapo: Last Day of Summer Session',
            }],
        }],
        today_iso=friday)
    assert 'Last Day of Summer Session' in sentence
    assert 'Day Ahead' not in sentence


def test_soccer_today_beats_an_undated_errand():
    sentence = dw.one_thing_sentence(
        actions=[{'task': 'Buy sunscreen', 'deadline': None}],
        this_week=[{'title': 'Soccer practice', 'date': TODAY}],
        today_iso=TODAY)
    assert 'Soccer practice' in sentence
    assert 'sunscreen' not in sentence


def test_action_date_field_counts_as_today():
    sentence = dw.one_thing_sentence(
        actions=[{'task': 'Sign the field-trip form', 'date': TODAY}],
        this_week=[{'title': 'Your Day Ahead 08/15/2026', 'date': TODAY}],
        today_iso=TODAY)
    assert 'field-trip form' in sentence
    assert 'Day Ahead' not in sentence


def test_broken_titles_never_reach_the_sentence():
    """'Sounds silly' guard. A row that trails off mid-thought is
    skipped; the picker moves to the next clean row; nothing clean
    left = no sentence at all (the line would rather say nothing)."""
    broken = [
        'Sign the form before',
        'Pick up the',
        'Reply to Vivi and',
        'RSVP (details',
        'Ok',
    ]
    for t in broken:
        assert dw.reads_clean(t) is False, t
        assert dw.one_thing_sentence(
            actions=[{'task': t, 'deadline': TODAY, 'urgency': 'high'}],
            today_iso=TODAY) is None, t
    # The real Friday fragment dies in the confused filter instead.
    assert dw.one_thing_sentence(
        actions=[{'task': 'Final day of summer camp given conflicting',
                  'deadline': TODAY, 'urgency': 'high'}],
        today_iso=TODAY) is None
    assert dw.reads_clean('Tip camp staff') is True
    assert dw.reads_clean("Sign Lucie's field-trip form") is True
    assert dw.reads_clean('Soccer') is True
    # Broken row is skipped, clean row wins.
    sentence = dw.one_thing_sentence(
        actions=[
            {'task': 'Final day of summer camp given conflicting',
             'deadline': TODAY, 'urgency': 'high'},
            {'task': "Sign Lucie's field-trip form", 'deadline': TODAY},
        ],
        today_iso=TODAY)
    assert sentence == "One thing today: Sign Lucie's field-trip form."


def test_clearly_unimportant_never_beats_a_real_action():
    """Founder 2026-08-21: never crown something clearly unimportant.

    Money / health / overdue beats generic firm actions beats
    everything; ambient rows (monitor, playdates) come last even
    when the model marked them urgent.
    """
    sentence = dw.one_thing_sentence(
        actions=[
            {'task': "Monitor Lucie's waitlist status for NYC Elite "
                     'Gymnastics Shining Starz',
             'deadline': None, 'urgency': 'high'},
            {'task': 'Schedule playdate or phone chat with Shana Feibus',
             'deadline': None, 'urgency': 'high'},
            {'task': "Upload Lucie's immunization records to Magnus Health",
             'deadline': None, 'urgency': 'high'},
        ],
        today_iso=TODAY)
    assert 'immunization' in sentence
    assert 'playdate' not in sentence.lower()
    assert 'waitlist' not in sentence.lower()


def test_ambient_row_never_beats_a_today_event():
    """An urgent-marked 'monitor' row must not eclipse Family Funday."""
    sentence = dw.one_thing_sentence(
        actions=[{'task': "Monitor Lucie's waitlist status",
                  'deadline': None, 'urgency': 'high'}],
        this_week=[{'title': "Family Funday at Dan & Neha's", 'date': TODAY}],
        today_iso=TODAY)
    assert 'Family Funday' in sentence


def test_importance_tiers():
    assert dw.importance_tier('Pay the camp balance due Friday') == 0
    assert dw.importance_tier("Upload Lucie's immunization records") == 0
    assert dw.importance_tier('Submit overdue ECFS forms') == 0
    assert dw.importance_tier('Tip camp staff') == 0
    assert dw.importance_tier('RSVP to ECFS Welcome Picnic') == 1
    assert dw.importance_tier('Sign the field-trip form') == 1
    assert dw.importance_tier('New backpack ideas for fall') == 2
    assert dw.importance_tier("Monitor Lucie's waitlist status") == 3
    assert dw.importance_tier('Schedule playdate with Shana') == 3


def test_six_real_households_pick_sensibly():
    """Golden corpus: six friendlies' real letters (founder's Gmail,
    Aug 14-16). Every pick must be the defensible one thing, and a
    today sentence never carries the row's own 'tomorrow' tail."""
    from tests.corpus_one_thing_week import HOUSEHOLDS
    expected = {
        'jordan': 'View Central Synagogue High Holy Day household tickets',
        'becky': "Confirm Millie's health form on file is current at SMNS",
        'lauren': 'Complete Wildwood Minimates Intake Form on CommunityPass',
        'meg': "Complete Eddie's ECFS annual physical form in Magnus Health",
        'frances': 'Pick up auction winnings in Florence, MA',
        'betty': "Cancel Mary's KSD spot before August 15 if needed",
    }
    for name, hh in HOUSEHOLDS.items():
        sentence = dw.one_thing_sentence(
            actions=hh['actions'], this_week=hh['events'],
            today_iso=hh['today'])
        assert sentence == f'One thing today: {expected[name]}.', (
            name, sentence)
        low = sentence.lower()
        assert 'tomorrow' not in low.replace('one thing tomorrow', ''), name
        _assert_not_lame(sentence)


def test_today_sentence_drops_the_rows_tomorrow_tail():
    assert dw.strip_relative_day_tail(
        'Pick up auction winnings in Florence, MA tomorrow (2-5 PM) or '
        'Monday (10 AM-12 PM)') == 'Pick up auction winnings in Florence, MA'
    assert dw.strip_relative_day_tail(
        "Submit Millie's SMNS required paperwork tomorrow"
    ) == "Submit Millie's SMNS required paperwork"
    assert dw.strip_relative_day_tail(
        'Tip camp staff') == 'Tip camp staff'


def test_shell_title_helper():
    assert dw.is_shell_title('Your Day Ahead 08/21/2026') is True
    assert dw.is_shell_title('Day Ahead') is True
    assert dw.is_shell_title('08/21/2026') is True
    assert dw.is_shell_title('Camp Ramapo: Last Day of Summer Session') is False
    assert dw.is_shell_title("Sign Lucie's field-trip form") is False


def test_title_cut_looks_cut():
    long_title = 'Complete the very long annual health enrollment packet ' * 3
    out = dw.shorten_title(long_title, cap=40)
    assert out.endswith('...')
    assert len(out) <= 44
    assert dw.shorten_title('Sign the form', cap=40) == 'Sign the form'


def test_receipt_busy_and_quiet_and_zero():
    assert dw.receipt_sentence(47, 4) == 'We read 47 emails. 4 need you.'
    assert dw.receipt_sentence(1, 1) == 'We read 1 email. 1 needs you.'
    assert dw.receipt_sentence(12, 0) == 'We read 12 emails.'
    assert dw.receipt_sentence(0, 4) is None
    assert dw.receipt_sentence(None, 4) is None


def _sender(tmp, email=FOUNDER, oneshot=True):
    db = Database(db_path=os.path.join(tmp, 'worth.db'))
    uid = db.create_user(email, 'g-worth', 'Alix')
    s = DigestSender(gmail_client=MagicMock(), base_url='https://dailynest.io',
                     database=db, user_id=uid)
    oneshot_format.stamp_live_format(s)
    s._cached_user_email = email
    if oneshot:
        s._oneshot_read_only = True
    try:
        from zoneinfo import ZoneInfo
        s._v2_local_now_cache = datetime(2026, 8, 15, 7, 0,
                                         tzinfo=ZoneInfo('America/New_York'))
    except Exception:
        s._v2_local_now_cache = datetime(2026, 8, 15, 7, 0)
    return s, db, uid


def test_static_2_0_narrative_stays_empty_when_flag_off(tmp_path):
    s, _, _ = _sender(tmp_path)
    html = s._v2_narrative_html(
        {'summary': 'Today looks like a quiet one.'},
        [], [BETTY_CANCEL], [], [])
    assert html == ''


def test_one_thing_renders_under_static_hero(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    s, _, _ = _sender(tmp_path)
    html = s._v2_narrative_html(
        {'summary': 'Today looks like a quiet one. Enjoy the downtime!'},
        [], [BETTY_CANCEL], [], [])
    text = _strip(html)
    assert text.startswith('One thing today:')
    assert 'Cancel KSD' in text
    assert 'quiet' not in text.lower()
    assert 'Fraunces' in html


def test_one_thing_does_not_render_for_a_stranger(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    s, _, _ = _sender(tmp_path, email=STRANGER)
    html = s._v2_narrative_html(
        {'summary': ''}, [], [BETTY_CANCEL], [], [])
    assert html == ''


def test_one_thing_does_not_render_on_1_0(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    s, _, _ = _sender(tmp_path, oneshot=False)
    s._force_static_digest_body = True
    html = s._v2_narrative_html(
        {'summary': ''}, [], [BETTY_CANCEL], [], [])
    assert html == ''


def test_receipt_line_on_a_busy_2_0_letter(tmp_path, monkeypatch):
    monkeypatch.setenv('RECEIPT_LINE_ENABLED', '1')
    s, _, _ = _sender(tmp_path)
    html = s._v2_proof_line_html(47, has_items=True, need_you_count=4)
    assert 'We read 47 emails. 4 need you.' in html


def test_receipt_line_off_busy_day_stays_blank(tmp_path):
    s, _, _ = _sender(tmp_path)
    assert s._v2_proof_line_html(47, has_items=True, need_you_count=4) == ''


def test_full_2_0_letter_flag_off_has_no_new_copy(tmp_path):
    s, _, _ = _sender(tmp_path)
    parsed = {
        'summary': 'Quiet day.',
        'events': [{'title': 'Soccer', 'date': TODAY, 'child': 'Jack'}],
        'action_items': [dict(BETTY_CANCEL)],
        'schedule_changes': [],
        'coming_up': [],
        '_email_count': 47,
    }
    html = s._generate_html_v2(parsed, 47)
    assert 'One thing today' not in html
    assert 'We read 47 emails. ' not in html
    assert 'Your daily briefing' in html


def test_full_2_0_letter_flag_on_has_both(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    monkeypatch.setenv('RECEIPT_LINE_ENABLED', '1')
    s, _, _ = _sender(tmp_path)
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [{'title': 'Soccer', 'date': TODAY, 'child': 'Jack'}],
        'action_items': [dict(BETTY_CANCEL)],
        'schedule_changes': [],
        'coming_up': [],
        '_email_count': 47,
    }
    html = s._generate_html_v2(parsed, 47)
    assert 'One thing today' in html
    assert 'Cancel KSD' in html
    assert 'We read 47 emails. 1 needs you.' in html
    assert 'Your daily briefing' in html
    assert not oneshot_format.format_drift(html)
    # Hero still the fixed 7am line — we did not redesign it.
    assert html.count('Your daily briefing') >= 1
    assert 'enjoy the downtime' not in html.lower()


def test_full_quiet_letter_still_names_the_one_thing(tmp_path, monkeypatch):
    monkeypatch.setenv('ONE_THING_ENABLED', '1')
    s, _, _ = _sender(tmp_path)
    parsed = {
        'summary': 'Today looks like a quiet one. Enjoy the downtime!',
        'events': [{'title': 'Chess lessons begin', 'date': '2026-09-10',
                    'child': 'Jack'}],
        'action_items': [{'task': 'Submit physical', 'deadline': '2026-08-20'}],
        'schedule_changes': [],
        'coming_up': [],
        '_email_count': 12,
    }
    letter = s._generate_html_v2(parsed, 12)
    opener = s._v2_narrative_html(
        parsed, [], parsed['action_items'], parsed['events'], [])
    text = html.unescape(_strip(opener))
    assert text == 'One thing Thursday: Submit physical.'
    _assert_not_lame(text)
    assert 'Nothing needs you' not in letter
