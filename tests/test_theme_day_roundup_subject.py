"""If a round-up row DID lose its date, Theme Day cannot still lead.

Thursday 2026-08-27 letter (Resend df73786c, HTML): subject "Lucie has
Theme Day today", opener "One thing today: Ramapo Country Day Camp:
Theme Day.", Today row the same. The round-up guard does not undate a
row the CC email named (see test_roundup_source). This file pins the
OTHER half of the rec: IF the date is gone, the subject and the one
thing cannot still claim today. The first-day-today guard does not
cover "Theme Day today".
"""
import datetime as _dt

import digest_worth as dw
import oneshot_digest
import subject_voice as sv


NOW = _dt.datetime(2026, 8, 27, 7, 9)
TODAY = '2026-08-27'
KIDS = ['Jack', 'Lucie']
THEME = 'Ramapo Country Day Camp: Theme Day'
BBALL = 'Future Stars Basketball Camp'


def _cand(text, date, child=''):
    return {
        'kind': 'event',
        'text': text,
        'title': text,
        'child_name': child,
        'child': child,
        'date': date,
        'item_type': '',
    }


def test_dated_theme_day_is_what_stole_the_subject():
    s = sv.compose_subject_voice(
        [_cand(THEME, TODAY, 'Lucie'), _cand(BBALL, TODAY, 'Jack')],
        KIDS, NOW)
    assert s == 'Lucie has Theme Day today'


def test_undated_theme_day_cannot_lead_the_moments_subject():
    s = sv.compose_subject_voice(
        [_cand(THEME, None, 'Lucie'), _cand(BBALL, TODAY, 'Jack')],
        KIDS, NOW)
    assert s is None or 'theme day' not in (s or '').lower()
    assert sv.compose_subject_voice(
        [_cand(THEME, None, 'Lucie')], KIDS, NOW) is None
    assert sv._rel_of(None, NOW.date()) is None
    assert sv._rel_of('', NOW.date()) is None


def test_theme_day_today_is_not_a_first_day_today_claim():
    """The existing today-claim guard is first-day, not theme-day.
    It would not have rewritten this morning's subject on its own."""
    assert sv.looks_like_first_day_today_claim(
        'Lucie has Theme Day today') is False
    assert sv.should_use_neutral_subject(
        'Lucie has Theme Day today',
        _cand(THEME, TODAY, 'Lucie')) is False


def test_undated_theme_day_is_not_the_one_thing_today():
    dated = dw.one_thing_sentence(
        actions=[],
        this_week=[{'title': THEME, 'date': TODAY, 'child': 'Lucie'},
                   {'title': BBALL, 'date': TODAY, 'child': 'Jack'}],
        today_iso=TODAY)
    assert dated == f'One thing today: {THEME}.'

    after = dw.one_thing_sentence(
        actions=[],
        this_week=[{'title': THEME, 'date': None, 'child': 'Lucie'},
                   {'title': BBALL, 'date': TODAY, 'child': 'Jack'}],
        today_iso=TODAY)
    assert after == f'One thing today: {BBALL}.'
    assert 'theme day' not in after.lower()


def test_apply_undate_then_one_thing_drops_today_theme():
    parsed = {
        'events': [
            {'title': THEME, 'date': TODAY, 'child': 'Lucie'},
            {'title': BBALL, 'date': TODAY, 'child': 'Jack'},
        ],
        'action_items': [],
    }
    oneshot_digest.apply_check_actions(parsed, [{
        'kind': 'event', 'idx': 0, 'title': THEME,
        'action': 'undate', 'cls': 'roundup_source_not_evidence',
    }])
    assert parsed['events'][0].get('date') in (None, '')
    assert parsed['events'][1]['date'] == TODAY
    sentence = dw.one_thing_sentence(
        actions=[], this_week=parsed['events'], today_iso=TODAY)
    assert sentence == f'One thing today: {BBALL}.'
