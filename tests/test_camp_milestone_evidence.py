"""The Sep 4 "Ramapo Country Day Camp: last day" that no email stated.

Alix 2026-08-26, on her own 8:16am letter: "this is wrong. it is made
up. the last day of camp was last week and I don't know where you would
have gotten this sept 4 date."

Everything in SOURCE_BODY below is real text, copied out of the Gmail
message that row's own "See email" link resolves to (`1a0394d6f9da83b0`,
from `alixgrosbard+cc@gmail.com`, subject "Your Day Ahead 08/25/2026").
That email is why this is an invention and not a stale row: it never
says Ramapo, it never says a camp last day, and its only September 4 is
an ECFS photo-ID deadline. The writer fused three of its unrelated
parts into one dated claim.
"""
import os

import pytest

import camp_milestone_evidence as cme
import oneshot_digest


# Verbatim from Gmail 1a0394d6f9da83b0. The "ends" language the writer
# borrowed, and the Sep 4 it borrowed, sit three sentences apart.
SOURCE_BODY = (
    "Jack: Basketball League season ends today. "
    "Lucie & Jack: Summer session ends for NYC Elite Gymnastics. "
    "John: Breck Night at Target Field. "
    "Upcoming school and household logistics. "
    "ECFS: Submit mandatory Parent ID photos by Fri, Sep 4 for "
    "building access. "
    "Lawson-Fenning: Pickup for the side table is coordinated for the "
    "week of Mon, Sep 7."
)

SOURCE_EMAIL = {
    'gmail_id': '1a0394d6f9da83b0',
    'sender': 'alixgrosbard+cc@gmail.com',
    'subject': 'Your Day Ahead 08/25/2026',
    'body': SOURCE_BODY,
}

# children.camp as she typed it.
CHILDREN = [
    {'name': 'Jack', 'camp': 'Ramapo Country Day Camp'},
    {'name': 'Lucie', 'camp': 'Ramapo Country Day Camp'},
]


def _shipped_row():
    """The row as it rendered, fields and all."""
    return {
        'title': 'Ramapo Country Day Camp: last day',
        'date': '2026-09-04',
        'child': 'Jack',
        'description': 'Last day of Summer Camp 2026.',
        'source_subject': 'Your Day Ahead 08/25/2026',
        'gmail_id': '1a0394d6f9da83b0',
    }


def _findings(parsed, children=CHILDREN, emails=(SOURCE_EMAIL,)):
    return cme.findings(
        parsed, children, list(emails),
        oneshot_digest.text_names_org, oneshot_digest._is_store_floor)


@pytest.fixture
def guard_on(monkeypatch):
    monkeypatch.setenv('ONESHOT_CAMP_MILESTONE_EVIDENCE', '1')


@pytest.fixture
def guard_off(monkeypatch):
    monkeypatch.delenv('ONESHOT_CAMP_MILESTONE_EVIDENCE', raising=False)


# ---------------------------------------------------------------- the bug

def test_source_email_really_never_names_the_camp():
    """The premise of the whole guard, pinned so it cannot rot."""
    assert 'ramapo' not in SOURCE_BODY.lower()
    assert 'last day' not in SOURCE_BODY.lower()
    assert 'Sep 4' in SOURCE_BODY  # the date it borrowed IS in there


def test_the_shipped_row_loses_its_date(guard_on):
    out = _findings({'events': [_shipped_row()], 'action_items': []})
    assert len(out) == 1
    assert out[0]['action'] == 'undate'
    assert out[0]['cls'] == 'camp_milestone_unevidenced'
    assert out[0]['kind'] == 'event'
    assert out[0]['idx'] == 0
    assert 'Ramapo Country Day Camp' in out[0]['reason']


def test_undate_keeps_the_row_and_drops_the_calendar_date(guard_on):
    """End to end through the real apply path: the row survives, the
    Friday does not."""
    parsed = {'events': [_shipped_row()], 'action_items': []}
    flags = _findings(parsed)
    oneshot_digest.apply_check_actions(parsed, flags)
    assert len(parsed['events']) == 1, 'the row must never be removed'
    row = parsed['events'][0]
    assert row['title'] == 'Ramapo Country Day Camp: last day'
    assert not row.get('date'), 'the invented Friday must be gone'
    assert row.get('_check_undated')


def test_the_rows_own_description_cannot_vouch_for_it(guard_on):
    """The description says "Last day of Summer Camp 2026." and the
    model wrote it. Evidence is the email, so this still undates."""
    row = _shipped_row()
    row['description'] = 'Last day of Ramapo Country Day Camp 2026.'
    row['source_subject'] = 'Ramapo Country Day Camp: last day'
    out = _findings({'events': [row]})
    assert len(out) == 1, 'model-written fields are not evidence'


# ------------------------------------------------------- the flag is a flag

def test_off_finds_nothing(guard_off):
    assert _findings({'events': [_shipped_row()]}) == []


def test_off_still_says_what_it_would_have_done(guard_off, capsys):
    """Read before you flip. OFF changes no letter bytes but sizes the
    class, the same as the membership-org and promotion-gate shadows."""
    parsed = {'events': [_shipped_row()]}
    assert _findings(parsed) == []
    out = capsys.readouterr().out
    assert 'SHADOW' in out
    assert 'candidates=1' in out
    assert 'would_undate=1' in out
    assert parsed['events'][0]['date'] == '2026-09-04', \
        'shadow must not touch the row'


def test_off_is_silent_when_there_is_nothing_to_say(guard_off, capsys):
    row = _shipped_row()
    row['title'] = 'Ramapo Country Day Camp: Water Day'
    assert _findings({'events': [row]}) == []
    assert 'camp-milestone' not in capsys.readouterr().out


# ------------------------------------------------- rows that must keep dates

def test_a_real_ramapo_last_day_email_keeps_its_date(guard_on):
    """Ramapo's actual last day, Fri 2026-08-21. The camp wrote it, so
    the row is traceable and nothing happens."""
    real = {
        'gmail_id': 'aa11bb22',
        'sender': 'info@ramapocountrydaycamp.com',
        'subject': 'No camp today',
        'body': 'Tomorrow is the last day of camp at Ramapo Country '
                'Day Camp. Buses run on the normal schedule.',
    }
    row = _shipped_row()
    row['date'] = '2026-08-21'
    row['gmail_id'] = 'aa11bb22'
    assert _findings({'events': [row]}, emails=(real,)) == []


def test_last_day_to_register_is_a_deadline_not_a_session_end(guard_on):
    row = _shipped_row()
    row['title'] = 'Ramapo Country Day Camp: last day to register'
    assert _findings({'events': [row]}) == []


def test_a_schools_last_day_of_school_is_never_touched(guard_on):
    """Not a roster camp, so not this guard's business — those dates
    come off a published calendar."""
    row = _shipped_row()
    row['title'] = 'Ethical Culture Fieldston School: last day of school'
    assert _findings({'events': [row]}) == []


def test_an_untraceable_row_is_left_alone(guard_on, capsys):
    """No cited email, or one that aged out of the window. We cannot
    read silence we cannot see."""
    row = _shipped_row()
    row['gmail_id'] = ''
    assert _findings({'events': [row]}) == []
    assert 'untraceable' in capsys.readouterr().out


def test_a_stored_row_is_skipped(guard_on):
    """Store-floor dates came from 1.0's store, like every other
    detector."""
    row = _shipped_row()
    row['_from_store'] = True
    assert _findings({'events': [row]}) == []


def test_an_undated_row_has_nothing_to_drop(guard_on):
    row = _shipped_row()
    row['date'] = ''
    assert _findings({'events': [row]}) == []


def test_a_family_with_no_typed_camp_is_untouched(guard_on):
    assert _findings({'events': [_shipped_row()]},
                     children=[{'name': 'Jack', 'camp': ''}]) == []


# ------------------------------------------------------------ action rows

def test_an_action_row_undates_too(guard_on):
    parsed = {'events': [], 'action_items': [{
        'task': 'Ramapo Country Day Camp: last day',
        'deadline': '2026-09-04',
        'gmail_id': '1a0394d6f9da83b0',
    }]}
    out = _findings(parsed)
    assert len(out) == 1 and out[0]['kind'] == 'action'
    oneshot_digest.apply_check_actions(parsed, out)
    assert len(parsed['action_items']) == 1
    assert not parsed['action_items'][0].get('deadline')


# ------------------------------------------------------------- blast radius

@pytest.mark.parametrize('title,camp', [
    # jpkafenbaum, 2026-08-25/26
    ('Endless Summer Camp: last day', 'Endless Summer Camp'),
    ('Central Synagogue Summer Camp Session 13: last day',
     'Central Synagogue Summer Camp'),
    ('Kids In Sports: Family Camp, Michigan: last day',
     'Kids In Sports Family Camp'),
])
def test_same_shape_in_other_families(guard_on, title, camp):
    """The "<Camp>: last day" shape appeared across several letters the
    same mornings. Any of them whose cited email does not name the camp
    undates on the same rule."""
    row = _shipped_row()
    row['title'] = title
    out = _findings({'events': [row]},
                    children=[{'name': 'Kid', 'camp': camp}])
    assert len(out) == 1 and out[0]['action'] == 'undate'


# ---------------------------------------------------------------- plumbing

def test_wired_into_the_detector_registry(guard_on):
    """The wrapper the 2.0 run calls, with the real comparators."""
    out = oneshot_digest.camp_milestone_unevidenced_findings(
        {'events': [_shipped_row()]}, CHILDREN, [SOURCE_EMAIL])
    assert len(out) == 1 and out[0]['action'] == 'undate'


def test_wrapper_fails_open_on_bad_input(guard_on):
    assert oneshot_digest.camp_milestone_unevidenced_findings(
        None, None, None) == []


def test_undate_is_a_safe_action():
    """A finding this guard emits may never remove a row."""
    assert 'undate' in oneshot_digest.CHECK_SAFE_ACTIONS
    assert 'undate' not in ('hide', 'fold')


def test_flag_is_registered_for_admin_flags():
    src = open(
        os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), 'web_server.py'),
        encoding='utf-8').read()
    assert "('ONESHOT_CAMP_MILESTONE_EVIDENCE', 'bool', None)" in src


# ------------------------------------- the payoff, in rendered HTML bytes

def test_rendered_html_loses_the_friday_and_the_calendar_button(guard_on):
    """The whole point: no fake Friday, and no + Calendar next to it.
    Renders through the real DigestSender the 2.0 letter uses."""
    import shutil
    import sys
    import tempfile
    from datetime import datetime
    from unittest.mock import MagicMock

    sys.path.insert(0, os.path.dirname(os.path.dirname(
        os.path.abspath(__file__))))
    from database import Database
    from digest_sender import DigestSender

    tmp = tempfile.mkdtemp()
    try:
        db = Database(db_path=os.path.join(tmp, 'camp_milestone.db'))
        uid = db.create_user('alixgrosbard@gmail.com', 'g-cm', 'Alix')
        s = DigestSender(gmail_client=MagicMock(),
                         base_url='https://dailynest.io',
                         database=db, user_id=uid)
        s._use_v2_layout = True
        s._oneshot_read_only = True
        s._render_variant = 'new'
        s._force_layout_refresh = True
        s._force_todo_surface = True
        s._force_static_digest_body = True
        s._v2_local_now_cache = datetime(2026, 8, 26, 7, 0)

        def _html(parsed):
            return s._generate_html_v2(parsed, 'Alix')

        before = _html({'summary': '', 'events': [_shipped_row()],
                        'action_items': [], 'coming_up': []})
        assert 'Ramapo Country Day Camp: last day' in before
        assert 'Sep 4' in before
        from bs4 import BeautifulSoup
        from urllib.parse import urlparse, parse_qs
        calendar = next(anchor for anchor in BeautifulSoup(before, 'html.parser').find_all('a')
                        if anchor.get_text() == '+Calendar')
        target = urlparse(calendar['href'])
        assert target.netloc == 'calendar.google.com'
        assert parse_qs(target.query)['action'] == ['TEMPLATE']

        parsed = {'summary': '', 'events': [_shipped_row()],
                  'action_items': [], 'coming_up': []}
        oneshot_digest.apply_check_actions(parsed, _findings(parsed))
        after = _html(parsed)

        assert 'Ramapo Country Day Camp: last day' in after, \
            'the row must still be in the letter'
        assert 'Sep 4' not in after, 'the invented Friday must be gone'
        # The button stays (every undated row keeps one, same as a stale
        # camp week) but it can no longer carry a day. Before, its href
        # ended `dates=20260904%2F20260905`, which is what put a made-up
        # Friday one tap from her real calendar.
        assert 'dates=2026' in before
        assert 'dates=2026' not in after, \
            'the calendar link must not prefill a date no email states'
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
