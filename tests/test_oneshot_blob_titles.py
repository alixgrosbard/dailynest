"""Blob headlines like 'Setup steps' take the real sentence underneath.

Live 2026-08-24: eight families had a Setup-steps label over a real
form / payment / enrollment line. Promote the description. Never hide.
Never invent words. A ParentSquare setup line (names a real portal)
stays. Store-floor rows skip the pre-persist pass so we do not mint
a second to-do.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest


def test_setup_steps_takes_the_real_sentence():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Setup steps',
        "Complete the FMS Parent Counseling Needs Assessment for Finnley",
    )
    assert changed is True
    assert title.startswith('Complete the FMS Parent Counseling')
    assert 'Setup steps' not in title
    assert desc == ''


def test_empty_description_leaves_the_blob():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Setup steps', '')
    assert changed is False
    assert title == 'Setup steps'


def test_picture_day_is_not_a_blob():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Picture day', 'Bring a spare shirt.')
    assert changed is False
    assert title == 'Picture day'


def test_parent_square_setup_stays():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'ParentSquare setup',
        'Log into ParentSquare and confirm Emma is listed.',
    )
    assert changed is False
    assert title == 'ParentSquare setup'


def test_first_meeting_takes_the_open_house_sentence():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'First meeting',
        'Mark your calendars for our Open House on August 27',
    )
    assert changed is True
    assert 'Open House' in title
    assert 'First meeting' not in title


def test_docusign_setup_takes_the_paperwork_sentence():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'DocuSign setup',
        'Complete and sign Aveanna Healthcare OT therapy paperwork for Anchor',
    )
    assert changed is True
    assert 'Aveanna' in title


def test_does_not_invent_words():
    src = 'Submit payment for Evie Oakwood School meal plan'
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Setup steps', src)
    assert changed is True
    assert title.lower() in src.lower() or src.lower().startswith(
        title.lower()[:20])


def test_normalize_promotes_model_rows():
    parsed = oneshot_digest._normalize_parsed({
        'summary': '',
        'events': [],
        'action_items': [
            {'task': 'Setup steps',
             'description': 'Complete Keaton Camp OTX online enrollment',
             'child': 'Keaton'},
        ],
    }, [{'name': 'Keaton'}])
    task = parsed['action_items'][0]['task']
    assert 'Setup steps' not in task
    assert 'Camp OTX' in task or 'enrollment' in task.lower()


def test_pre_persist_pass_skips_store_floor():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Setup steps',
            'description': 'Pay the Oakwood meal plan for Evie',
            '_from_store': True,
        }],
    }
    out = oneshot_digest._promote_blob_titles(
        parsed, include_store_floor=False)
    assert out['action_items'][0]['task'] == 'Setup steps'


def test_after_persist_pass_lifts_store_floor():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Setup steps',
            'description': 'Complete the HPISD Preschool Tuition Agreement',
            '_conserved': True,
        }],
    }
    out = oneshot_digest._promote_blob_titles(
        parsed, include_store_floor=True)
    assert 'Tuition Agreement' in out['action_items'][0]['task']
    assert out['action_items'][0]['task'] != 'Setup steps'


def test_sign_up_confirmation_takes_the_snack_sentence():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation',
        'Parent signed up via SignUpGenius; bring the halftime snack to the game.',
    )
    assert changed is True
    assert 'sign up confirmation' not in title.lower()
    assert 'signupgenius' not in title.lower()
    assert 'snack' in title.lower()


def test_long_signup_leftover_keeps_the_snack():
    """Bugbot: shorten cuts at ';' after 40 chars, then clearing
    drops the snack from the row. The leftover can still lead the
    inbox because it is not an exact blob title.
    """
    leftover = (
        'You signed up via SignUpGenius and this message confirms '
        'your volunteer slot for the season; bring the halftime '
        'snack to the game on Sunday.'
    )
    assert len(leftover) > oneshot_digest.ONESHOT_TITLE_CHARS
    chopped = oneshot_digest._shorten_oneshot_line(leftover)
    assert 'snack' not in chopped.lower()
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', leftover)
    assert changed is True
    assert 'snack' in title.lower()
    assert 'signupgenius' not in title.lower()
    assert 'sign up confirmation' not in title.lower()
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True
    # Chopped leftover must not become the title. Leftover copy also
    # cannot lead the inbox even if shorten still produces it.
    assert ds._subject_lead_blocked(chopped, {}) is True
    assert title != chopped


def test_confirmation_split_seps_semicolon_before_period():
    """One rule: semicolon, dash, then period. Never comma."""
    seps = oneshot_digest._CONFIRMATION_SPLIT_SEPS
    assert ', ' not in seps
    assert ',' not in seps
    assert seps[0] == '; '
    period_i = seps.index('. ')
    for earlier in ('; ', ';', ' — ', ' – '):
        assert seps.index(earlier) < period_i, seps


def test_semicolon_then_period_keeps_snack_not_platitude():
    """Bugbot: leftover; snack. Have a great season. Period-first
    would promote the platitude because leftover is a substring.
    """
    desc = (
        'You signed up via SignUpGenius; bring the halftime snack to the game. '
        'Have a great season.'
    )
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    low = title.lower()
    assert 'snack' in low
    assert 'have a great season' not in low
    assert 'signupgenius' not in low
    assert 'sign up confirmation' not in low
    assert not title.lstrip().startswith('.')
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True


def test_thank_you_for_bringing_snack_is_not_a_platitude():
    """Bugbot: nicety prefix must not skip a clause that still has
    the homework. 'Thank you for bringing the snack' is the snack.
    """
    assert oneshot_digest._is_confirmation_platitude(
        'you are all set for the season') is True
    assert oneshot_digest._is_confirmation_platitude(
        "You're all set") is True
    assert oneshot_digest._is_confirmation_platitude(
        'Thank you for signing up') is True
    assert oneshot_digest._is_confirmation_platitude(
        'Thank you for bringing the snack') is False
    assert oneshot_digest._is_confirmation_platitude(
        'thanks for bringing chips and juice') is False

    desc = (
        'You signed up via SignUpGenius; thank you for bringing the snack. '
        'The game is at 2pm at the field.'
    )
    title, new_desc, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    blob = f'{title} {new_desc or ""}'.lower()
    assert 'snack' in blob
    assert 'sign up confirmation' not in title.lower()
    assert 'signupgenius' not in title.lower()


def test_nicety_before_snack_keeps_the_snack():
    """Bugbot: first '. ' clause that looks real (you're all set)
    became the headline, then description clear wiped the snack.
    """
    desc = (
        'You signed up via SignUpGenius; you are all set for the season. '
        'Bring the halftime snack to the game.'
    )
    title, new_desc, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    low = title.lower()
    rest = (new_desc or '').lower()
    assert 'snack' in low or 'snack' in rest
    assert 'all set' not in low
    assert 'sign up confirmation' not in low
    assert 'signupgenius' not in low

    desc2 = (
        "Thank you for signing up. You're all set. "
        'Bring the halftime snack to the game.'
    )
    title2, new_desc2, changed2 = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc2)
    assert changed2 is True
    low2 = title2.lower()
    rest2 = (new_desc2 or '').lower()
    assert 'snack' in low2 or 'snack' in rest2
    assert 'all set' not in low2
    assert 'sign up confirmation' not in low2


def test_comma_list_duty_keeps_chips_juice_snack():
    """Bugbot: comma must not cut leftover vs duty. chips, juice, slices
    is one snack list. A first-comma split would keep only the tail.
    """
    desc = (
        'You signed up via SignUpGenius to bring chips, juice, orange slices '
        'for the 8U Green halftime snack duty.'
    )
    title, new_desc, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    low = title.lower()
    assert 'chips' in low
    assert 'juice' in low
    assert 'orange' in low or 'slices' in low
    assert 'signupgenius' not in low
    assert 'sign up confirmation' not in low
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True


def test_period_leftover_title_does_not_start_with_dot():
    desc = (
        'Thank you for signing up. Bring the halftime snack to the game '
        'on Sunday.'
    )
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    assert not title.lstrip().startswith('.')
    assert 'snack' in title.lower()
    assert 'thank you' not in title.lower()
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True


def test_thank_you_signupgenius_peels_to_the_duty():
    desc = (
        'Thank you for signing up via SignUpGenius. '
        'Bring the halftime snack to the game.'
    )
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    assert not title.lstrip().startswith('.')
    assert 'snack' in title.lower()
    assert 'signupgenius' not in title.lower()
    assert 'thank you' not in title.lower()
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True
    assert ds._subject_lead_blocked(title, {}) is True or 'snack' in title.lower()


def test_youre_signed_up_signupgenius_peels_or_cannot_lead():
    desc = (
        "You're signed up. SignUpGenius. "
        'Bring the halftime snack to the game.'
    )
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True
    if changed:
        assert not title.lstrip().startswith('.')
        assert 'snack' in title.lower()
        assert 'signupgenius' not in title.lower()
    else:
        assert title == 'Sign Up Confirmation'
        assert ds._subject_lead_blocked(title, {'description': desc}) is True


def test_thank_you_peel_keeps_for_the_snack_duty():
    """Bugbot: leftover glue treated any remainder starting with
    'for the' / 'for your' as non-duty, so the snack never became
    the headline. Keep the real duty. Never hide.
    """
    desc = (
        'Thank you for signing up for the 8U Green halftime snack duty.'
    )
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    assert changed is True
    assert 'snack' in title.lower()
    assert 'sign up confirmation' not in title.lower()
    assert not title.lstrip().startswith('.')
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True

    yours = (
        'Thank you for signing up for your snack slot this Sunday.'
    )
    title2, _, changed2 = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', yours)
    assert changed2 is True
    assert 'snack' in title2.lower()
    assert 'sign up confirmation' not in title2.lower()


def test_thank_you_leftover_only_cannot_lead_inbox():
    desc = 'Thank you for signing up via SignUpGenius for the volunteer slot.'
    title, _, changed = oneshot_digest._promote_blob_title(
        'Sign Up Confirmation', desc)
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    assert ds._subject_lead_blocked('Sign Up Confirmation', {}) is True
    assert ds._subject_lead_blocked(title, {'description': desc}) is True
    assert ds._subject_lead_blocked(desc, {}) is True


def test_setup_steps_semicolon_keeps_the_homework():
    """A real two-part homework line is not leftover. Keep the first sentence."""
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Setup steps',
        'Complete the FMS Parent Counseling Needs Assessment for Finnley; '
        'bring a printed copy on Tuesday.',
    )
    assert changed is True
    assert 'Counseling' in title
    assert title.lower().startswith('complete')


def test_signup_confirmation_one_word_is_a_blob():
    assert oneshot_digest._is_blob_title('Signup Confirmation') is True
    assert oneshot_digest._is_blob_title('Sign-up confirmation') is True
    assert oneshot_digest._is_blob_title('Registration confirmation') is True
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Signup Confirmation',
        'Bring the halftime snack for the 8U Green game.',
    )
    assert changed is True
    assert 'halftime snack' in title.lower()


def test_confirm_the_field_trip_is_not_a_blob():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Confirm the field-trip form',
        'Submit the zoo permission slip by Friday.',
    )
    assert changed is False
    assert title == 'Confirm the field-trip form'


def test_event_row_promotes_sign_up_confirmation():
    parsed = {
        'events': [{
            'title': 'Sign Up Confirmation',
            'description': 'Bring the halftime snack to the game on Sunday.',
            'date': '2026-08-23',
        }],
        'action_items': [],
    }
    out = oneshot_digest._promote_blob_titles(
        parsed, include_store_floor=True)
    assert 'Sign Up Confirmation' not in out['events'][0]['title']
    assert 'snack' in out['events'][0]['title'].lower()


def test_setup_steps_with_org_suffix_is_still_a_blob():
    assert oneshot_digest._is_blob_title('Setup steps (Dalton)') is True
    assert oneshot_digest._is_blob_title('Setup steps (Blue Jays T-ball)') is True
    assert oneshot_digest._is_blob_title('First meeting (Breck)') is True
    assert oneshot_digest._is_blob_title('ParentSquare setup') is False


def test_empty_description_lifts_from_sublines():
    parsed = {
        'events': [],
        'action_items': [{
            'task': 'Setup steps',
            'description': '',
            'child': 'Mason',
            '_sublines': [
                {'text': 'Complete and submit the swim lesson registration form'},
                {'text': 'Complete student enrollment form via parent portal'},
            ],
        }],
    }
    out = oneshot_digest._promote_blob_titles(
        parsed, include_store_floor=True)
    task = out['action_items'][0]['task']
    assert 'Setup steps' not in task
    assert 'swim' in task.lower()
    assert len(out['action_items'][0]['_sublines']) == 2


def test_render_pass_lifts_setup_steps_off_folded_card():
    from digest_sender import DigestSender
    ds = DigestSender.__new__(DigestSender)
    rows = [{
        'task': 'Setup steps',
        'description': '',
        'child': 'Benny',
        '_sublines': [
            {'text': "Complete Benjamin Rappaport's August Schools Health Packet "
                     "(2026-27) for Dalton School"},
            {'text': "Complete child(ren)'s August Schools Health Packet"},
        ],
    }]
    out = ds._v2_promote_blob_action_titles(rows)
    assert 'Setup steps' not in out[0]['task']
    assert 'health packet' in out[0]['task'].lower() or 'dalton' in out[0]['task'].lower()


def test_coming_in_takes_the_phase_in_sentence():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Coming in (Wednesday 9/9)',
        'Phase-in drop-off at Dalton at 8:30am',
    )
    assert changed is True
    assert 'Coming in' not in title
    assert 'Dalton' in title or 'Phase-in' in title or '8:30' in title


def test_empty_coming_in_leaves_the_blob():
    title, desc, changed = oneshot_digest._promote_blob_title(
        'Coming in (Wednesday 9/9)', '')
    assert changed is False
    assert oneshot_digest._is_blob_title(title) is True


def test_fwd_prefix_stripped_from_short_headline():
    assert oneshot_digest._shorten_oneshot_line(
        "Fwd: There's Still Time to Join Us This Summer"
    ) == "There's Still Time to Join Us This Summer"
    assert oneshot_digest._shorten_oneshot_line(
        'Re: Field trip permission'
    ) == 'Field trip permission'
