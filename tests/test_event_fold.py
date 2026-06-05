"""Event consolidation (2026-06-05). Step 3: fold facets into the survivor.

The bus row + packing 'Bring' rows of a group are not dropped -- their content is
folded INTO the survivor's description as sub-lines, so the one rich row carries
everything. Folding is dedup-aware (a facet already present in the survivor
description is not repeated) and order-stable.
"""
from event_consolidation import select_survivor, group_events


def _e(title, child='Family', date='2026-06-29', sender='', desc='',
       act='', created='2026-06-04 00:00:00'):
    return {'title': title, 'child': child, 'child_name': child,
            'start_time': date, 'sender': sender, 'description': desc,
            'activity_type': act, 'created_at': created}


RAMAPO = 'info@ramapo.campminder.com'


def test_bus_and_packing_fold_into_survivor():
    rows = [
        _e('Ramapo Country Day Camp', child='Family', sender=RAMAPO,
           desc='Camp starts Monday June 29.'),
        _e('Camp bus 13 pick-up 8:00 AM @ 79th & Columbus', child='Jack', sender=RAMAPO),
        _e('Bring: 2 bathing suits, 2 towels, sunscreen', child='Family', sender=RAMAPO),
    ]
    survivor = select_survivor(group_events(rows)[0])
    d = survivor['description']
    assert 'Camp starts Monday June 29.' in d          # base description kept
    assert 'Camp bus 13 pick-up 8:00 AM' in d          # bus folded in
    assert 'Bring: 2 bathing suits' in d               # packing folded in


def test_fold_is_dedup_aware():
    # A facet already present in the base description is NOT repeated.
    rows = [
        _e('Ramapo Country Day Camp', child='Family', sender=RAMAPO,
           desc='Camp starts June 29. Camp bus 13 pick-up 8:00 AM.'),
        _e('Camp bus 13 pick-up 8:00 AM', child='Jack', sender=RAMAPO),
    ]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['description'].count('Camp bus 13 pick-up 8:00 AM') == 1


def test_single_row_group_description_unchanged():
    rows = [_e('Ramapo Country Day Camp', sender=RAMAPO, desc='Camp starts June 29.')]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['description'] == 'Camp starts June 29.'
