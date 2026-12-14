"""Frozen checklist for Grok 2.0 quality. No live model. No self-grade."""
import copy
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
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
             'child': 'Lucie', 'deadline': None},
            {'task': 'Register Jack for Soccer Stars fall league',
             'child': 'Jack', 'deadline': None},
            {'task': 'Sign the ECFS Handbook Attestation',
             'child': 'Lucie', 'deadline': None},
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


_ORIGINAL_ROWS = (
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-02',
     'needles': ('empire', 'baseball')},
    {'kind': 'event', 'child': 'Lucie', 'date': '2026-09-08',
     'needles': ('picnic',)},
    {'kind': 'event', 'child': 'Lucie', 'date': '2026-09-09',
     'needles': ('orientation',)},
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-10',
     'needles': ('first day',)},
    {'kind': 'action', 'child': 'Jack', 'date': None,
     'needles': ('otc', 'magnus')},
    {'kind': 'action', 'child': 'Lucie', 'date': None,
     'needles': ('immunization', 'magnus')},
)
_ORIGINAL_TAIL = (
    {'kind': 'action', 'child': 'Jack', 'date': None,
     'needles': ('soccer stars',)},
    {'kind': 'event', 'child': 'Jack', 'date': '2026-09-10',
     'needles': ('chess',)},
)


def _rsvp(parsed):
    return next(a for a in parsed['action_items']
                if 'rsvp' in a['task'].lower())


def _handbook(parsed):
    return next(a for a in parsed['action_items']
                if 'handbook' in a['task'].lower())


# kid and date checks

def test_kid_ok_string_behaviour_unchanged():
    assert cmp._kid_ok({'child': 'Lucie'}, 'Lucie')
    assert cmp._kid_ok({'child': 'lucie'}, 'LUCIE')
    assert cmp._kid_ok({'child': 'Jack & Lucie'}, 'Lucie')
    assert cmp._kid_ok({'child': 'Jack, Lucie'}, 'Jack')
    assert not cmp._kid_ok({'child': 'Jack'}, 'Lucie')
    assert not cmp._kid_ok({'child': ''}, 'Lucie')
    assert cmp._kid_ok({'child': 'Jack'}, '')
    assert cmp._kid_ok({'child': 'Jack'}, None)


def test_kid_ok_tuple_want():
    want = ('Lucie', 'Unknown')
    assert cmp._kid_ok({'child': 'Unknown'}, want)
    assert cmp._kid_ok({'child': 'Lucie'}, want)
    assert cmp._kid_ok({'child': 'Jack & Lucie'}, want)
    assert cmp._kid_ok({'child': 'Jack'}, ['Jack', 'Lucie'])
    assert not cmp._kid_ok({'child': 'Family'}, want)
    assert not cmp._kid_ok({'child': 'Jack'}, want)
    assert not cmp._kid_ok({'child': ''}, want)
    assert cmp._kid_ok({'child': 'Jack'}, ())


def test_date_ok_undated_and_plain():
    dated = {'deadline': '2026-09-08'}
    bare = {'deadline': None}
    assert not cmp._date_ok(dated, None, 'action', undated=True)
    assert cmp._date_ok(bare, None, 'action', undated=True)
    assert not cmp._date_ok({'date': '2026-09-08 09:00'}, None, 'event',
                            undated=True)
    assert cmp._date_ok({'date': ''}, None, 'event', undated=True)
    assert cmp._date_ok(dated, None, 'action')
    assert cmp._date_ok(bare, None, 'action')
    assert cmp._date_ok(dated, '2026-09-08', 'action')
    assert not cmp._date_ok(bare, '2026-09-08', 'action')
    assert cmp._date_ok({'date': '2026-09-08 09:00'}, '2026-09-08', 'event')


# the revised rows and their reasons

def test_old_gold_shape_fails_rsvp_for_the_right_reason():
    parsed = _keep_parsed()
    _rsvp(parsed)['deadline'] = '2026-09-08'
    out = cmp.score_keep(parsed)
    assert [m['needles'] for m in out['missed']] == [('rsvp', 'picnic')]
    assert out['missed'][0]['undated'] is True
    assert out['missed'][0]['why'] == (
        'a to-do has the keywords and the child, but its date is '
        '2026-09-08 and the checklist wants no date')


def test_handbook_child_labels():
    for label in ('Lucie', 'Unknown', 'Jack & Lucie'):
        parsed = _keep_parsed()
        _handbook(parsed)['child'] = label
        assert cmp.score_keep(parsed)['pass'] is True, label
    for label in ('Jack', 'Family'):
        parsed = _keep_parsed()
        _handbook(parsed)['child'] = label
        out = cmp.score_keep(parsed)
        assert [m['needles'] for m in out['missed']] == [('handbook',)]
        why = out['missed'][0]['why']
        assert why == (
            'a to-do has the keywords, but its child is %s and the '
            'checklist wants Lucie or Unknown' % label)
        assert out['missed'][0]['child'] == ('Lucie', 'Unknown')


def test_family_is_not_an_accepted_handbook_label():
    spec = cmp.CARDINAL[9]
    assert 'handbook' in spec['needles']
    assert spec['child'] == ('Lucie', 'Unknown')
    assert 'Family' not in spec['child']
    assert cmp.CARDINAL_REVISIONS[1]['now'] == spec
    parsed = _keep_parsed()
    _handbook(parsed)['child'] = 'Family'
    out = cmp.score_keep(parsed)
    assert out['pass'] is False
    assert [m['needles'] for m in out['missed']] == [('handbook',)]
    assert out['kept'] == 9
    assert out['missed'][0]['why'] == (
        'a to-do has the keywords, but its child is Family and the '
        'checklist wants Lucie or Unknown')


def test_no_rsvp_row_anywhere_names_the_missing_keyword():
    parsed = _keep_parsed()
    parsed['action_items'] = [a for a in parsed['action_items']
                              if 'rsvp' not in a['task'].lower()]
    out = cmp.score_keep(parsed)
    assert len(out['missed']) == 1
    assert out['missed'][0]['why'] == (
        'no row has all the keywords (never seen: rsvp)')


def test_other_kind_hint():
    parsed = _keep_parsed()
    parsed['action_items'] = [a for a in parsed['action_items']
                              if 'handbook' not in a['task'].lower()]
    parsed['events'].append(
        {'title': 'Handbook night', 'date': '2026-09-11', 'child': 'Lucie'})
    out = cmp.score_keep(parsed)
    assert out['missed'][0]['why'] == (
        'no to-do has the keywords, an event does')
    spec = {'kind': 'event', 'child': 'Jack', 'date': None,
            'needles': ('otc', 'magnus')}
    assert cmp.explain_miss(_keep_parsed(), spec) == (
        'no event has the keywords, a to-do does')


def test_family_only_rsvp_names_child_mismatch():
    parsed = _keep_parsed()
    _rsvp(parsed)['child'] = 'Family'
    out = cmp.score_keep(parsed)
    assert len(out['missed']) == 1
    assert out['missed'][0]['why'] == (
        'a to-do has the keywords, but its child is Family and the '
        'checklist wants Lucie')


def test_blank_child_prints_blank():
    parsed = _keep_parsed()
    _rsvp(parsed)['child'] = ''
    why = cmp.score_keep(parsed)['missed'][0]['why']
    assert 'its child is blank' in why


def test_explain_miss_event_date_wording():
    parsed = _keep_parsed()
    for e in parsed['events']:
        if 'picnic' in e['title'].lower():
            e['date'] = ''
    spec = cmp.CARDINAL[1]
    assert cmp.explain_miss(parsed, spec) == (
        'an event has the keywords and the child, but its date is none '
        'and the checklist wants 2026-09-08')


def test_explain_miss_never_leaks_letter_text():
    secret = 'zzqx'
    rows = {
        'events': [
            {'title': secret + ' picnic first day chess empire baseball',
             'description': secret, 'date': '2027-01-01', 'child': 'Sam'},
        ],
        'action_items': [
            {'task': secret + ' rsvp picnic handbook otc magnus soccer '
                     'stars immunization',
             'description': secret, 'deadline': '2027-01-01',
             'child': 'Sam'},
        ],
    }
    for parsed in (rows, {'events': [], 'action_items': []}):
        out = cmp.score_keep(parsed)
        assert out['missed']
        for m in out['missed']:
            assert secret not in m['why']
            assert secret not in cmp.miss_label(m)
    for spec in cmp.CARDINAL:
        assert secret not in cmp.explain_miss(rows, spec)


def test_miss_label_formats():
    base = {'kind': 'action', 'child': 'Family', 'date': None,
            'needles': ('handbook',)}
    assert cmp.miss_label(base) == 'action Family no date [handbook]'
    assert cmp.miss_label(dict(base, why='because')) == (
        'action Family no date [handbook]: because')
    tup = dict(base, child=('Lucie', 'Unknown'))
    assert cmp.miss_label(tup) == (
        'action Lucie/Unknown no date [handbook]')
    dated = dict(base, kind='event', date='2026-09-08',
                 needles=('empire', 'baseball'))
    assert cmp.miss_label(dated) == (
        'event Family 2026-09-08 [empire, baseball]')
    und = dict(base, undated=True, needles=('rsvp', 'picnic'),
               why='x')
    assert cmp.miss_label(und) == (
        'action Family must be undated [rsvp, picnic]: x')
    real = dict(base, why='a to-do has the keywords, but its child is '
                          'Lucie and the checklist wants Family')
    assert cmp.miss_label(real) == (
        'action Family no date [handbook]: a to-do has the keywords, '
        'but its child is Lucie and the checklist wants Family')


def test_report_text_handles_tuple_child_and_why():
    parsed = _keep_parsed()
    _handbook(parsed)['child'] = 'Jack'
    run = cmp.summarize_run(parsed)
    text = cmp.report_text({
        'pass': False, 'ping': {'ok': True},
        'packs': [{'pack': 'p', 'runs': 1, 'pass': False,
                   'results': [dict(run, run=1)]}]})
    assert ('missed action Lucie/Unknown no date [handbook]: '
            'a to-do has the keywords, but its child is Jack and the '
            'checklist wants Lucie or Unknown') in text


def test_summarize_run_exposes_actions_before_cap():
    parsed = _keep_parsed()
    assert cmp.summarize_run(parsed)['n_actions_before_cap'] is None
    parsed['_actions_before_cap'] = 6
    assert cmp.summarize_run(parsed)['n_actions_before_cap'] == 6


# the checklist itself

def test_cardinal_revisions_are_exactly_two_rows():
    assert len(cmp.CARDINAL) == 10
    assert len(cmp.CARDINAL_REVISIONS) == 2
    for rev in cmp.CARDINAL_REVISIONS:
        assert rev['now'] in cmp.CARDINAL
        assert rev['was'] not in cmp.CARDINAL
        assert rev['row'] and rev['why']
    originals = list(_ORIGINAL_ROWS) + [
        cmp.CARDINAL_REVISIONS[0]['was']] + list(_ORIGINAL_TAIL) + [
        cmp.CARDINAL_REVISIONS[1]['was']]
    # Frozen originals in their original positions, ten rows.
    assert len(originals) == 10
    differing = [i for i, (a, b) in enumerate(zip(cmp.CARDINAL, originals))
                 if a != b]
    assert differing == [6, 9]
    assert [cmp.CARDINAL[6], cmp.CARDINAL[9]] == [
        r['now'] for r in cmp.CARDINAL_REVISIONS]
    assert cmp.CARDINAL[:6] == _ORIGINAL_ROWS
    assert cmp.CARDINAL[7:9] == _ORIGINAL_TAIL


def test_revision_originals_are_the_frozen_specs():
    assert cmp.CARDINAL_REVISIONS[0]['was'] == {
        'kind': 'action', 'child': 'Lucie', 'date': '2026-09-08',
        'needles': ('rsvp', 'picnic')}
    assert cmp.CARDINAL_REVISIONS[1]['was'] == {
        'kind': 'action', 'child': 'Family', 'date': None,
        'needles': ('handbook',)}


def test_rsvp_email_states_no_reply_by_date():
    em = next(e for e in cmp.KEEP_EMAILS if 'picnic' in e['subject'].lower())
    body = em['body'].lower()
    assert 'please rsvp' in body
    for phrase in ('rsvp by', 'reply by', 'respond by', 'due'):
        assert phrase not in body
    assert 'september 8' in body
    after = body.split('rsvp', 1)[1].split('.', 1)[0]
    months = ('january', 'february', 'march', 'april', 'may', 'june',
              'july', 'august', 'september', 'october', 'november',
              'december')
    assert not any(mo in after for mo in months)
    assert not any(ch.isdigit() for ch in after)


def test_writer_prompt_backs_the_revision():
    prompt = oneshot_digest.build_oneshot_prompt(
        cmp.ALIX_USER, cmp.ALIX_KIDS, cmp.KEEP_EMAILS, cmp.TODAY_ISO)
    flat = ' '.join(prompt.split())
    assert "never copy the event's date into it" in flat
    assert 'never Family' in flat


# end to end through the real post-processing, no model

_EVENTS = [
    {'title': 'New York Empire Baseball: Fall After School Practice',
     'date': '2026-09-02', 'time': '3:30 PM', 'child': 'Jack'},
    {'title': 'ECFS Welcome Picnic', 'date': '2026-09-08',
     'child': 'Lucie'},
    {'title': 'ECFS Pre-K Orientation for parents', 'date': '2026-09-09',
     'time': '9:00 AM', 'child': 'Lucie'},
    {'title': 'ECFS: first day of 1st grade', 'date': '2026-09-10',
     'time': '8:45 AM', 'child': 'Jack'},
    {'title': 'ECFS Chess: Thursday lessons begin', 'date': '2026-09-10',
     'child': 'Jack'},
]

_SOCCER = ('Register Jack for Soccer Stars fall league if you have not',
           'Jack')
_OTHER_TODOS = [
    ('RSVP for the ECFS Welcome Picnic', 'Lucie'),
    ("Upload Jack's OTC Medication Form to Magnus Health", 'Jack'),
    ("Upload Lucie's immunization records to Magnus Health", 'Lucie'),
    ('Sign the ECFS Handbook Attestation in Magnus Health', 'Lucie'),
    ('Register Jack for chess in Sawyer if he is not already on the list',
     'Jack'),
]


def _post_process(todos):
    """The steps `_run_brief` runs after the model call, minus the model."""
    emails = cmp.KEEP_EMAILS + cmp.JUNK_EMAILS
    kids = cmp.ALIX_KIDS
    data = {
        'events': copy.deepcopy(_EVENTS),
        'action_items': [{'task': t, 'child': c, 'deadline': None}
                         for t, c in todos],
    }
    parsed = oneshot_digest._normalize_parsed(data, kids)
    parsed = oneshot_digest.recover_unfinished_signups(parsed, emails, kids)
    parsed = oneshot_digest.recover_rsvp_asks(parsed, emails, kids)
    parsed = oneshot_digest.apply_congregation_adult(parsed)
    parsed = oneshot_digest.apply_other_family_ceremonies(parsed, kids)
    before = len(parsed.get('action_items') or [])
    parsed = oneshot_digest._cap_action_items(parsed)
    parsed['_actions_before_cap'] = before
    return parsed, before, len(parsed['action_items'])


def test_rule_following_writer_passes_all_ten():
    parsed, before, after = _post_process([_SOCCER] + _OTHER_TODOS)
    out = cmp.summarize_run(parsed)
    assert out['keep']['missed'] == []
    assert out['keep']['kept'] == 10
    assert out['pass'] is True
    assert (before, after) == (6, 5)
    assert out['n_actions'] == 5
    assert out['n_actions_before_cap'] == 6


def test_five_row_cap_can_drop_a_real_ask():
    # Known interaction between this fixture (six real asks) and the older
    # mode's five-row cap on undated to-dos. It is not a writer omission.
    parsed, before, after = _post_process(_OTHER_TODOS + [_SOCCER])
    assert (before, after) == (6, 5)
    out = cmp.summarize_run(parsed)
    assert len(out['keep']['missed']) == 1
    miss = out['keep']['missed'][0]
    assert miss['needles'] == ('soccer stars',)
    assert miss['why'] == (
        'no row has all the keywords (never seen: soccer stars)')
    assert out['n_actions_before_cap'] == 6


def test_rule_following_letter_could_never_pass_the_old_checklist():
    parsed, _, _ = _post_process([_SOCCER] + _OTHER_TODOS)
    old = list(cmp.CARDINAL)
    for rev in cmp.CARDINAL_REVISIONS:
        old[old.index(rev['now'])] = rev['was']
    out = cmp.score_keep(parsed, cardinal=tuple(old))
    assert [m['needles'] for m in out['missed']] == [
        ('rsvp', 'picnic'), ('handbook',)]
    assert out['kept'] == 8


def test_cardinal_before_revisions_is_the_aug_23_checklist():
    old = cmp.cardinal_before_revisions()
    assert len(old) == 10
    assert old[6] == cmp.CARDINAL_REVISIONS[0]['was']
    assert old[9] == cmp.CARDINAL_REVISIONS[1]['was']
    assert [o for i, o in enumerate(old) if i not in (6, 9)] == [
        c for i, c in enumerate(cmp.CARDINAL) if i not in (6, 9)]
    # The Aug 23 gold letter (dated RSVP, Family handbook) still passes the
    # Aug 23 checklist, and the same letter under today's rules does not.
    aug23 = _keep_parsed()
    _rsvp(aug23)['deadline'] = '2026-09-08'
    _handbook(aug23)['child'] = 'Family'
    assert cmp.score_keep(aug23, cardinal=old)['pass'] is True
    assert len(cmp.score_keep(_keep_parsed(), cardinal=old)['missed']) == 2

# the exact kid rule (production path) and the lenient rule (Aug 23 / older)

def test_label_names_splits_on_every_separator():
    both = frozenset({'jack', 'lucie'})
    assert cmp._label_names('Jack & Lucie') == both
    assert cmp._label_names('Jack, Lucie') == both
    assert cmp._label_names('Lucie and Jack') == both
    assert cmp._label_names('jack/lucie') == both
    assert cmp._label_names('Jack+Lucie') == both
    assert cmp._label_names('Jack,Lucie') == both
    assert cmp._label_names('  JACK   &  lucie ') == both
    assert cmp._label_names('Lucie') == frozenset({'lucie'})
    assert cmp._label_names('Unknown') == frozenset({'unknown'})
    assert cmp._label_names('Family') == frozenset({'family'})
    assert cmp._label_names('') == frozenset()
    assert cmp._label_names(None) == frozenset()
    assert cmp._label_names('and') == frozenset()
    assert cmp._label_names('Sandy') == frozenset({'sandy'})


KID_TABLE = (
    # (row child, want, exact answer, lenient answer)
    ('Lucie', 'Lucie', True, True),
    ('Jack & Lucie', 'Lucie', False, True),
    ('Jack, Lucie', 'Lucie', False, True),
    ('Jack & Lucie', 'Jack', False, True),
    ('Lucie and Jack', 'Jack & Lucie', True, False),
    ('Lucie, Jack', 'Jack & Lucie', True, False),
    ('Jack & Lucie', ('Lucie', 'Jack & Lucie'), True, True),
    ('Jack & Lucie', ('Lucie', 'Unknown'), False, True),
    ('Unknown', ('Lucie', 'Unknown'), True, True),
    ('Lucie', ('Lucie', 'Unknown'), True, True),
    ('Family', 'Lucie', False, False),
    ('', 'Lucie', False, False),
    ('Jack & Lucie', '', True, True),
    ('Jack', None, True, True),
    ('Jack', (), True, True),
    ('', '', True, True),
    ('Unknown', 'Unknown', True, True),
)


def test_kid_ok_exact_table():
    for got, want, exact, _lenient in KID_TABLE:
        assert bool(cmp._kid_ok({'child': got}, want, exact=True)) is exact, (
            got, want)


def test_kid_ok_default_rule_is_pinned_to_today():
    for got, want, _exact, lenient in KID_TABLE:
        assert bool(cmp._kid_ok({'child': got}, want)) is lenient, (got, want)
        assert bool(cmp._kid_ok({'child': got}, want, exact=False)) is \
            lenient, (got, want)


def test_kid_matches_exact_empty_child_matches_only_an_empty_want():
    assert cmp._kid_matches({'child': ''}, '', exact=True)
    assert cmp._kid_matches({}, '', exact=True)
    assert not cmp._kid_matches({'child': ''}, 'Lucie', exact=True)
    assert not cmp._kid_matches({}, 'Unknown', exact=True)


def test_the_gold_letter_passes_all_ten_rows_under_the_exact_rule():
    out = cmp.score_keep(_keep_parsed(), exact_kid=True)
    assert out['pass'] is True and out['missed'] == []
    assert out['kept'] == 10 and out['kid_match'] == 'exact'
    assert cmp.score_keep(_keep_parsed())['kid_match'] == (
        'combined label counts')
    summary = cmp.summarize_run(_keep_parsed(), exact_kid=True)
    assert summary['keep']['kid_match'] == 'exact'
    assert summary['pass'] is True
    assert cmp.summarize_run(_keep_parsed())['keep']['kid_match'] == (
        'combined label counts')


def _wanted_names(spec):
    want = spec['child']
    return list(want) if isinstance(want, (tuple, list)) else [want]


def test_a_combined_label_on_any_one_child_row_misses_that_row_when_exact():
    for index, spec in enumerate(cmp.CARDINAL):
        for label in ('Jack & Lucie', 'Jack, Lucie'):
            parsed = _keep_parsed()
            row = cmp.find_cardinal(parsed, spec)
            assert row is not None, spec
            row['child'] = label
            exact = cmp.score_keep(parsed, exact_kid=True)
            assert exact['kid_match'] == 'exact'
            assert exact['pass'] is False, (index, label)
            assert [m['needles'] for m in exact['missed']] == [
                spec['needles']], (index, label)
            why = exact['missed'][0]['why']
            assert label in why, why
            for name in _wanted_names(spec):
                assert name in why, why
            assert 'checklist wants' in why
            lenient = cmp.score_keep(parsed)
            assert lenient['pass'] is True, (index, label)
            assert lenient['missed'] == []
            assert lenient['kid_match'] == 'combined label counts'


def test_the_date_branch_uses_the_same_kid_rule():
    parsed = _keep_parsed()
    _rsvp(parsed)['deadline'] = '2026-09-08'
    lenient = cmp.score_keep(parsed)
    assert 'has the keywords and the child, but its date' in (
        lenient['missed'][0]['why'])
    _rsvp(parsed)['child'] = 'Jack & Lucie'
    exact = cmp.score_keep(parsed, exact_kid=True)
    assert 'its child is Jack & Lucie and the checklist wants Lucie' in (
        exact['missed'][0]['why'])
    lenient = cmp.score_keep(parsed)
    assert 'has the keywords and the child, but its date' in (
        lenient['missed'][0]['why'])


def test_handbook_labels_under_the_exact_rule():
    for label in ('Lucie', 'Unknown'):
        parsed = _keep_parsed()
        _handbook(parsed)['child'] = label
        assert cmp.score_keep(parsed, exact_kid=True)['pass'] is True, label
    for label in ('Family', 'Jack', 'Jack & Lucie'):
        parsed = _keep_parsed()
        _handbook(parsed)['child'] = label
        out = cmp.score_keep(parsed, exact_kid=True)
        assert [m['needles'] for m in out['missed']] == [('handbook',)]
        assert out['missed'][0]['why'] == (
            'a to-do has the keywords, but its child is %s and the '
            'checklist wants Lucie or Unknown' % label)


def test_a_row_can_explicitly_accept_a_combined_label():
    accepted = tuple(
        dict(spec, child=('Lucie', 'Unknown', 'Jack & Lucie'))
        if 'handbook' in spec['needles'] else spec
        for spec in cmp.CARDINAL)
    for label in ('Lucie, Jack', 'Jack & Lucie', 'Lucie and Jack'):
        parsed = _keep_parsed()
        _handbook(parsed)['child'] = label
        assert cmp.score_keep(
            parsed, cardinal=accepted, exact_kid=True)['pass'] is True, label
        assert cmp.score_keep(parsed, exact_kid=True)['pass'] is False
    parsed = _keep_parsed()
    _handbook(parsed)['child'] = 'Jack'
    assert cmp.score_keep(
        parsed, cardinal=accepted, exact_kid=True)['pass'] is False
    assert cmp.CARDINAL[9]['child'] == ('Lucie', 'Unknown')


def test_the_aug_23_checklist_stays_lenient_and_reproducible():
    old = cmp.cardinal_before_revisions()
    aug23 = _keep_parsed()
    _rsvp(aug23)['deadline'] = '2026-09-08'
    _handbook(aug23)['child'] = 'Family'
    assert cmp.score_keep(aug23, cardinal=old)['pass'] is True
    for event in aug23['events']:
        if 'picnic' in event['title'].lower():
            event['child'] = 'Jack & Lucie'
    out = cmp.score_keep(aug23, cardinal=old)
    assert out['pass'] is True and out['missed'] == []
    assert out['kid_match'] == 'combined label counts'
    assert cmp.score_keep(aug23, cardinal=old, exact_kid=True)['pass'] is False
