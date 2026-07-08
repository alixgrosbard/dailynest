"""FIX 2b — the "Also:" companion and mechanical preheader pick must skip an
adult-contact-birthday item.

Real case (Anne's digest): 'Also: Nino Mier's Birthday, ...' surfaced an adult
contact's birthday as family news. A possessive personal name + "birthday" with
NO registered kid tied to it is a personal-contact event, not family news.
"""
from subject_voice import is_adult_birthday_teaser, compose_preheader_companion


def test_adult_contact_birthday_flagged():
    assert is_adult_birthday_teaser(
        "Nino Mier's Birthday", child_name='', registered_kids=['Jack']) is True


def test_full_name_contact_birthday_flagged():
    assert is_adult_birthday_teaser(
        "Sarah Goldstein's 40th Birthday", child_name='',
        registered_kids=['Jack', 'Lucie']) is True


def test_registered_kids_own_birthday_kept():
    assert is_adult_birthday_teaser(
        "Jack's Birthday", child_name='Jack', registered_kids=['Jack']) is False


def test_item_with_kid_attribution_kept():
    # Even a non-registered honoree name: if the item carries a kid attribution
    # it is tied to the family (a party the kid is invited to).
    assert is_adult_birthday_teaser(
        "Emma's Birthday party", child_name='Lucie',
        registered_kids=['Lucie']) is False


def test_non_birthday_text_not_flagged():
    assert is_adult_birthday_teaser(
        "Camp health forms due Friday", child_name='',
        registered_kids=['Jack']) is False


def test_companion_skips_adult_birthday():
    items = [
        {'text': "Nino Mier's Birthday", 'child_name': ''},
        {'text': "Camp health forms", 'child_name': 'Jack'},
    ]
    out = compose_preheader_companion(items, registered_kids=['Jack'])
    assert out is not None
    assert 'Nino' not in out
    assert 'health forms' in out


def test_companion_none_when_only_adult_birthday():
    items = [{'text': "Nino Mier's Birthday", 'child_name': ''}]
    assert compose_preheader_companion(items, registered_kids=['Jack']) is None
