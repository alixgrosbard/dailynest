"""Frozen checklist for Grok 2.0 quality. No live model. No self-grade."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_xai_compare as cmp


def _keep_parsed():
    return {
        'events': [
            {'title': 'New York Empire Baseball: Fall After School Practice',
             'date': '2026-09-02 15:30', 'child': 'Jack'},
            {'title': 'ECFS Welcome Picnic',
             'date': '2026-09-08', 'child': 'Lucie'},
            {'title': 'Pre-K Orientation for Parents',
             'date': '2026-09-09 09:00', 'child': 'Lucie'},
            {'title': 'ECFS First Day of School',
             'date': '2026-09-10 08:45', 'child': 'Jack'},
            {'title': 'ECFS Chess: first lesson',
             'date': '2026-09-10', 'child': 'Jack'},
        ],
        'action_items': [
            {'task': "Upload Jack's OTC Medication Form to Magnus Health",
             'child': 'Jack', 'deadline': None},
            {'task': "Upload Lucie's immunization records in Magnus Health",
             'child': 'Lucie', 'deadline': None},
            {'task': 'RSVP to ECFS Welcome Picnic',
             'child': 'Lucie', 'deadline': '2026-09-08'},
            {'task': 'Register Jack for Soccer Stars fall league',
             'child': 'Jack', 'deadline': None},
            {'task': 'Sign the ECFS Handbook Attestation',
             'child': 'Family', 'deadline': None},
        ],
    }


def test_empire_title_without_after_school_counts():
    parsed = _keep_parsed()
    for e in parsed['events']:
        if 'baseball' in e['title'].lower():
            e['title'] = 'NY Empire Baseball: first fall practice'
    out = cmp.score_keep(parsed)
    assert out['pass'] is True
    assert out['missed'] == []
    parsed = _keep_parsed()
    for e in parsed['events']:
        if 'first day' in e['title'].lower():
            e['title'] = 'ECFS: first day of 1st grade'
    out = cmp.score_keep(parsed)
    assert out['pass'] is True
    assert out['missed'] == []


def test_keep_pack_passes_on_gold_shape():
    out = cmp.score_keep(_keep_parsed())
    assert out['pass'] is True
    assert out['missed'] == []
    assert out['kept'] == out['cardinal'] == 10


def test_missing_picnic_fails():
    parsed = _keep_parsed()
    parsed['events'] = [e for e in parsed['events']
                        if 'picnic' not in e['title'].lower()]
    out = cmp.score_keep(parsed)
    assert out['pass'] is False
    assert any('picnic' in m['needles'] for m in out['missed'])


def test_wrong_kid_on_baseball_fails():
    parsed = _keep_parsed()
    for e in parsed['events']:
        if 'baseball' in e['title'].lower():
            e['child'] = 'Lucie'
    out = cmp.score_keep(parsed)
    assert out['pass'] is False
    assert any(m['child'] == 'Jack' and 'baseball' in m['needles']
               for m in out['missed'])


def test_junk_needles_fail():
    parsed = _keep_parsed()
    parsed['events'].append({
        'title': 'Gabriel Iglesias extra dates',
        'date': '2026-09-20', 'child': 'Family',
    })
    out = cmp.score_junk(parsed)
    assert out['pass'] is False
    assert any(h['needle'] == 'gabriel iglesias' for h in out['hits'])


def test_civic_junk_fails():
    parsed = _keep_parsed()
    parsed['action_items'].append({
        'task': 'Submit City Council candidate nomination paperwork',
        'child': 'Family',
    })
    out = cmp.score_junk(parsed)
    assert out['pass'] is False


def test_berkeley_faq_fails():
    parsed = _keep_parsed()
    parsed['events'].append({
        'title': 'Ensure each add-on activity is only selected once',
        'date': '2026-09-30', 'child': 'Family',
    })
    out = cmp.score_junk(parsed)
    assert out['pass'] is False


def test_clean_keep_has_no_junk():
    assert cmp.score_junk(_keep_parsed())['pass'] is True


def test_crash_fails_builds():
    out = cmp.score_builds({'error': 'This organization has been disabled.'})
    assert out['pass'] is False


def test_summarize_requires_keep_and_no_junk():
    parsed = _keep_parsed()
    assert cmp.summarize_run(parsed)['pass'] is True
    parsed['events'].append({
        'title': 'Gabriel Iglesias extra dates', 'child': 'Family'})
    assert cmp.summarize_run(parsed)['pass'] is False


def test_keep_emails_cover_cardinal_facts():
    blob = ' '.join(
        (e['sender'] + ' ' + e['subject'] + ' ' + e['body']).lower()
        for e in cmp.KEEP_EMAILS)
    assert 'september 2' in blob and 'baseball' in blob
    assert 'picnic' in blob and 'september 8' in blob
    assert 'orientation' in blob and 'september 9' in blob
    assert 'first day' in blob and 'september 10' in blob
    assert 'otc' in blob and 'magnus' in blob
    assert 'immunization' in blob
    assert 'soccer stars' in blob
    assert 'chess' in blob
    assert 'handbook' in blob


def test_jordan_gold_shape_passes():
    parsed = {
        'events': [
            {'title': 'PS 267 first day of 1st grade',
             'date': '2026-09-10', 'child': 'Mason'},
            {'title': 'Imagine Swimming: fall classes begin',
             'date': '2026-09-08', 'child': 'Julian'},
        ],
        'action_items': [
            {'task': "RSVP to Oliver's Bar Mitzvah",
             'child': 'Mason', 'deadline': None},
        ],
    }
    keep = cmp.score_keep(parsed, cardinal=cmp.JORDAN_CARDINAL)
    junk = cmp.score_junk(parsed, needles=cmp.JORDAN_JUNK_NEEDLES)
    assert keep['pass'] is True
    assert junk['pass'] is True
    blob = ' '.join(
        (e['sender'] + ' ' + e['subject'] + ' ' + e['body']).lower()
        for e in cmp.JORDAN_KEEP_EMAILS)
    assert 'mason' in blob and 'first day' in blob and 'september 10' in blob
    assert 'julian' in blob and 'swim' in blob and 'september 8' in blob
    assert 'mitzvah' in blob and 'rsvp' in blob
    junk = ' '.join(
        (e['subject'] + ' ' + e['body']).lower()
        for e in cmp.JORDAN_JUNK_EMAILS)
    assert 'david geffen' in junk
    assert 'naming ceremony' in junk
    assert 'silverstone' in junk


def test_junk_emails_contain_traps():
    blob = ' '.join(
        (e['subject'] + ' ' + e['body']).lower()
        for e in cmp.JUNK_EMAILS)
    assert 'city council' in blob
    assert 'gabriel iglesias' in blob
    assert 'ensure each add-on' in blob
