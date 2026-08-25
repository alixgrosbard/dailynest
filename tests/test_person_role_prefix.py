"""A camp director's name is not a program prefix.

Meg 2026-08-25: 'CAMP: Molly Davis, Camp Director:' was glued onto
Chelsea Piers soccer because the word 'camp' in the job title looked
like an org. The soccer stays. The person's name comes off.
"""
from activity_normalize import camp_label_from_sender, enrich_camp_title
from camp_detection import (
    display_name_is_person_role,
    strip_person_role_title_prefix,
)
from digest_sender import DigestSender


MOLLY = 'CAMP: Molly Davis, Camp Director'
MOLLY_SENDER = 'CAMP: Molly Davis, Camp Director <molly@gmail.com>'
SOCCER = 'Chelsea Piers soccer'


def test_display_name_is_person_role():
    assert display_name_is_person_role(MOLLY)
    assert display_name_is_person_role('Molly Davis, Camp Director')
    assert display_name_is_person_role('Erik Landgren, Director')
    assert not display_name_is_person_role('Ramapo Country Day Camp')
    assert not display_name_is_person_role('Mohawk Day Camp')
    assert not display_name_is_person_role('Packer Summer Camp')
    assert not display_name_is_person_role(
        'Greenwich Public Schools, Office of Admissions')


def test_strips_person_role_prefix_from_title():
    out = strip_person_role_title_prefix(f'{MOLLY}: {SOCCER}')
    assert out == SOCCER
    assert 'Molly' not in out
    assert strip_person_role_title_prefix(SOCCER) == SOCCER
    assert strip_person_role_title_prefix(
        'Ramapo Country Day Camp: soccer clinic') == (
        'Ramapo Country Day Camp: soccer clinic')


def test_extract_org_does_not_return_person_role():
    ds = DigestSender.__new__(DigestSender)
    assert ds._v2_extract_org_name(MOLLY_SENDER) == ''
    assert ds._v2_extract_org_name(
        'Mohawk Day Camp <hi@mohawk.com>') == 'Mohawk Day Camp'


def test_camp_label_skips_person_role_display():
    assert camp_label_from_sender(MOLLY_SENDER) is None
    assert camp_label_from_sender(
        'Hampton Country Day Camp <fun@hcdc.com>')


def test_enrich_does_not_stamp_person_role_on_soccer():
    out = enrich_camp_title(SOCCER, MOLLY_SENDER)
    assert out == SOCCER
    assert 'Molly' not in (out or '')


def test_prefix_program_strips_person_role(monkeypatch):
    monkeypatch.delenv('PROGRAM_PREFIX_ENABLED', raising=False)
    s = DigestSender.__new__(DigestSender)
    s._v2_registered_org_names = lambda: []
    item = {'source_sender': MOLLY_SENDER, 'title': f'{MOLLY}: {SOCCER}'}
    out = s._v2_prefix_program(
        item['title'], item['title'], item, off_passthrough=True)
    assert out == SOCCER
    assert 'Molly' not in out
