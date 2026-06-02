"""Compact schoolwide block (founder test, gated): a school newsletter's GENERAL
events (same-sender pile, no explicit grade, not an alert) compact into a
'Schoolwide at X' block; grade-specific events + alerts stay as full rows."""
from digest_sender import DigestSender

def _ds(): return DigestSender.__new__(DigestSender)
def _ev(t, snd='Dalton Communications Office <x@dalton.org>', d='2026-06-07'):
    return {'title': t, 'source_sender': snd, 'date': d, 'child': 'Benny'}

BULK = {'dalton communications office <x@dalton.org>'}

def test_partition_general_vs_specific():
    evs = [_ev('Tech Working Group conversation on AI'), _ev('Asian Night Market'),
           _ev('Annual Fund Gift Deadline'), _ev('Clean Out Gym Lockers'),
           _ev('Lost & Found Display ends'), _ev('Pop Up Concert sign-up'),
           _ev('1st Grade Half-day Dismissal'),       # grade -> full row
           _ev('School Closure - Snow Day')]          # alert -> full row
    sw, reg = _ds()._v2_partition_schoolwide(evs, BULK)
    assert len(sw) == 6 and len(reg) == 2
    assert any('1st Grade' in e['title'] for e in reg)
    assert any('Closure' in e['title'] for e in reg)

def test_not_in_bulk_stays_full():
    evs = [_ev('Tech Working Group', snd='Random Sender <a@b.com>')]
    sw, reg = _ds()._v2_partition_schoolwide(evs, BULK)  # sender not in bulk
    assert sw == [] and len(reg) == 1

def test_render_has_header_and_time():
    html = _ds()._v2_render_schoolwide_block([
        _ev('Asian Night Market', d='2026-06-07 17:30'),
        _ev('Annual Fund Gift Deadline')])
    assert 'Schoolwide at Dalton' in html and '5:30pm' in html

def test_school_short_labels():
    ds = _ds()
    assert ds._v2_school_short('Dalton Communications Office') == 'Dalton'
    assert ds._v2_school_short('Joe McCauley at ECFS') == 'ECFS'

def test_empty_safe():
    assert _ds()._v2_render_schoolwide_block([]) == ''
