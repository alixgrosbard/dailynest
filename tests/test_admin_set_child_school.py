"""/admin/set-child-school — write the school we found onto the roster.

We can read a family's own mail and work out which school a kid attends, and
until this endpoint there was nowhere to put the answer: a stored school
calendar is joined to a family by the exact children.school string (via
school_calendar.school_key), so knowing the school bought nothing.

Blocked on this: Sarah Bober (McKinney ISD), Jenna Wood (Manhasset Public
Schools), Dana Lever (The Leffell School), Tim Jason (Valle Lindo — his roster
says the useless word "elementary"), Grace Ormond (Avenues), Danielle Aaron
(Packer Collegiate).

These tests pin the safety properties: dry by default, one NAMED child (a
parent with three kids at three schools must not have all three overwritten),
junk refused by the same test the rest of the system uses, never blanks, and
the response tells the caller whether this write connected the family to a
calendar we already hold.
"""
import pytest

import school_calendar
import web_server


@pytest.fixture()
def client(monkeypatch):
    monkeypatch.setenv('ADMIN_KEY', 'test-admin-key')
    web_server.app.config['TESTING'] = True
    with web_server.app.test_client() as c:
        yield c


class _FakeDB:
    """Only the reads/writes this endpoint makes."""

    def __init__(self, user=None, children=None, calendars=None, events=None):
        self._user = user
        self._children = [dict(c) for c in (children or [])]
        self._calendars = dict(calendars or {})   # school_key -> calendar row
        self._events = dict(events or {})         # calendar_id -> event rows
        self.updates = []

    def get_user_by_email(self, email):
        return self._user

    def get_user_children(self, user_id):
        return [dict(c) for c in self._children]

    def update_child(self, child_id, stamp_grade_confirmed=False, **kw):
        self.updates.append((child_id, kw))
        for c in self._children:
            if c['id'] == child_id:
                c.update(kw)
        return True

    def get_school_calendar_by_key(self, school_key, user_id=None):
        cal = self._calendars.get(school_key)
        return dict(cal) if cal else None

    def get_school_calendar_events(self, calendar_id, start=None, end=None,
                                   kinds=None):
        rows = self._events.get(calendar_id, [])
        out = []
        for r in rows:
            if start and r['date'] < start:
                continue
            if kinds and r.get('kind') not in set(kinds):
                continue
            out.append(dict(r))
        return out


USER = {'id': 'u1', 'email': 'sarahbober@gmail.com'}
# Sarah's three kids, one blank school each.
THREE_KIDS = [
    {'id': 'c1', 'name': 'Bodie', 'school': ''},
    {'id': 'c2', 'name': 'Hayes', 'school': ''},
    {'id': 'c3', 'name': 'Nash', 'school': ''},
]


def _install(monkeypatch, db):
    monkeypatch.setattr(web_server, 'Database', lambda *a, **k: db)


def _url(**params):
    parts = ['key=test-admin-key']
    for k, v in params.items():
        parts.append(f'{k}={v}')
    return ('/admin/set-child-school/sarahbober@gmail.com?'
            + '&'.join(parts))


# --- the key gate ---------------------------------------------------------

def test_missing_key_is_404(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get('/admin/set-child-school/sarahbober@gmail.com'
                   '?name=Bodie&school=McKinney%20ISD&execute=1')
    assert r.status_code == 404
    assert db.updates == []


def test_wrong_key_is_404(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get('/admin/set-child-school/sarahbober@gmail.com'
                   '?key=nope&name=Bodie&school=McKinney%20ISD&execute=1')
    assert r.status_code == 404
    assert db.updates == []


def test_unset_admin_key_fails_closed(client, monkeypatch):
    """A missing ADMIN_KEY env var must 404, not accept an empty key."""
    monkeypatch.delenv('ADMIN_KEY', raising=False)
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get('/admin/set-child-school/sarahbober@gmail.com'
                   '?key=&name=Bodie&school=McKinney%20ISD&execute=1')
    assert r.status_code == 404
    assert db.updates == []


# --- dry by default -------------------------------------------------------

def test_dry_run_writes_nothing(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD'))
    assert r.status_code == 200
    body = r.get_json()
    assert body['dry_run'] is True
    assert db.updates == []
    # It says exactly what would change, and the key it will resolve to.
    assert body['would_store'] == 'McKinney ISD'
    assert body['school_key'] == 'mckinney-isd'
    assert body['children'] == [{
        'child_id': 'c1', 'name': 'Bodie', 'before_school': '',
        'would_store': 'McKinney ISD', 'changes': True,
    }]


def test_dry_run_names_only_the_named_child(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    body = client.get(_url(name='Hayes', school='McKinney%20ISD')).get_json()
    assert [c['name'] for c in body['children']] == ['Hayes']


# --- execute writes exactly the named child ------------------------------

def test_execute_writes_only_the_named_child(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD', execute=1))
    body = r.get_json()
    assert body['status'] == 'ok'
    assert body['updated'] == 1
    assert db.updates == [('c1', {'school': 'McKinney ISD'})]
    # No sibling was touched.
    assert [c['school'] for c in db._children] == ['McKinney ISD', '', '']
    assert body['children'] == [{
        'child_id': 'c1', 'name': 'Bodie', 'before_school': '',
        'after_school': 'McKinney ISD',
    }]


def test_child_match_is_case_insensitive(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='bodie', school='McKinney%20ISD', execute=1))
    assert r.get_json()['updated'] == 1
    assert db.updates == [('c1', {'school': 'McKinney ISD'})]


def test_unknown_child_404s_and_lists_the_roster(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Nobody', school='McKinney%20ISD', execute=1))
    assert r.status_code == 404
    assert r.get_json()['registered_children'] == ['Bodie', 'Hayes', 'Nash']
    assert db.updates == []


def test_unknown_user_404s(client, monkeypatch):
    db = _FakeDB(None, [])
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD', execute=1))
    assert r.status_code == 404
    assert db.updates == []


# --- naming one child is required ----------------------------------------

def test_no_name_is_refused(client, monkeypatch):
    """Three kids at three schools: silence must not mean 'all of them'."""
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(school='McKinney%20ISD', execute=1))
    assert r.status_code == 400
    assert db.updates == []


def test_all_children_must_be_asked_for(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(school='McKinney%20ISD', all_children=1, execute=1))
    body = r.get_json()
    assert body['updated'] == 3
    assert db.updates == [('c1', {'school': 'McKinney ISD'}),
                          ('c2', {'school': 'McKinney ISD'}),
                          ('c3', {'school': 'McKinney ISD'})]


def test_name_plus_all_children_is_refused(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD',
                        all_children=1, execute=1))
    assert r.status_code == 400
    assert db.updates == []


# --- refuses junk, never blanks ------------------------------------------

@pytest.mark.parametrize('value', ['elementary', 'PS', 'Bodie'])
def test_junk_value_is_refused(client, monkeypatch, value):
    """The same test the rest of the system uses (school_items_gap). 'Bodie'
    is the kid's own first name — Tim Jason's roster is the anchor case."""
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school=value, execute=1))
    assert r.status_code == 400
    assert r.get_json()['junk_school'] is True
    assert db.updates == []


def test_junk_can_be_forced_when_asked(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='Avenues', execute=1))
    assert r.status_code == 200            # a real name needs no override
    db2 = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db2)
    r2 = client.get(_url(name='Bodie', school='PS', execute=1, force_junk=1))
    assert r2.status_code == 200
    assert r2.get_json()['forced_junk'] is True
    assert db2.updates == [('c1', {'school': 'PS'})]


def test_empty_school_is_refused(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    for url in (_url(name='Bodie', execute=1),
                _url(name='Bodie', school='', execute=1),
                _url(name='Bodie', school='%20%20', execute=1)):
        r = client.get(url)
        assert r.status_code == 400, url
    assert db.updates == []


def test_clear_is_refused(client, monkeypatch):
    """Removing a school is not this endpoint's job."""
    kids = [dict(THREE_KIDS[0], school='McKinney ISD')]
    db = _FakeDB(dict(USER), kids)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD', clear=1,
                        execute=1))
    assert r.status_code == 400
    assert db.updates == []


# --- did this write connect a calendar we already hold? ------------------

MANHASSET_KEY = school_calendar.school_key('Manhasset Public Schools')
CAL = {MANHASSET_KEY: {'id': 7, 'school_key': MANHASSET_KEY,
                       'school_name': 'Manhasset Public Schools',
                       'source': 'web', 'status': 'active'}}
EVENTS = {7: [
    {'date': '2099-11-26', 'title': 'Thanksgiving Recess', 'kind': 'no_school'},
    {'date': '2099-12-08', 'title': 'Conferences', 'kind': 'conference'},
    {'date': '2000-01-04', 'title': 'Old no-school day', 'kind': 'no_school'},
    {'date': '2099-10-01', 'title': 'Picture Day', 'kind': 'event'},
]}


def test_reports_a_stored_calendar_and_its_upcoming_closures(client,
                                                            monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS, calendars=CAL, events=EVENTS)
    _install(monkeypatch, db)
    body = client.get(_url(name='Bodie',
                           school='Manhasset%20Public%20Schools')).get_json()
    assert body['school_key'] == MANHASSET_KEY
    assert body['calendar_exists'] is True
    assert body['calendar_id'] == 7
    assert body['calendar_school_name'] == 'Manhasset Public Schools'
    # Past days and non-closures do not count.
    assert body['upcoming_closures'] == 2


def test_reports_when_no_calendar_is_stored(client, monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS, calendars=CAL, events=EVENTS)
    _install(monkeypatch, db)
    body = client.get(_url(name='Bodie', school='McKinney%20ISD')).get_json()
    assert body['school_key'] == 'mckinney-isd'
    assert body['calendar_exists'] is False
    assert body['upcoming_closures'] == 0


def test_execute_reports_the_key_of_what_is_now_on_the_roster(client,
                                                             monkeypatch):
    db = _FakeDB(dict(USER), THREE_KIDS, calendars=CAL, events=EVENTS)
    _install(monkeypatch, db)
    body = client.get(_url(name='Bodie', school='Manhasset%20Public%20Schools',
                           execute=1)).get_json()
    assert body['children'][0]['after_school'] == 'Manhasset Public Schools'
    assert body['school_key'] == MANHASSET_KEY
    assert body['calendar_exists'] is True
    assert body['upcoming_closures'] == 2


def test_calendar_read_failure_does_not_block_the_write(client, monkeypatch):
    class _BadCalDB(_FakeDB):
        def get_school_calendar_by_key(self, school_key, user_id=None):
            raise RuntimeError('calendar table is on fire')

    db = _BadCalDB(dict(USER), THREE_KIDS)
    _install(monkeypatch, db)
    r = client.get(_url(name='Bodie', school='McKinney%20ISD', execute=1))
    assert r.status_code == 200
    assert db.updates == [('c1', {'school': 'McKinney ISD'})]
    assert 'calendar_lookup_error' in r.get_json()


# --- the six blocked families, end to end --------------------------------

BLOCKED = [
    ('sarahbober@gmail.com', 'Bodie', 'McKinney ISD'),
    ('jenna.p.wood@gmail.com', 'Graham', 'Manhasset Public Schools'),
    ('dlever@gmail.com', 'Jasper', 'The Leffell School'),
    ('timjasoncc@gmail.com', 'John', 'Valle Lindo Elementary School'),
    ('grace.b.ormond@gmail.com', 'Riley', 'Avenues'),
    ('danielle.alexandra.aaron@gmail.com', 'Mila', 'Packer Collegiate'),
]


@pytest.mark.parametrize('email,kid,school', BLOCKED)
def test_each_blocked_family_can_be_written(client, monkeypatch, email, kid,
                                            school):
    """Every real school we identified passes the junk test and stores."""
    db = _FakeDB({'id': 'u9', 'email': email},
                 [{'id': 'k1', 'name': kid, 'school': ''}])
    _install(monkeypatch, db)
    from urllib.parse import quote
    r = client.get(f'/admin/set-child-school/{email}?key=test-admin-key'
                   f'&name={quote(kid)}&school={quote(school)}&execute=1')
    assert r.status_code == 200, r.get_json()
    body = r.get_json()
    assert body['children'][0]['after_school'] == school
    assert body['school_key'] == school_calendar.school_key(school)
