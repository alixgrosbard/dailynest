"""FIX 2b — subject_voice camp_prep template.

Allison's cohort/fleet day was >=2 camp prep to-dos, which used to fall through
to the mechanical lever (and leak 'rain jacket' into the subject). subject_voice
now headlines the DAY as camp prep, never itemizing gear:
  - one shared kid -> "{kid}'s camp prep {when}"
  - else           -> "Camp prep {when}: {n} things to pack"
"""
import datetime

import subject_voice as sv

NOW = datetime.datetime(2026, 7, 6, 7, 0)   # today = 2026-07-06


def _c(text, kind='action', child='', itype='', date='2026-07-06'):
    return {'text': text, 'kind': kind, 'child_name': child,
            'item_type': itype, 'date': date}


def _compose(cands):
    return sv.compose_subject_voice(cands, ['Ari', 'Lucie'], NOW)


def test_single_kid_camp_prep_today():
    cands = [_c('Send child to camp wearing a name-labeled rain jacket', child='Ari'),
             _c('Pack 2 towels in a disposable bag', child='Ari'),
             _c('Bring a labeled water bottle', child='Ari')]
    assert _compose(cands) == "Ari's camp prep today"


def test_multi_kid_camp_prep_counts_things():
    cands = [_c('Send child to camp wearing rain jacket', child='Ari'),
             _c('Pack 2 towels for camp', child='Lucie')]
    assert _compose(cands) == 'Camp prep today: 2 things to pack'


def test_never_itemizes_gear_in_subject():
    cands = [_c('Send child to camp wearing a name-labeled rain jacket', child='Ari'),
             _c('Pack 2 towels', child='Ari'),
             _c('Bring a water bottle for camp', child='Ari')]
    subj = _compose(cands)
    for gear in ('rain jacket', 'towel', 'water bottle', 'wearing'):
        assert gear not in subj.lower()


def test_tomorrow_camp_prep():
    cands = [_c('Send child to camp wearing rain jacket', child='Ari', date='2026-07-07'),
             _c('Pack towel for camp', child='Ari', date='2026-07-07')]
    assert _compose(cands) == "Ari's camp prep tomorrow"


def test_generic_prep_without_camp_falls_through():
    # No 'camp' anywhere -> not labeled camp prep (returns None -> mechanical).
    cands = [_c('Pack a lunch', child='Ari'), _c('Bring a jacket', child='Ari')]
    assert _compose(cands) is None


def test_single_prep_item_not_enough():
    assert _compose([_c('Pack towel for camp', child='Ari')]) is None


def test_real_today_event_still_leads():
    cands = [_c('Favorite Team Day', kind='event', itype='theme_day', child='Ari'),
             _c('Pack towel for camp', child='Ari'),
             _c('Bring water bottle for camp', child='Ari')]
    assert _compose(cands) == 'Ari has Favorite Team Day today'


def test_no_bang_or_emdash():
    cands = [_c('Send child to camp wearing rain jacket', child='Ari'),
             _c('Pack 2 towels for camp', child='Lucie')]
    s = _compose(cands)
    assert '!' not in s and '—' not in s and '--' not in s
