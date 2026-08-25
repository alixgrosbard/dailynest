"""Wrong camp prefix on another school's real row.

Alix 2026-08-25: Grok titled a Fieldston photo-ID form
'Ramapo Country Day Camp: Fieldston photo-ID form'. The form is real.
Hiding it is the cardinal sin. Strip the camp that does not run it.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


CHILDREN = [
    {'name': 'Lucie', 'school': 'Ethical Culture Fieldston School',
     'camp': 'Ramapo Country Day Camp'},
    {'name': 'Jack', 'school': 'Ethical Culture Fieldston School',
     'camp': 'Ramapo Country Day Camp'},
]


def test_strips_ramapo_off_circled_ecfs_photo_id():
    # Alix 2026-08-25 screenshot. The form is Fieldston. Camp name comes off.
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Submit parent photo ID form for ECFS '
        'building access', CHILDREN)
    assert out == 'Submit parent photo ID form for ECFS building access'
    assert 'Ramapo' not in out


def test_strips_ramapo_off_circled_ecfs_welcome_picnic():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: ECFS Welcome Picnic', CHILDREN)
    assert out == 'ECFS Welcome Picnic'


def test_ecfs_acronym_is_fieldston():
    assert oneshot_digest.org_acronym(
        'Ethical Culture Fieldston School') == 'ecfs'
    assert oneshot_digest.text_names_org(
        'ECFS Welcome Picnic', 'Ethical Culture Fieldston School')


def test_strips_ramapo_off_fieldston_form():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Fieldston photo-ID form', CHILDREN)
    assert out == 'Fieldston photo-ID form'


def test_keeps_ramapo_on_ramapo_row():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Ramapo Green Out', CHILDREN)
    assert out == 'Ramapo Country Day Camp: Ramapo Green Out'


def test_culture_alone_does_not_name_fieldston():
    # Bugbot on dce87bf: "culture" / "ethical" as unigrams were enough
    # to strip a real Ramapo row. The pair "ethical culture" still counts.
    org = 'Ethical Culture Fieldston School'
    assert oneshot_digest._org_name_tokens(org) == {'fieldston'}
    assert 'ethical culture' in oneshot_digest._org_name_phrases(org)
    assert not oneshot_digest.text_names_org(
        'a culture of kindness', org)
    assert not oneshot_digest.text_names_org(
        'Ethical fundraising breakfast', org)
    assert oneshot_digest.text_names_org(
        'Ethical Culture Welcome Picnic', org)


def test_keeps_ramapo_on_culture_of_kindness():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: a culture of kindness', CHILDREN)
    assert out == 'Ramapo Country Day Camp: a culture of kindness'


def test_strips_ramapo_off_ethical_culture_picnic():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Ethical Culture Welcome Picnic', CHILDREN)
    assert out == 'Ethical Culture Welcome Picnic'


def test_keeps_title_with_no_other_school_named():
    # Welcome Picnic does not name Fieldston — do not guess.
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Welcome Picnic', CHILDREN)
    assert out == 'Ramapo Country Day Camp: Welcome Picnic'


def test_one_org_on_roster_does_not_guess():
    only_camp = [{'name': 'Lucie', 'camp': 'Ramapo Country Day Camp'}]
    out = oneshot_digest.strip_foreign_org_prefix(
        'Ramapo Country Day Camp: Fieldston photo-ID form', only_camp)
    assert out == 'Ramapo Country Day Camp: Fieldston photo-ID form'


def test_fieldston_forward_of_ramapo_keeps_the_camp():
    out = oneshot_digest.strip_foreign_org_prefix(
        'Fieldston: Ramapo last day', CHILDREN)
    assert out == 'Ramapo last day'


def test_apply_rewrites_event_and_action_keeps_the_row():
    parsed = {
        'events': [
            {'title': 'Ramapo Country Day Camp: Fieldston Welcome Picnic',
             'child': 'Lucie', 'date': '2026-09-08'},
        ],
        'action_items': [
            {'task': 'Ramapo Country Day Camp: Fieldston photo-ID form',
             'child': 'Jack', 'deadline': '2026-08-28'},
        ],
        'coming_up': [
            {'title': 'Ramapo Country Day Camp: last day',
             'child': 'Lucie', 'date': '2026-08-29'},
        ],
    }
    out = oneshot_digest.apply_foreign_org_prefix_strip(parsed, CHILDREN)
    assert out['events'][0]['title'] == 'Fieldston Welcome Picnic'
    assert out['action_items'][0]['task'] == 'Fieldston photo-ID form'
    assert out['coming_up'][0]['title'] == 'Ramapo Country Day Camp: last day'
    assert len(out['events']) == 1
    assert len(out['action_items']) == 1


def test_rule12_prompt_forbids_stamping_camp_on_other_school():
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Alix', 'email': 'alixgrosbard@gmail.com'},
        CHILDREN, [], '2026-08-25')
    assert 'never stamp one enrolled camp onto a different school' in prompt


def test_alix_remember_says_ramapo_stays_on_ramapo_rows():
    prefs = oneshot_digest.preference_sentences_for('alixgrosbard@gmail.com')
    joined = ' '.join(prefs)
    assert 'Ramapo Country Day Camp only prefixes Ramapo rows' in joined
    assert 'Fieldston and ECFS forms, picnics, and school dates stay Fieldston' in joined


def test_check_prompt_does_not_hide_wrong_prefix_form(monkeypatch):
    from unittest.mock import MagicMock
    monkeypatch.setenv('CHECK_RUBRIC_ENABLED', '1')
    captured = {}
    client = MagicMock()
    block = MagicMock()
    block.text = '{"flag": []}'
    resp = MagicMock()
    resp.content = [block]
    resp.usage = None
    resp.model = 'x'

    def _create(**kwargs):
        captured['prompt'] = kwargs['messages'][0]['content']
        return resp

    client.messages.create.side_effect = _create
    parsed = {'summary': '', 'events': [
        {'title': 'Ramapo Country Day Camp: Fieldston photo-ID form',
         'child': 'Lucie', 'date': '2026-08-28'},
    ], 'action_items': []}
    oneshot_digest.run_check(
        parsed, CHILDREN, '2026-08-25', client, 'model-x')
    assert "wears the wrong camp's name is still that form" in captured['prompt']
    assert 'do not hide it' in captured['prompt']


def _alix_sender(tmp_path):
    from unittest.mock import MagicMock
    from database import Database
    from digest_sender import DigestSender
    db = Database(db_path=str(tmp_path / 'ecfs.db'))
    uid = db.create_user('alixgrosbard@gmail.com', 'g-alix', 'Alix')
    db.add_child(uid, 'Lucie', school='Ethical Culture Fieldston School',
                 camp='Ramapo Country Day Camp')
    db.add_child(uid, 'Jack', school='Ethical Culture Fieldston School',
                 camp='Ramapo Country Day Camp')
    return DigestSender(gmail_client=MagicMock(),
                        base_url='http://localhost:5000',
                        database=db, user_id=uid)


def test_renderer_strips_circled_ecfs_picnic(tmp_path, monkeypatch):
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    sender = _alix_sender(tmp_path)
    item = {
        'source_sender': 'Ramapo Country Day Camp <hello@ramapo.com>',
        'title': 'Ramapo Country Day Camp: ECFS Welcome Picnic',
    }
    out = sender._v2_prefix_program(
        item['title'], item['title'], item, off_passthrough=True)
    assert out == 'ECFS Welcome Picnic'
    assert not out.startswith('Ramapo')


def test_renderer_does_not_restamp_ramapo_on_ecfs_picnic(tmp_path, monkeypatch):
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    sender = _alix_sender(tmp_path)
    item = {'source_sender': 'Ramapo Country Day Camp <hello@ramapo.com>'}
    out = sender._v2_prefix_program(
        'ECFS Welcome Picnic', 'ECFS Welcome Picnic', item,
        off_passthrough=True)
    assert out == 'ECFS Welcome Picnic'


def test_renderer_does_not_treat_culture_as_fieldston(tmp_path, monkeypatch):
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    sender = _alix_sender(tmp_path)
    assert not sender._v2_title_names_other_registered(
        'Ramapo Country Day Camp', 'a culture of kindness')
