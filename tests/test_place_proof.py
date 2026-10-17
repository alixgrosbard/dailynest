"""Places in a letter come from the event's own words, never a footer.

The four shapes are the Fri Oct 16 letters (issue #657), with the street
addresses and school names replaced by stand-ins. Nothing here is a real
family's mail. A second family's call cannot see the first family's place.
"""
import place_proof
from place_proof import prove_letter_places, split_body


CHILDREN = [
    {'name': 'Sam', 'school': 'Riverside School'},
    {'name': 'Ari', 'school': 'Riverside School'},
]


def _email(gid, body, subject='Weekly note', snippet=''):
    email = {'gmail_id': gid, 'subject': subject, 'body': body}
    if snippet:
        email['snippet'] = snippet
    return email


def _event(title, location, gid='g1', **extra):
    row = {'title': title, 'location': location, 'gmail_id': gid, 'date': '2026-10-30'}
    row.update(extra)
    return row


HAVDALAH = _email('g1', """Dear families,
Join us for Fall Mitzvah Havdalah at WSCAH. Doors open at 6:30 PM.

Congregation Beth Shalom
140 West 79th Street
New York, NY 10024
Unsubscribe | Privacy Policy
""")

SHABBAT = _email('g2', """This week at school:
PA Shabbat Table, 84th sidewalk (8:00 am - 9:00 am). Bring a snack.

Riverside School
100 West 80th Street
New York, NY 10024
Unsubscribe
""")

PARADE = _email('g3', """LD Halloween Parade, Friday, October 30, 11:00am-12:00pm, Alumni Field.
Please arrive a few minutes early.
Enter the Lower Division via Tibbett Avenue and follow the signs.

Riverside School
100 West 80th Street
New York, NY 10024
To stop receiving these notes, unsubscribe.
""")

SALON = _email('g4', """Sam's haircut is this Saturday.
Drop-off: 11:00 AM at Glam Salon, 10 Main Street.
Pick-up: 1:30 PM at Joe's Pizza, 20 Oak Avenue.
""")


def test_footer_address_is_not_the_venue_and_the_extra_row_goes():
    good = _event('Fall Mitzvah Havdalah', 'WSCAH', time='6:30 PM')
    extra = _event('Havdalah', '140 West 79th Street', time='6:30 PM')
    parsed = prove_letter_places(
        {'events': [good, extra], 'action_items': []}, [HAVDALAH], CHILDREN)
    assert len(parsed['events']) == 1
    kept = parsed['events'][0]
    assert kept['location'] == 'WSCAH'
    blob = ' '.join(
        '%s %s %s' % (row.get('title'), row.get('location'), row.get('description'))
        for row in parsed['events'])
    assert '79th' not in blob
    assert '140' not in blob


def test_footer_address_on_the_only_row_is_replaced_with_the_named_spot():
    row = _event('Fall Mitzvah Havdalah', '140 West 79th Street', time='6:30 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [HAVDALAH], CHILDREN)
    assert row['location'] == 'WSCAH'
    assert '79th' not in row['location']


def test_school_name_does_not_replace_the_stated_sidewalk():
    row = _event('PA Shabbat Table', 'Riverside School', gid='g2', date='2026-10-17')
    prove_letter_places({'events': [row], 'action_items': []}, [SHABBAT], CHILDREN)
    assert '84th' in row['location']
    assert 'sidewalk' in row['location'].lower()
    assert 'Riverside' not in row['location']


def test_writer_sidewalk_paraphrase_stays_when_the_words_are_in_the_email():
    # "84th St sidewalk" still has 84th and sidewalk in the body. St is
    # not a place of its own. The school name is not put back.
    row = _event('PA Shabbat Table', '84th St sidewalk', gid='g2')
    prove_letter_places({'events': [row], 'action_items': []}, [SHABBAT], CHILDREN)
    assert row['location'] == '84th St sidewalk'
    assert 'Riverside' not in row['location']


def test_named_field_beats_the_route():
    row = _event('LD Halloween Parade', 'Lower Division via Tibbett Avenue', gid='g3')
    prove_letter_places({'events': [row], 'action_items': []}, [PARADE], CHILDREN)
    assert row['location'] == 'Alumni Field'
    assert 'Tibbett' not in row['location']


def test_drop_off_stays_and_comes_before_pick_up():
    row = _event('Haircut', "Joe's Pizza, 20 Oak Avenue", gid='g4',
                 date='2026-10-18', time='11:00 AM to 1:30 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [SALON], CHILDREN)
    loc = row['location']
    assert loc.lower().startswith('drop-off at')
    assert 'Glam Salon' in loc
    assert '10 Main Street' in loc
    assert "Joe's Pizza" in loc
    assert loc.lower().find('drop-off') < loc.lower().find('pick-up')


def test_a_real_venue_in_the_body_stays():
    email = _email('g5', 'Birthday party at 12 Elm Street. Cupcakes in the gym.')
    row = _event('Birthday party', '12 Elm Street', gid='g5')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == '12 Elm Street'


def test_no_stated_place_leaves_the_location_blank_not_the_school():
    email = _email('g6', 'Picture day is Friday. Send the form back.\n\n'
                   'Riverside School\n100 West 80th Street\nNew York, NY 10024\n'
                   'Unsubscribe\n', subject='Riverside Weekly')
    row = _event('Picture day', 'Riverside School', gid='g6')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == ''


def test_school_calendar_row_keeps_the_school_name():
    row = _event('No school', 'Riverside School', source='school_calendar',
                 source_subject='published school calendar', _school_calendar=True)
    prove_letter_places({'events': [row], 'action_items': []}, [SHABBAT], CHILDREN)
    assert row['location'] == 'Riverside School'


def test_a_row_with_no_source_email_is_left_alone():
    row = _event('Chess club', 'Room 12', gid='missing')
    prove_letter_places({'events': [row], 'action_items': []}, [HAVDALAH], CHILDREN)
    assert row['location'] == 'Room 12'


def test_a_different_event_in_the_same_email_is_not_dropped():
    havdalah = _event('Fall Mitzvah Havdalah', 'WSCAH')
    other = _event('Tot Shabbat', '140 West 79th Street', time='9:00 AM')
    parsed = prove_letter_places(
        {'events': [havdalah, other], 'action_items': []}, [HAVDALAH], CHILDREN)
    titles = [row['title'] for row in parsed['events']]
    assert 'Tot Shabbat' in titles
    assert 'Fall Mitzvah Havdalah' in titles
    tot = next(row for row in parsed['events'] if row['title'] == 'Tot Shabbat')
    assert '79th' not in (tot.get('location') or '')


def test_header_view_in_browser_does_not_eat_the_body():
    body, footer = split_body(
        'View this email in your browser\n\n'
        'Fall Mitzvah Havdalah at WSCAH.\n\n'
        '140 West 79th Street\nUnsubscribe')
    assert 'WSCAH' in body
    assert '79th' not in body
    assert 'Unsubscribe' in footer


def test_one_family_cannot_leave_a_place_on_the_next_family():
    first = _event('Fall Mitzvah Havdalah', '140 West 79th Street')
    prove_letter_places({'events': [first], 'action_items': []}, [HAVDALAH], CHILDREN)
    assert first['location'] == 'WSCAH'
    other_kids = [{'name': 'Noah', 'school': 'Oak Hill School'}]
    picnic = {'title': 'Park picnic', 'location': '', 'gmail_id': 'other',
              'date': '2026-10-18'}
    other_mail = _email('other', 'Park picnic on the north lawn. Bring a ball.')
    prove_letter_places(
        {'events': [picnic], 'action_items': []}, [other_mail], other_kids)
    assert 'WSCAH' not in picnic['location']
    assert '79th' not in picnic['location']
    assert 'Riverside' not in picnic['location']
    assert 'Glam' not in picnic['location']


def test_running_twice_does_not_change_the_corrected_place():
    row = _event('LD Halloween Parade', 'Lower Division via Tibbett Avenue', gid='g3')
    parsed = {'events': [row], 'action_items': []}
    prove_letter_places(parsed, [PARADE], CHILDREN)
    once = row['location']
    prove_letter_places(parsed, [PARADE], CHILDREN)
    assert row['location'] == once == 'Alumni Field'
    assert len(parsed['events']) == 1


def test_a_sentence_about_the_day_is_not_the_place():
    # The email never names a spot. The school name is not filled in, and
    # the sentence "Picture day is Friday" is not a venue either.
    email = _email(
        'g7', 'Picture day is Friday. Wear uniforms.', subject='Picture Day')
    row = _event("Sam's picture day — wear uniform", 'Riverside School', gid='g7')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == ''
    assert '_place_proof' not in row


def test_two_teams_in_one_email_both_stay():
    email = _email('g8', """JV soccer, west field, 3:00 PM.
Varsity soccer, main field, 4:30 PM.

Riverside School
100 West 80th Street
New York, NY 10024
Unsubscribe
""")
    jv = _event('JV soccer', '100 West 80th Street', gid='g8', time='3:00 PM')
    varsity = _event('Varsity soccer', 'main field', gid='g8', time='3:20 PM')
    parsed = prove_letter_places(
        {'events': [jv, varsity], 'action_items': []}, [email], CHILDREN)
    titles = [row['title'] for row in parsed['events']]
    assert titles == ['JV soccer', 'Varsity soccer']
    assert 'west field' in jv['location'].lower()
    assert varsity['location'] == 'main field'
    assert '80th' not in jv['location']


def test_a_place_already_in_the_email_is_not_swapped_for_another_line():
    # The writer already used a spot the email names. A second "at" line
    # is not a reason to overwrite it.
    email = _email(
        'g9', 'Class picnic at the boathouse. Sheep Meadow is the backup.')
    row = _event('Class picnic', 'Sheep Meadow', gid='g9')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == 'Sheep Meadow'


def test_drop_off_for_one_event_does_not_land_on_another():
    email = _email('g4b', SALON['body'] + '\nPicture day in the gym.\n')
    picture = _event('Picture day', 'the gym', gid='g4b')
    haircut = _event('Haircut', "Joe's Pizza", gid='g4b', time='11:00 AM')
    prove_letter_places(
        {'events': [picture, haircut], 'action_items': []}, [email], CHILDREN)
    assert picture['location'] == 'the gym'
    assert 'Glam Salon' not in picture['location']
    assert haircut['location'].lower().startswith('drop-off at')


def test_a_venue_name_and_its_street_at_the_end_stay():
    # The place is the last two lines. A short name above a street is
    # the venue, not a signature.
    text = "Birthday party\nSaturday at 2 PM\nThe Playroom\n12 Elm Street"
    body, footer = split_body(text)
    assert 'The Playroom' in body
    assert '12 Elm Street' in body
    assert 'Playroom' not in footer
    assert 'Elm' not in footer
    email = _email('g14', text)
    row = _event('Birthday party', '12 Elm Street', gid='g14', time='2:00 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == '12 Elm Street'
    named = _event('Birthday party', 'The Playroom', gid='g14', time='2:00 PM')
    prove_letter_places(
        {'events': [named], 'action_items': []}, [email], CHILDREN)
    assert named['location'] == 'The Playroom'


def test_a_repeated_venue_under_unsubscribe_is_the_footer():
    # The event sentence names the room. The same name repeated under
    # unsubscribe is the mailing block, so the street is not the place.
    text = (
        "Birthday party at The Playroom.\nSaturday at 2 PM.\n\n"
        "The Playroom\n12 Elm Street\nNew York, NY 10024\nUnsubscribe\n")
    body, footer = split_body(text)
    assert 'Birthday party at The Playroom' in body
    assert 'Elm' not in body
    assert 'Elm' in footer
    email = _email('g14b', text)
    street = _event('Birthday party', '12 Elm Street', gid='g14b', time='2:00 PM')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == 'The Playroom'
    assert 'Elm' not in street['location']
    named = _event('Birthday party', 'The Playroom', gid='g14b', time='2:00 PM')
    prove_letter_places(
        {'events': [named], 'action_items': []}, [email], CHILDREN)
    assert named['location'] == 'The Playroom'


def test_an_address_shape_at_the_end_is_not_a_footer():
    # Street, city, and ZIP are how a venue is written. They are not
    # a signature, so the party keeps the address.
    text = (
        "Birthday party\nSaturday at 2 PM\nThe Playroom\n"
        "12 Elm Street\nNew York, NY 10024")
    body, footer = split_body(text)
    assert 'The Playroom' in body
    assert '12 Elm Street' in body
    assert '10024' in body
    assert footer.strip() == ''
    email = _email('g16', text)
    street = _event('Birthday party', '12 Elm Street', gid='g16', time='2:00 PM')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == '12 Elm Street'
    named = _event('Birthday party', 'The Playroom', gid='g16', time='2:00 PM')
    prove_letter_places(
        {'events': [named], 'action_items': []}, [email], CHILDREN)
    assert named['location'] == 'The Playroom'
    city = _event(
        'Birthday party', 'New York, NY 10024', gid='g16', time='2:00 PM')
    prove_letter_places(
        {'events': [city], 'action_items': []}, [email], CHILDREN)
    assert city['location'] == 'New York, NY 10024'


def test_address_shape_variants_stay_without_a_signature():
    street_and_city = (
        "Birthday party\nSaturday at 2 PM\n"
        "12 Elm Street\nNew York, NY 10024")
    body, footer = split_body(street_and_city)
    assert '12 Elm Street' in body
    assert '10024' in body
    assert 'Elm' not in footer

    one_line = "Birthday party\nSaturday at 2 PM\n12 Elm Street, New York, NY 10024"
    body, footer = split_body(one_line)
    assert '12 Elm Street, New York, NY 10024' in body
    assert footer.strip() == ''

    no_comma = "Birthday party\nSaturday at 2 PM\n12 Elm Street\nNew York NY 10024"
    body, footer = split_body(no_comma)
    assert 'New York NY 10024' in body
    assert 'Elm' not in footer

    email = _email('g17', one_line)
    row = _event(
        'Birthday party', '12 Elm Street, New York, NY 10024',
        gid='g17', time='2:00 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert 'Elm' in row['location']
    assert '10024' in row['location']


def test_a_sign_off_after_the_venue_does_not_remove_the_address():
    # The signature follows the party address. The address is the event.
    text = (
        "Birthday party\nSaturday at 2 PM\nThe Playroom\n"
        "12 Elm Street\nNew York, NY 10024\n\n"
        "Thanks,\nJane Smith")
    body, footer = split_body(text)
    assert 'The Playroom' in body
    assert '12 Elm Street' in body
    assert '10024' in body
    assert 'Thanks' in footer
    assert 'Elm' not in footer
    email = _email('g23', text)
    street = _event('Birthday party', '12 Elm Street', gid='g23', time='2:00 PM')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == '12 Elm Street'
    named = _event('Birthday party', 'The Playroom', gid='g23', time='2:00 PM')
    prove_letter_places(
        {'events': [named], 'action_items': []}, [email], CHILDREN)
    assert named['location'] == 'The Playroom'


def test_a_sign_off_after_the_venue_stays_in_other_shapes():
    tight = (
        "Birthday party\nSaturday at 2 PM\nThe Playroom\n"
        "12 Elm Street\nNew York, NY 10024\nThanks,\nJane Smith")
    body, footer = split_body(tight)
    assert '12 Elm Street' in body
    assert 'Elm' not in footer
    best = (
        "Birthday party\nThe Playroom\n12 Elm Street\n\n"
        "Best,\nThe Office")
    body, footer = split_body(best)
    assert 'The Playroom' in body
    assert '12 Elm Street' in body
    assert 'Best' in footer
    sincerely = (
        "Birthday party\n12 Elm Street, New York, NY 10024\n\n"
        "Sincerely,\nJane Smith")
    body, footer = split_body(sincerely)
    assert '12 Elm Street, New York, NY 10024' in body
    assert 'Sincerely' in footer
    email = _email('g24', sincerely)
    row = _event(
        'Birthday party', '12 Elm Street, New York, NY 10024',
        gid='g24', time='2:00 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert 'Elm' in row['location']
    assert '10024' in row['location']


def test_a_sign_off_still_removes_the_mailing_address():
    text = (
        "Fall Mitzvah Havdalah at WSCAH.\n\n"
        "Thanks,\n"
        "Jane Smith\n"
        "Congregation Beth Shalom\n"
        "140 West 79th Street\n"
        "New York, NY 10024\n")
    body, footer = split_body(text)
    assert 'WSCAH' in body
    assert '79th' not in body
    assert 'Thanks' in footer
    email = _email('g18', text)
    row = _event('Fall Mitzvah Havdalah', '140 West 79th Street', gid='g18')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == 'WSCAH'
    assert '79th' not in row['location']


def test_a_phone_or_email_still_marks_the_trailing_address():
    phone = (
        "Fall Mitzvah Havdalah at WSCAH.\n\n"
        "Congregation Beth Shalom\n"
        "140 West 79th Street\n"
        "New York, NY 10024\n"
        "(212) 555-0100\n")
    body, footer = split_body(phone)
    assert 'WSCAH' in body
    assert '79th' not in body
    mailed = (
        "Fall Mitzvah Havdalah at WSCAH.\n\n"
        "140 West 79th Street\n"
        "office@example.com\n")
    body, footer = split_body(mailed)
    assert 'WSCAH' in body
    assert '79th' in footer


def test_a_preview_line_does_not_keep_the_school_mailing_street():
    text = (
        "Riverside School weekly newsletter\n\n"
        "Picture day is Friday. Wear uniforms and send the form back.\n\n"
        "Riverside School\n"
        "100 West 80th Street\n"
        "New York, NY 10024\n"
        "Unsubscribe\n")
    preview = "Picture day is Friday. Wear uniforms and send the form back."
    email = _email(
        'g25', text, subject='Riverside School weekly newsletter',
        snippet=preview)
    street = _event('Picture day', '100 West 80th Street', gid='g25')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == ''
    school = _event('Picture day', 'Riverside School', gid='g25')
    prove_letter_places(
        {'events': [school], 'action_items': []}, [email], CHILDREN)
    assert school['location'] == ''


def test_a_preview_is_the_note_only_when_the_body_is_missing():
    text = (
        "Picture day is Friday. Wear uniforms.\n\n"
        "Riverside School\n"
        "100 West 80th Street\n"
        "New York, NY 10024\n"
        "Unsubscribe\n")
    only_preview = _email('g26', '', subject='', snippet=text)
    row = _event('Picture day', '100 West 80th Street', gid='g26')
    prove_letter_places(
        {'events': [row], 'action_items': []}, [only_preview], CHILDREN)
    assert row['location'] == ''
    # A preview that names a different spot cannot replace the body.
    body = (
        "Picture day is Friday. Wear uniforms and send the form back.\n\n"
        "Riverside School\n100 West 80th Street\nNew York, NY 10024\n"
        "Unsubscribe\n")
    email = _email(
        'g27', body, subject='Riverside School weekly newsletter',
        snippet='Picture day at the gym.')
    row = _event('Picture day', 'the gym', gid='g27')
    prove_letter_places(
        {'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == ''
    assert 'gym' not in row['location']


def test_a_school_name_in_the_header_does_not_keep_the_mailing_street():
    text = (
        "Riverside School weekly newsletter\n\n"
        "Picture day is Friday. Wear uniforms and send the form back.\n\n"
        "Riverside School\n"
        "100 West 80th Street\n"
        "New York, NY 10024\n"
        "Unsubscribe\n")
    body, footer = split_body(text)
    assert 'Picture day' in body
    assert 'weekly newsletter' in body
    assert '80th' not in body
    assert 'Unsubscribe' in footer
    email = _email('g19', text, subject='Riverside School weekly newsletter')
    street = _event('Picture day', '100 West 80th Street', gid='g19')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == ''
    school = _event('Picture day', 'Riverside School', gid='g19')
    prove_letter_places(
        {'events': [school], 'action_items': []}, [email], CHILDREN)
    assert school['location'] == ''


def test_the_school_is_the_place_only_when_the_event_names_it():
    text = (
        "Riverside School weekly newsletter\n\n"
        "Picture day at Riverside School. Wear uniforms.\n\n"
        "Riverside School\n"
        "100 West 80th Street\n"
        "New York, NY 10024\n"
        "Unsubscribe\n")
    body, footer = split_body(text)
    assert 'Picture day at Riverside School' in body
    assert '80th' not in body
    email = _email('g20', text, subject='Riverside School weekly newsletter')
    street = _event('Picture day', '100 West 80th Street', gid='g20')
    prove_letter_places(
        {'events': [street], 'action_items': []}, [email], CHILDREN)
    assert street['location'] == 'Riverside School'
    assert '80th' not in street['location']
    school = _event('Picture day', 'Riverside School', gid='g20')
    prove_letter_places(
        {'events': [school], 'action_items': []}, [email], CHILDREN)
    assert school['location'] == 'Riverside School'


def test_a_school_footer_is_still_not_the_place():
    text = (
        "Picture day is Friday. Wear uniforms.\n\n"
        "Riverside School\n100 West 80th Street\nNew York, NY 10024\n"
        "Unsubscribe\n")
    body, footer = split_body(text)
    assert 'Picture day' in body
    assert '80th' not in body
    assert 'Riverside School' not in body
    assert 'Unsubscribe' in footer
    email = _email('g15', text, subject='Picture day')
    row = _event('Picture day', '100 West 80th Street', gid='g15')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == ''
    assert '80th' not in row['location']


def test_a_trailing_event_address_is_not_a_footer():
    # The party address is the last line. It is not a signature, so the
    # letter keeps it.
    text = "Birthday party\nSaturday at 2 PM\n12 Elm Street"
    body, footer = split_body(text)
    assert '12 Elm Street' in body
    assert 'Elm' not in footer
    email = _email('g10', text)
    row = _event('Birthday party', '12 Elm Street', gid='g10', time='2:00 PM')
    prove_letter_places({'events': [row], 'action_items': []}, [email], CHILDREN)
    assert row['location'] == '12 Elm Street'


def test_a_name_street_and_city_are_not_a_footer_on_their_own():
    # No sign-off and no unsubscribe. The address shape stays.
    text = (
        "Fall Mitzvah Havdalah at WSCAH.\n\n"
        "Congregation Beth Shalom\n"
        "140 West 79th Street\n"
        "New York, NY 10024\n")
    body, footer = split_body(text)
    assert 'WSCAH' in body
    assert '79th' in body
    assert '10024' in body
    assert footer.strip() == ''
    signed = text + "Unsubscribe\n"
    body, footer = split_body(signed)
    assert 'WSCAH' in body
    assert '79th' not in body
    assert '79th' in footer


def test_each_outing_keeps_its_own_drop_off():
    email = _email('g11', """Museum outing
Drop-off: 9:00 AM at the Natural History Museum, 1 Art Street.
Pick-up: 12:00 PM at the Natural History Museum, 1 Art Street.

Swimming outing
Drop-off: 1:00 PM at the Y Pool, 2 Water Lane.
Pick-up: 3:00 PM at the Y Pool, 2 Water Lane.
""")
    museum = _event(
        'Museum outing drop-off', 'somewhere else', gid='g11', time='9:00 AM')
    swim = _event(
        'Swimming outing drop-off', 'Natural History Museum, 1 Art Street',
        gid='g11', time='1:00 PM')
    prove_letter_places(
        {'events': [museum, swim], 'action_items': []}, [email], CHILDREN)
    assert 'Natural History' in museum['location']
    assert 'Art Street' in museum['location']
    assert 'Water' not in museum['location']
    assert 'Y Pool' in swim['location']
    assert 'Water Lane' in swim['location']
    assert 'Art Street' not in swim['location']
    assert 'Natural History' not in swim['location']
    assert swim['location'].lower().find('drop-off') < swim['location'].lower().find('pick-up')


def test_different_childrens_conferences_both_stay():
    email = _email('g12', """Parent conference for Sam, Friday at 2:00 PM, Room 12.
Parent conference for Ari, Friday at 2:20 PM, Room 14.

Riverside School
100 West 80th Street
New York, NY 10024
Unsubscribe
""")
    sam = _event(
        'Parent conference', '100 West 80th Street', gid='g12',
        time='2:00 PM', child='Sam')
    ari = _event(
        'Parent conference', 'Room 14', gid='g12', time='2:20 PM', child='Ari')
    parsed = prove_letter_places(
        {'events': [sam, ari], 'action_items': []}, [email], CHILDREN)
    by_child = {row.get('child'): row for row in parsed['events']}
    assert set(by_child) == {'Sam', 'Ari'}
    assert '80th' not in (by_child['Sam'].get('location') or '')
    assert 'Room 14' in by_child['Ari']['location']


def test_same_clock_does_not_merge_two_children():
    email = _email('g13', """Parent conference for Sam at 2:00 PM, Room 12.
Parent conference for Ari at 2:00 PM, Room 14.
""")
    sam = _event(
        'Parent conference', 'Room 12', gid='g13', time='2:00 PM', child='Sam')
    ari = _event(
        'Parent conference', 'Room 14', gid='g13', time='2:00 PM', child='Ari')
    parsed = prove_letter_places(
        {'events': [sam, ari], 'action_items': []}, [email], CHILDREN)
    assert sorted(row.get('child') for row in parsed['events']) == ['Ari', 'Sam']
    assert sam['location'] == 'Room 12'
    assert ari['location'] == 'Room 14'


def test_prompt_tells_the_writer_which_place():
    import oneshot_digest
    prompt = oneshot_digest.build_oneshot_prompt(
        {'display_name': 'Sam', 'email': 'sam@example.com'},
        CHILDREN,
        [HAVDALAH],
        '2026-10-17')
    assert 'Copy the place from the email body' in prompt
    assert 'unsubscribe block is never the place' in prompt
    assert 'drop-off first' in prompt
    assert 'An org goes on a title only when it RUNS it' in prompt
