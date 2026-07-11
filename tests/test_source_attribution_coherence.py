"""CLASS 7 (2026-07-10, nehaleelaruch spot-check): source-scoped attribution
coherence.

Anchor: ONE 'Sunflowers and Poppies Week 3 News Letter' email produced 'Send a
labeled sunscreen bottle to camp for Lyla' (resolved -> Lyla) AND 'Week 3 Nerf
Battle' (Unknown) AND 'Week 3 Late Night' (Unknown). The unresolved rows are the
same camp group's content and belong to Lyla. When exactly ONE registered kid is
resolved across a source, its Unknown/Family rows adopt that kid.

Flag SOURCE_ATTRIBUTION_COHERENCE, default OFF; the helper is pure/deterministic
(caller owns the flag), so these tests drive it directly.
"""
from attribution_rules import apply_source_attribution_coherence

KIDS = [{'name': 'Bodie'}, {'name': 'Lyla'}]  # roster order


def test_scc_anchor_unknown_rows_adopt_lyla():
    pd = {'events': [
        {'title': 'Send a labeled sunscreen bottle to camp for Lyla',
         'child_name': 'Lyla', 'gmail_id': 'S1'},
        {'title': 'Week 3 Nerf Battle', 'child_name': 'Unknown', 'gmail_id': 'S1'},
        {'title': 'Week 3 Late Night', 'child_name': 'Unknown', 'gmail_id': 'S1'},
    ]}
    n = apply_source_attribution_coherence(
        pd, KIDS, source_lookup={'S1': {'subject': 'Sunflowers and Poppies Week 3',
                                        'body': 'sunscreen for Lyla'}})
    assert n == 2
    assert [e['child_name'] for e in pd['events']] == ['Lyla', 'Lyla', 'Lyla']


def test_two_kid_source_left_alone():
    # A source that resolves TWO kids legitimately splits -> no adoption.
    pd = {'events': [
        {'title': 'Bodie pickup', 'child_name': 'Bodie', 'gmail_id': 'S2'},
        {'title': 'Lyla pickup', 'child_name': 'Lyla', 'gmail_id': 'S2'},
        {'title': 'Group photo', 'child_name': 'Unknown', 'gmail_id': 'S2'},
    ]}
    n = apply_source_attribution_coherence(pd, KIDS,
                                           source_lookup={'S2': {'subject': '', 'body': ''}})
    assert n == 0
    assert pd['events'][2]['child_name'] == 'Unknown'


def test_all_families_row_stays_family():
    pd = {'events': [
        {'title': 'Send sunscreen for Lyla', 'child_name': 'Lyla', 'gmail_id': 'S3'},
        {'title': 'Picnic for all families', 'child_name': 'Family', 'gmail_id': 'S3'},
    ]}
    n = apply_source_attribution_coherence(pd, KIDS,
                                           source_lookup={'S3': {'subject': '', 'body': ''}})
    assert n == 0
    assert pd['events'][1]['child_name'] == 'Family'


def test_all_campers_language_stays_family():
    pd = {'events': [
        {'title': 'Sunscreen for Lyla', 'child_name': 'Lyla', 'gmail_id': 'S3b'},
        {'title': 'Reminder for all campers to bring water', 'child_name': 'Unknown',
         'gmail_id': 'S3b'},
    ]}
    n = apply_source_attribution_coherence(pd, KIDS,
                                           source_lookup={'S3b': {'subject': '', 'body': ''}})
    assert n == 0
    assert pd['events'][1]['child_name'] == 'Unknown'


def test_row_naming_other_kid_keeps_own_signal():
    # An Unknown row whose OWN text names Bodie must not adopt Lyla.
    pd = {'events': [
        {'title': 'Sunscreen for Lyla', 'child_name': 'Lyla', 'gmail_id': 'S4'},
        {'title': 'Bodie special day', 'child_name': 'Unknown', 'gmail_id': 'S4'},
    ]}
    n = apply_source_attribution_coherence(pd, KIDS,
                                           source_lookup={'S4': {'subject': '', 'body': ''}})
    # Bodie in the row's own text -> that's a second resolved kid, so the source
    # resolves TWO kids -> the whole source is left alone.
    assert n == 0
    assert pd['events'][1]['child_name'] == 'Unknown'


def test_single_resolved_via_source_text_only():
    # No row is tagged, but the shared source names exactly one kid -> the rows
    # adopt it.
    pd = {'events': [
        {'title': 'Week 3 Nerf Battle', 'child_name': 'Unknown', 'gmail_id': 'S5'},
        {'title': 'Week 3 Late Night', 'child_name': 'Unknown', 'gmail_id': 'S5'},
    ]}
    n = apply_source_attribution_coherence(
        pd, KIDS, source_lookup={'S5': {'subject': "Lyla's group news", 'body': 'x'}})
    assert n == 2
    assert all(e['child_name'] == 'Lyla' for e in pd['events'])


def test_cross_source_not_pooled():
    # Two DIFFERENT source emails: Lyla in S6 must not adopt onto an S7 Unknown.
    pd = {'events': [
        {'title': 'Sunscreen for Lyla', 'child_name': 'Lyla', 'gmail_id': 'S6'},
        {'title': 'Some event', 'child_name': 'Unknown', 'gmail_id': 'S7'},
    ]}
    n = apply_source_attribution_coherence(
        pd, KIDS, source_lookup={'S6': {'subject': '', 'body': ''},
                                 'S7': {'subject': '', 'body': ''}})
    assert n == 0
    assert pd['events'][1]['child_name'] == 'Unknown'


def test_single_kid_household_noop():
    pd = {'events': [
        {'title': 'Sunscreen for Lyla', 'child_name': 'Lyla', 'gmail_id': 'S8'},
        {'title': 'Nerf Battle', 'child_name': 'Unknown', 'gmail_id': 'S8'},
    ]}
    n = apply_source_attribution_coherence(pd, [{'name': 'Lyla'}],
                                           source_lookup={'S8': {'subject': '', 'body': ''}})
    assert n == 0


def test_fail_open():
    assert apply_source_attribution_coherence({'events': [None]}, KIDS, {}) == 0
    assert apply_source_attribution_coherence({}, KIDS, {}) == 0


def test_flag_default_off():
    from claude_parser import _source_attribution_coherence_enabled
    import os
    os.environ.pop('SOURCE_ATTRIBUTION_COHERENCE', None)
    assert _source_attribution_coherence_enabled() is False


def test_flag_on(monkeypatch):
    from claude_parser import _source_attribution_coherence_enabled
    monkeypatch.setenv('SOURCE_ATTRIBUTION_COHERENCE', '1')
    assert _source_attribution_coherence_enabled() is True
