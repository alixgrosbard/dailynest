"""_v2_attach_brings_to_events description-aware fallback.

Root cause of the live "Coziest pajamas" + "Pajama Party (Penultimate Day)"
double-row (Alix's 2026-06-02 digest): the bring-attach matched ONLY the event
title and had no singular/plural handling. The bring's words {coziest, pajamas}
share nothing with the title {pajama, party, penultimate, day} -- 'pajamas' !=
'pajama', and 'coziest' lives in the event DESCRIPTION ("send children in their
coziest pajamas"), which the matcher never looked at. So the bring rendered as
its own row next to its event.

The fix adds a conservative description-aware fallback: when the title path
misses, fold the bring if it shares >=2 distinctive (>=4-char, plural-normalized)
words with the event's title+description, same day + same kid. Additive -- the
existing title-overlap path is unchanged, so this can only fold MORE true brings,
never create a wrong merge of two unrelated items.
"""
from digest_sender import DigestSender


def _ds():
    return DigestSender.__new__(DigestSender)


def _ev(title, kid, date, description=''):
    return {'title': title, 'child': kid, 'date': date, 'description': description}


def _bring(item, kid, deadline):
    return {'task': f'Bring: {item}', 'item': item, 'child': kid, 'deadline': deadline}


def test_pajama_bring_folds_via_description():
    """The exact live case: 'Coziest pajamas' must fold into the pajama event."""
    ds = _ds()
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02',
                  'Penultimate day of school pajama party - send children in '
                  'their coziest pajamas')]
    actions = [_bring('Coziest pajamas', 'Lucie', '2026-06-02')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert remaining == [], "bring should be folded, not left as its own row"
    assert out_events[0].get('_attached_brings') == ['Coziest pajamas']


def test_title_path_still_works():
    """Regression: the existing title-overlap fold is unchanged. The bring shares
    >=2 distinctive words with the TITLE (picnic, sheep, meadow), which the
    pre-existing rule already folds -- no description needed."""
    ds = _ds()
    events = [_ev('Pre-K Picnic in Sheep Meadow', 'Family', '2026-06-05')]
    actions = [_bring('Picnic blanket for Sheep Meadow', 'Family', '2026-06-05')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert remaining == []
    assert out_events[0].get('_attached_brings')


def test_unrelated_bring_does_not_fold():
    """Wrong-merge guard: a same-day bring with no shared distinctive word stays."""
    ds = _ds()
    events = [_ev('Field Trip to the Zoo', 'Lucie', '2026-06-02',
                  'We will visit the zoo and see the animals')]
    actions = [_bring('Soccer cleats', 'Lucie', '2026-06-02')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert len(remaining) == 1, "unrelated bring must stay its own row"
    assert not out_events[0].get('_attached_brings')


def test_generic_bring_does_not_fold():
    """A generic 'water/snacks' bring has no distinctive words -> stays its own row."""
    ds = _ds()
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02',
                  'send children in their coziest pajamas')]
    actions = [_bring('Water bottle', 'Lucie', '2026-06-02')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert len(remaining) == 1
    assert not out_events[0].get('_attached_brings')


def test_one_distinctive_word_in_description_not_enough():
    """Bound the fallback: a SINGLE shared distinctive word is not enough to fold."""
    ds = _ds()
    events = [_ev('Spring Concert', 'Lucie', '2026-06-02',
                  'The spring concert will feature the recorder ensemble')]
    # shares only 'concert' (1 distinctive word) -> must NOT fold.
    actions = [_bring('Concert ticket money', 'Lucie', '2026-06-02')]
    remaining, _ = ds._v2_attach_brings_to_events(actions, events)
    assert len(remaining) == 1


def test_different_day_does_not_fold():
    """Same-day gating preserved: a bring on a different day never folds."""
    ds = _ds()
    events = [_ev('Pajama Party (Penultimate Day)', 'Lucie', '2026-06-02',
                  'send children in their coziest pajamas')]
    actions = [_bring('Coziest pajamas', 'Lucie', '2026-06-09')]
    remaining, _ = ds._v2_attach_brings_to_events(actions, events)
    assert len(remaining) == 1


def test_unknown_bring_folds_into_family_event():
    """The parser's can't-tell default changed 'Family' -> 'Unknown'. A bring
    stamped child='Unknown' must still fold into a same-day event the parser
    couldn't attribute (keyed under 'family'), exactly as the old 'Family'
    default did. Without normalizing the sentinel on the bring side, the event
    keys under 'family' but the bring keys under 'unknown', the broadening gate
    never fires, and the bring renders as a duplicate card."""
    ds = _ds()
    events = [_ev('Camp Wildwood Beach Day', 'Family', '2026-07-06',
                  'Wear a swimsuit and bring a towel for beach day')]
    actions = [_bring('Beach towel', 'Unknown', '2026-07-06')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert remaining == [], "Unknown-attributed bring must fold like the old Family default"
    assert out_events[0].get('_attached_brings') == ['Beach towel']


def test_both_bring_folds_into_family_event():
    """Same as above for the 'Both' sentinel — also generic, also normalizes."""
    ds = _ds()
    events = [_ev('Camp Wildwood Beach Day', 'Family', '2026-07-06',
                  'Wear a swimsuit and bring a towel for beach day')]
    actions = [_bring('Beach towel', 'Both', '2026-07-06')]
    remaining, out_events = ds._v2_attach_brings_to_events(actions, events)
    assert remaining == []
    assert out_events[0].get('_attached_brings') == ['Beach towel']
