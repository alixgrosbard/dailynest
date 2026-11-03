"""Paid-quality floors on Digest 2.0 normalize. Offline, no model."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import oneshot_digest
import oneshot_xai_compare as cmp


def test_prek_orientation_family_relabels_to_lucie():
    data = {
        'events': [{
            'title': 'ECFS: Pre-K Orientation',
            'date': '2026-09-09', 'time': '9:00 AM',
            'child': 'Family',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Lucie'


def test_handbook_stays_family():
    data = {
        'events': [],
        'action_items': [{
            'task': 'Sign the ECFS Handbook Attestation',
            'child': 'Family',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['child'] == 'Family'


def test_picnic_rsvp_stays_undated():
    # PR 704's rule, applied to the older (non one-brain) mode too: an RSVP
    # with no stated due date stays undated. It used to borrow the picnic's
    # day, which printed "RSVP due Sep 8" for a reply nobody asked for by
    # then. The event keeps its date.
    data = {
        'events': [{
            'title': 'ECFS Welcome Picnic',
            'date': '2026-09-08', 'child': 'Lucie',
        }],
        'action_items': [{
            'task': 'RSVP to the Welcome Picnic',
            'child': 'Lucie',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['deadline'] is None
    assert out['events'][0]['date'] == '2026-09-08'


def test_ambiguous_rsvp_stays_undated():
    data = {
        'events': [
            {'title': 'Welcome Picnic', 'date': '2026-09-08', 'child': 'Lucie'},
            {'title': 'Link Family picnic', 'date': '2026-09-12',
             'child': 'Lucie'},
        ],
        'action_items': [{
            'task': 'RSVP to the picnic',
            'child': 'Lucie',
        }],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['action_items'][0]['deadline'] is None


def test_two_grade_title_does_not_guess():
    data = {
        'events': [{
            'title': 'Pre-K and 1st Grade Family Night',
            'date': '2026-09-12', 'child': 'Family',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Family'


def test_wrong_sibling_on_unique_grade_relabels_to_lucie():
    data = {
        'events': [{
            'title': 'Pre-K Orientation',
            'date': '2026-09-09', 'child': 'Jack',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Lucie'


def test_named_kid_on_ungraded_title_stays():
    data = {
        'events': [{
            'title': 'NY Empire Baseball: first practice',
            'date': '2026-09-02', 'child': 'Jack',
        }],
        'action_items': [],
    }
    out = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    assert out['events'][0]['child'] == 'Jack'


def test_recover_soccer_stars_from_trailing_if_you_have_not():
    data = {
        'events': [{
            'title': 'NY Empire Baseball: first practice',
            'date': '2026-09-02', 'child': 'Jack',
        }],
        'action_items': [],
    }
    parsed = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    parsed = oneshot_digest.recover_unfinished_signups(
        parsed, cmp.KEEP_EMAILS, cmp.ALIX_KIDS)
    blob = ' '.join(a['task'].lower() for a in parsed['action_items'])
    assert 'soccer' in blob and 'stars' in blob
    assert parsed['action_items'][0]['child'] == 'Jack'


def test_recover_does_not_duplicate_existing_soccer_todo():
    data = {
        'events': [],
        'action_items': [{
            'task': 'Register Jack for Soccer Stars fall league',
            'child': 'Jack',
        }],
    }
    parsed = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    parsed = oneshot_digest.recover_unfinished_signups(
        parsed, cmp.KEEP_EMAILS, cmp.ALIX_KIDS)
    soccer = [a for a in parsed['action_items']
              if 'soccer' in (a.get('task') or '').lower()]
    assert len(soccer) == 1


def test_recover_empire_wednesday_class_without_inventing_a_date():
    emails = [{
        'gmail_id': '19fb8ea802364adf',
        'sender': 'empire@newyorkempirebaseball.org',
        'subject': 'Re: Jack Grosbard fall',
        'body': (
            "Hi Alix Thanks for reaching out - I just canceled Jack's weekend "
            "registrations so you should see that back on your card in 2-3 "
            "business days. He's more than welcome to remain in the Wednesday "
            "class and we do pick up from Ethical Culture. We'll be sending "
            "more information about school pickups in the middle of August."
        ),
    }]
    parsed = oneshot_digest._normalize_parsed(
        {'events': [], 'action_items': []}, cmp.ALIX_KIDS)
    out = oneshot_digest.recover_standing_class_events(
        parsed, emails, cmp.ALIX_KIDS)
    balls = [e for e in out['events']
             if 'baseball' in (e.get('title') or '').lower()]
    assert len(balls) == 1
    assert balls[0]['child'] == 'Jack'
    assert balls[0]['date'] is None
    assert 'empire' in (balls[0]['title'] or '').lower()


def test_recover_empire_does_not_duplicate_existing_event():
    emails = [{
        'sender': 'empire@newyorkempirebaseball.org',
        'subject': 'Re: Jack Grosbard fall',
        'body': (
            "He's more than welcome to remain in the Wednesday class "
            "and we do pick up from Ethical Culture. Jack is all set."
        ),
    }]
    parsed = oneshot_digest._normalize_parsed({
        'events': [{
            'title': 'NY Empire: Wednesday after-school baseball',
            'date': None, 'child': 'Jack',
        }],
        'action_items': [],
    }, cmp.ALIX_KIDS)
    out = oneshot_digest.recover_standing_class_events(
        parsed, emails, cmp.ALIX_KIDS)
    balls = [e for e in out['events']
             if 'baseball' in (e.get('title') or '').lower()
             or 'empire' in (e.get('title') or '').lower()]
    assert len(balls) == 1


def test_recover_thursday_ballet_without_inventing_a_date():
    emails = [{
        'gmail_id': 'ballet-thursday-1',
        'sender': 'studio@balletnyc.org',
        'subject': 'Re: Lucie Thursday class',
        'body': (
            "Hi Alix, Lucie is more than welcome to remain in the Thursday "
            "ballet class. We'll send the fall calendar next week."
        ),
    }]
    parsed = oneshot_digest._normalize_parsed(
        {'events': [], 'action_items': []}, cmp.ALIX_KIDS)
    out = oneshot_digest.recover_standing_class_events(
        parsed, emails, cmp.ALIX_KIDS)
    dances = [e for e in out['events']
              if 'ballet' in (e.get('title') or '').lower()]
    assert len(dances) == 1
    assert dances[0]['child'] == 'Lucie'
    assert dances[0]['date'] is None
    assert 'thursday' in (dances[0]['title'] or '').lower()


def test_recover_skips_pta_wednesday_class_with_no_activity():
    emails = [{
        'sender': 'pta@ecfs.org',
        'subject': 'Wednesday class parents',
        'body': (
            "Please remain after Wednesday class for a short PTA meeting "
            "in the cafeteria. Jack's teacher will be there."
        ),
    }]
    parsed = oneshot_digest._normalize_parsed(
        {'events': [], 'action_items': []}, cmp.ALIX_KIDS)
    out = oneshot_digest.recover_standing_class_events(
        parsed, emails, cmp.ALIX_KIDS)
    assert out['events'] == []


def test_recover_skips_empire_last_chance_blast():
    emails = [{
        'sender': 'newyorkempirebaseball.mailer@leagueapps.com',
        'subject': 'New York Empire Fall Baseball - Last Chance to Signup!',
        'body': (
            'New York Empire Fall Baseball is nearly full - last chance to '
            'sign up now! Fall After School Baseball: weekly training for '
            'ages 5-12. Classes are daily from 3:30-4:30 or 4:30-5:30.'
        ),
    }]
    parsed = oneshot_digest._normalize_parsed(
        {'events': [], 'action_items': []}, cmp.ALIX_KIDS)
    out = oneshot_digest.recover_standing_class_events(
        parsed, emails, cmp.ALIX_KIDS)
    assert out['events'] == []


def test_recover_skips_if_interested_civic():
    data = {'events': [], 'action_items': []}
    parsed = oneshot_digest._normalize_parsed(data, cmp.ALIX_KIDS)
    parsed = oneshot_digest.recover_unfinished_signups(
        parsed, cmp.JUNK_EMAILS, cmp.ALIX_KIDS)
    assert parsed['action_items'] == []
    assert oneshot_digest._is_weak_todo(
        'Register Jack for Soccer Stars if you have not') is False
    assert oneshot_digest._is_weak_todo(
        'If interested in running for City Council') is True


def test_prompt_keeps_unfinished_registration():
    p = oneshot_digest.build_oneshot_prompt(
        cmp.ALIX_USER, cmp.ALIX_KIDS, cmp.KEEP_EMAILS, cmp.TODAY_ISO)
    assert 'if you have not already' in p
    assert 'blank beats the wrong name' in p
    assert 'this family usually' in p


def test_other_family_naming_drops_classmate_bar_mitzvah_stays():
    parsed = {
        'events': [
            {'title': 'Abigail Brooke Silverstone Naming Ceremony',
             'date': '2026-09-18', 'child': 'Family'},
            {'title': "Oliver's Bar Mitzvah",
             'date': '2026-10-10', 'child': 'Mason'},
        ],
        'action_items': [
            {'task': "RSVP to Oliver's Bar Mitzvah", 'child': 'Mason'},
        ],
    }
    out = oneshot_digest.apply_other_family_ceremonies(
        parsed, cmp.JORDAN_KIDS)
    titles = ' '.join(e['title'] for e in out['events'])
    assert 'Naming Ceremony' not in titles
    assert 'Bar Mitzvah' in titles
    assert out['action_items'][0]['task'].lower().startswith('rsvp')


def test_model_check_off_when_grok_on(monkeypatch):
    monkeypatch.delenv('ONESHOT_XAI_ENABLED', raising=False)
    assert oneshot_digest.model_check_enabled() is True
    monkeypatch.setenv('ONESHOT_XAI_ENABLED', '1')
    assert oneshot_digest.model_check_enabled() is False
