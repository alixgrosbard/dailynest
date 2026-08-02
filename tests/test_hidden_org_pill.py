"""HIDDEN_ORG_PILL_ENABLED — org pill on the hidden-items review page.

Founder, 2026-08-02, reading her own /digest/hidden page: "it's hard to know
about the other items when it doesn't list the event or organization name."
The rows there are raw stored titles ("Session 2", "Week 8 Start (All
Locations)", "Week 10 End (Aug 17-21)", "2026 Fall Schedule running") and she
cannot tell which camp or school any of them belongs to.

The fix is DISPLAY ONLY: a separate org pill beside the kid pill. The title is
never mutated, so the pill cannot stutter ("Ramapo Country Day Camp: Ramapo
Green Out") and cannot eat the title's truncation budget.

What these tests pin:
  * flag OFF -> resolver returns '' for every specimen, page bytes unchanged
  * sender path, org-shaped display name
  * sender path, registered-org acronym (ecfs.org -> Ethical Culture Fieldston)
  * sender MISS -> subject fallback (a parent-forwarded thread from a personal
    gmail, where the org only exists in the subject) — load-bearing, not a nicety
  * no org resolvable at all -> NOTHING renders (never an empty pill, never
    "Unknown")
  * stutter skip when the org is already plainly in the title
  * the subject-path numeric guard (a date/session/year fragment is not an org)
  * nothing stored moves

Fixtures are realistic but invented — no real customer names or addresses.
"""

import os
import uuid

import pytest


ECFS = 'Ethical Culture Fieldston School'


def _sender(**env):
    """A DigestSender with the org caches pre-seeded, so no DB is needed for
    the pure resolver tests."""
    from digest_sender import DigestSender
    s = DigestSender.__new__(DigestSender)
    s._registered_orgs_cache = [ECFS, 'Ramaquois Day Camp']
    s._detected_camp_names_cache = []
    return s


@pytest.fixture
def flags_on(monkeypatch):
    monkeypatch.setenv('HIDDEN_ORG_PILL_ENABLED', '1')
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')


@pytest.fixture
def flags_off(monkeypatch):
    monkeypatch.delenv('HIDDEN_ORG_PILL_ENABLED', raising=False)
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')


# Real-shaped specimens from the founder's own hidden page, paired with the
# sender/subject that actually carries the org.
SPECIMENS = [
    # (title, source_sender, source_subject, expected_org, which_helper)
    (
        'Session 2',
        'Dana Whitfield <dwhitfield@ecfs.org>',
        'Summer session details',
        ECFS,
        'sender/registered-acronym',
    ),
    (
        'Week 8 Start (All Locations)',
        'Ramaquois Day Camp <camp@ramaquois.com>',
        'Week 8 begins Monday',
        'Ramaquois Day Camp',
        'sender/display-name',
    ),
    (
        'Program Start - Friday classes begin',
        'Nina Halloran <nina.halloran.demo@gmail.com>',
        'Story Time Chess Lessons for Caroline!',
        'Story Time Chess',
        'subject fallback (sender misses)',
    ),
]


# ---------- flag OFF is inert ----------------------------------------------

@pytest.mark.parametrize('title,snd,subj,expected,_helper', SPECIMENS)
def test_flag_off_resolves_nothing(flags_off, title, snd, subj, expected, _helper):
    """OFF must be byte-identical: the resolver returns '' even for specimens
    that resolve cleanly when the flag is on."""
    s = _sender()
    assert s._v2_hidden_item_org(
        {'title': title, 'source_sender': snd, 'source_subject': subj}) == ''


# ---------- both resolution paths ------------------------------------------

@pytest.mark.parametrize('title,snd,subj,expected,helper', SPECIMENS)
def test_specimen_resolves(flags_on, title, snd, subj, expected, helper):
    s = _sender()
    got = s._v2_hidden_item_org(
        {'title': title, 'source_sender': snd, 'source_subject': subj})
    assert got == expected, f'{title!r} via {helper}: got {got!r}'


def test_subject_fallback_is_load_bearing(flags_on):
    """A parent-forwarded thread from a personal gmail: the sender resolves to
    nothing, so without the subject fallback there would be no pill at all."""
    s = _sender()
    item = {
        'title': 'Program Start - Friday classes begin',
        'source_sender': 'Nina Halloran <nina.halloran.demo@gmail.com>',
        'source_subject': 'Story Time Chess Lessons for Caroline!',
    }
    assert s._v2_extract_org_name(item['source_sender']) == ''   # sender misses
    assert s._v2_hidden_item_org(item) == 'Story Time Chess'      # subject saves it


def test_action_row_uses_subject_only(flags_on):
    """action_items has no source_sender column, so an action can only ever
    resolve through the subject. Pin it so the actions half isn't dead."""
    s = _sender()
    assert s._v2_hidden_item_org({
        'task': 'Sign the form',
        'source_subject': 'Story Time Chess Lessons for Caroline!',
    }) == 'Story Time Chess'


# ---------- no org at all: render NOTHING -----------------------------------

@pytest.mark.parametrize('item', [
    {'title': 'Week 10 End (Aug 17-21)'},
    {'title': 'Week 10 End (Aug 17-21)', 'source_sender': None,
     'source_subject': None},
    {'title': 'Week 7 Ends', 'source_sender': '', 'source_subject': ''},
    # generic/automated sender + a subject that collapses to nothing
    {'title': 'Week 7 Ends', 'source_sender': 'noreply@ramaquois.com',
     'source_subject': 'Reminder'},
])
def test_no_org_resolvable_renders_nothing(flags_on, item):
    """59 rows fleet-wide have source_sender AND source_subject both NULL. An
    empty pill (or "Unknown") is worse than no pill."""
    assert _sender()._v2_hidden_item_org(item) == ''


# ---------- stutter skip ----------------------------------------------------

@pytest.mark.parametrize('title', [
    'Ramaquois Green Out',
    'First day at Ramaquois',
])
def test_stutter_skip_when_org_already_in_title(flags_on, title):
    s = _sender()
    item = {'title': title,
            'source_sender': 'Ramaquois Day Camp <camp@ramaquois.com>',
            'source_subject': ''}
    assert s._v2_extract_org_name(item['source_sender']) == 'Ramaquois Day Camp'
    assert s._v2_hidden_item_org(item) == ''


def test_no_stutter_skip_when_title_shares_only_generic_words(flags_on):
    """'Day'/'Camp' are generic org-type words and must not count as proof the
    org is already named — otherwise nearly every camp row loses its pill."""
    s = _sender()
    assert s._v2_hidden_item_org({
        'title': 'Water Day',
        'source_sender': 'Ramaquois Day Camp <camp@ramaquois.com>',
        'source_subject': '',
    }) == 'Ramaquois Day Camp'


# ---------- subject-path numeric guard --------------------------------------

@pytest.mark.parametrize('subject', [
    'Re: Announcing our 2026 Fall UWS Schedule!',   # -> 'Announcing Our 2026 Fall UWS'
    'Fwd: Week 10 End (Aug 17-21)',                 # -> 'Week 10 End (aug 17-21)'
    'Summer 2026 Session 2 Details',                # -> 'Summer 2026'
])
def test_subject_date_fragments_are_not_orgs(flags_on, subject):
    """_v2_org_from_subject was tuned for one narrow caller and happily returns
    date/session/year fragments on ordinary subjects. Those are WRONG orgs, so
    a digit in a subject-derived candidate drops the pill."""
    s = _sender()
    assert s._v2_org_from_subject(subject)           # the raw helper does return one
    assert s._v2_subject_org_for_label(subject) == ''
    assert s._v2_hidden_item_org(
        {'title': '2026 Fall Schedule running', 'source_sender': '',
         'source_subject': subject}) == ''


def test_numeric_guard_does_not_touch_the_sender_path(flags_on):
    """A numeral can be the real name on the sender path ('PS 87'), where the
    registered-org / curated / display-name tiers are already high-precision."""
    s = _sender()
    s._registered_orgs_cache = ['PS 87 Elementary']
    assert s._v2_hidden_item_org({
        'title': 'Session 2',
        'source_sender': 'PS 87 Elementary <office@ps87elementary.example>',
        'source_subject': '',
    }) == 'PS 87 Elementary'


# ---------- fail-open -------------------------------------------------------

def test_resolver_failure_is_silent(flags_on):
    s = _sender()

    def boom(*a, **k):
        raise RuntimeError('org lookup exploded')

    s._v2_extract_org_name = boom
    assert s._v2_hidden_item_org({'title': 'Session 2',
                                  'source_sender': 'x <a@b.org>'}) == ''


# ---------- the page itself -------------------------------------------------

def _seed_hidden_event(db, uid, title, sender, subject):
    eid = str(uuid.uuid4())
    db.add_pending_event(
        event_id=eid, title=title, start_time='2026-08-14', end_time=None,
        description='', all_day=True, child_name='Nora',
        source_email_id='gmail-%s' % eid[:8], source_subject=subject,
        source_sender=sender, user_id=uid, memory_type='durable',
        activity_type='camp', priority=False,
    )
    db.mark_event_hidden(uid, eid, 'family_noise')
    return eid


def _hidden_page(client, uid):
    from digest_sender import signed_hidden_review_url
    url = signed_hidden_review_url('http://localhost', uid)
    return client.get(url.replace('http://localhost', ''))


def _setup_page_user(monkeypatch):
    monkeypatch.setenv('SECRET_KEY', 'test-secret-key')
    from database import Database
    db = Database()
    uid = db.create_user('hiddenorg@example.com', 'g-hiddenorg', 'Hidden Org')
    db.add_child(uid, 'Nora', school=ECFS)
    return db, uid


def test_page_shows_org_pill_when_flag_on(client, monkeypatch):
    monkeypatch.setenv('HIDDEN_ORG_PILL_ENABLED', '1')
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    db, uid = _setup_page_user(monkeypatch)
    _seed_hidden_event(db, uid, 'Session 2',
                       'Dana Whitfield <dwhitfield@ecfs.org>',
                       'Summer session details')
    resp = _hidden_page(client, uid)
    assert resp.status_code == 200
    html = resp.get_data(as_text=True)
    assert 'Session 2' in html                # title unchanged, never prefixed
    assert ECFS in html                       # org rendered as its own field
    assert f'{ECFS}: Session 2' not in html   # NOT a title prefix
    assert '#DCE7FB' in html                  # BRAND.md Blue Soft pill bg


def test_page_is_unchanged_when_flag_off(client, monkeypatch):
    """OFF is byte-identical: same page, no org anywhere, no org pill markup."""
    monkeypatch.delenv('HIDDEN_ORG_PILL_ENABLED', raising=False)
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    db, uid = _setup_page_user(monkeypatch)
    _seed_hidden_event(db, uid, 'Session 2',
                       'Dana Whitfield <dwhitfield@ecfs.org>',
                       'Summer session details')
    html = _hidden_page(client, uid).get_data(as_text=True)
    assert 'Session 2' in html
    assert ECFS not in html
    assert '#DCE7FB' not in html


def test_page_renders_no_pill_when_no_org(client, monkeypatch):
    """A row with no resolvable org gets no pill markup at all."""
    monkeypatch.setenv('HIDDEN_ORG_PILL_ENABLED', '1')
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    db, uid = _setup_page_user(monkeypatch)
    _seed_hidden_event(db, uid, 'Week 10 End (Aug 17-21)', '', '')
    html = _hidden_page(client, uid).get_data(as_text=True)
    assert 'Week 10 End (Aug 17-21)' in html
    assert '#DCE7FB' not in html              # no org pill markup emitted
    assert 'Unknown' not in html


def test_page_writes_nothing(client, monkeypatch):
    """DISPLAY ONLY. Rendering the page must not move a single stored byte on
    the hidden rows."""
    monkeypatch.setenv('HIDDEN_ORG_PILL_ENABLED', '1')
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    db, uid = _setup_page_user(monkeypatch)
    eid = _seed_hidden_event(db, uid, 'Session 2',
                             'Dana Whitfield <dwhitfield@ecfs.org>',
                             'Summer session details')

    def snapshot():
        with db._connection() as conn:
            cur = conn.cursor()
            cur.execute('SELECT * FROM pending_events WHERE event_id = ?', (eid,))
            return tuple(cur.fetchone())

    before = snapshot()
    assert _hidden_page(client, uid).status_code == 200
    assert snapshot() == before


# ---------- the digest email's Hidden footer phrase -------------------------

def test_footer_phrase_gains_subject_fallback_only_when_on(monkeypatch):
    s = _sender()
    item = {'hidden_reason': 'family_noise', 'source_sender': '',
            'source_subject': 'Story Time Chess Lessons for Caroline!'}

    monkeypatch.delenv('HIDDEN_ORG_PILL_ENABLED', raising=False)
    assert s._v2_hidden_reason_phrase(item) == 'general school news'

    monkeypatch.setenv('HIDDEN_ORG_PILL_ENABLED', '1')
    assert s._v2_hidden_reason_phrase(item) == \
        'general news from Story Time Chess'


def test_footer_phrase_sender_path_unchanged_when_off(monkeypatch):
    """The pre-existing sender-derived phrase must not regress with the flag
    off — only the subject fallback is new."""
    monkeypatch.delenv('HIDDEN_ORG_PILL_ENABLED', raising=False)
    monkeypatch.setenv('PROGRAM_PREFIX_ENABLED', '1')
    s = _sender()
    assert s._v2_hidden_reason_phrase({
        'hidden_reason': 'marketing',
        'source_sender': 'Ramaquois Day Camp <camp@ramaquois.com>',
        'source_subject': '',
    }) == 'a promo from Ramaquois Day Camp'


# ---------- the DB read the page uses ---------------------------------------

def test_get_event_senders_is_read_only(temp_db):
    uid = temp_db.create_user('senders@example.com', 'g-senders', 'S')
    eid = _seed_hidden_event(temp_db, uid, 'Session 2',
                             'Dana Whitfield <dwhitfield@ecfs.org>', 'subj')
    other = temp_db.create_user('other@example.com', 'g-other', 'O')
    assert temp_db.get_event_senders(uid, [eid]) == {
        eid: 'Dana Whitfield <dwhitfield@ecfs.org>'}
    # scoped to the owner
    assert temp_db.get_event_senders(other, [eid]) == {}
    # degenerate inputs fail open
    assert temp_db.get_event_senders(uid, []) == {}
    assert temp_db.get_event_senders('', [eid]) == {}
    assert temp_db.get_event_senders(uid, ['no-such-event']) == {}


def test_hidden_items_query_shape_unchanged(temp_db):
    """get_event_senders exists precisely so get_hidden_items_for_user_since's
    returned shape does NOT grow a source_sender key — that dict also feeds the
    digest's Hidden footer, whose phrase reads 'source_sender'."""
    uid = temp_db.create_user('shape@example.com', 'g-shape', 'S')
    _seed_hidden_event(temp_db, uid, 'Session 2', 'a@b.org', 'subj')
    row = temp_db.get_hidden_items_for_user_since(uid, '2000-01-01')['events'][0]
    assert 'source_sender' not in row
