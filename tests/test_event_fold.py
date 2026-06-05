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
    assert survivor['description'] == 'Camp starts Monday June 29.'  # base desc kept
    lines = survivor['_folded_lines']
    assert any('Camp bus 13 pick-up 8:00 AM' in l for l in lines)   # bus folded in
    assert any('Bring: 2 bathing suits' in l for l in lines)        # packing folded in


def test_fold_is_dedup_aware():
    # A facet already present in the base description is NOT folded again.
    rows = [
        _e('Ramapo Country Day Camp', child='Family', sender=RAMAPO,
           desc='Camp starts June 29. Camp bus 13 pick-up 8:00 AM.'),
        _e('Camp bus 13 pick-up 8:00 AM', child='Jack', sender=RAMAPO),
    ]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['_folded_lines'] == []   # already in base description


def test_single_row_group_description_unchanged():
    rows = [_e('Ramapo Country Day Camp', sender=RAMAPO, desc='Camp starts June 29.')]
    survivor = select_survivor(group_events(rows)[0])
    assert survivor['description'] == 'Camp starts June 29.'


def test_survivor_exposes_folded_lines_for_render():
    # The folded facets (bus / packing) are also exposed as a discrete list so the
    # renderer can show them as a VISIBLE sub-line -- the description's extra lines
    # aren't rendered (the subtitle shows one sentence), so they'd otherwise vanish.
    rows = [
        _e('Ramapo Country Day Camp', child='Family', sender=RAMAPO,
           desc='Camp starts Monday June 29.'),
        _e('Camp bus 13 pick-up 8:00 AM @ 79th & Columbus', child='Jack', sender=RAMAPO),
        _e('Bring: 2 bathing suits, 2 towels, sunscreen', child='Family', sender=RAMAPO),
    ]
    survivor = select_survivor(group_events(rows)[0])
    lines = survivor.get('_folded_lines') or []
    assert any('bus 13' in l.lower() for l in lines)
    assert any('bring' in l.lower() for l in lines)


def test_single_row_has_no_folded_lines():
    rows = [_e('Ramapo Country Day Camp', sender=RAMAPO, desc='Camp starts June 29.')]
    survivor = select_survivor(group_events(rows)[0])
    assert (survivor.get('_folded_lines') or []) == []
