"""The PLAIN shadow (2026-09-06): the writer plus memory, and nothing
edits its answer afterward.

Founder question the whole ledger project keeps answering piece by
piece: why can't this be as simple as connecting Gmail to Claude and
asking it to find the important kid stuff. Plain mode is that question
made runnable, side by side with the gated shadow, in its own memory
file, so the two can be graded against the same delivered letter.

What plain mode skips, on purpose: the store seed (a real first letter
comes from the inbox alone), deterministic calendar/school injection (a
published fact is only ever OFFERED as evidence), and every render
floor (whatever the writer said stands, junk or twin or not).
"""

import os

import pytest

import letter_ledger_engine as e
import oneshot_digest


DAY = '2026-09-03'
ALIX = 'alixgrosbard@gmail.com'


@pytest.fixture(autouse=True)
def _on(monkeypatch, tmp_path):
    # The ledger and its claims live in app_state, i.e. this temp database.
    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    monkeypatch.setenv('LETTER_LEDGER_SHADOW_ENABLED', '1')
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'letter_ledger'))


def mail(body, gmail_id='g1', subject='From school', sender='office@school.org'):
    return {'gmail_id': gmail_id, 'subject': subject, 'sender': sender,
            'date': DAY, 'body': body}


class StubDB:
    """A database stub that fails loudly if plain mode ever reaches for
    the store -- the one thing the brief says it must never do."""

    def get_week_ahead_events(self, *a, **kw):
        raise AssertionError('plain mode must never read the store')

    def get_open_action_items(self, *a, **kw):
        raise AssertionError('plain mode must never read the store')

    def get_school_calendar_events_for_user(self, *a, **kw):
        return []

    def get_user(self, user_id):
        return {'display_name': 'Alix'}

    def get_user_children(self, user_id):
        return []


# ---------------------------------------------------------------------------
# 1. Opening the list
# ---------------------------------------------------------------------------

def test_plain_first_run_seeds_from_the_writer_alone(tmp_path):
    path = str(tmp_path / 'p1.json')
    out = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY,
        emails=[mail('Picnic on the 8th.', gmail_id='g1')],
        full_brief=lambda: {'events': [{'title': 'Picnic', 'child': 'Lucie',
                                        'date': '2026-09-08', 'gmail_id': 'g1'}],
                            'action_items': []},
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=path, plain=True)

    assert out['ok'] is True
    assert out['mode'] == 'seed'
    assert out['flavor'] == 'plain'
    assert out['plain_skipped'] == [
        'store_seed', 'calendar_injection', 'published_injection',
        'render_floors', 'kid_scrub']
    assert out['seeded_from_store'] == 0
    assert out['opening'] == 'window'

    state = e.load_state(ALIX, path=path)
    assert state['rows']['r1']['title'] == 'Picnic'
    assert list(state['rows'].keys()) == ['r1']


# ---------------------------------------------------------------------------
# 2. No floors -- junk-looking rows and twins both stay
# ---------------------------------------------------------------------------

def test_plain_run_never_applies_render_floors(tmp_path, monkeypatch):
    path = str(tmp_path / 'p2.json')
    state = e.blank_state(ALIX)
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'action', 'title': 'H&M delivery estimate',
               'date': '2026-09-05', 'gmail_id': 'g-hm'}, '2026-09-01')
    state['rows']['r2'] = e.new_row(
        'r2', {'kind': 'event', 'title': 'Fall Fair', 'child': 'Lucie',
               'date': '2026-09-10', 'gmail_id': 'g-twin'}, '2026-09-01')
    state['rows']['r3'] = e.new_row(
        'r3', {'kind': 'event', 'title': 'Fall Fair', 'child': 'Lucie',
               'date': '2026-09-10', 'gmail_id': 'g-twin'}, '2026-09-01')
    e.save_state(state, ALIX, path=path)

    def forbidden(*a, **kw):
        raise AssertionError('render floors must not run in plain mode')
    monkeypatch.setattr(e, 'apply_render_floors', forbidden)

    captured = {}
    def render(parsed):
        captured['parsed'] = parsed
        return '<html/>', '', 'subj'

    out = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=[],
        render=render, shipped_html='', path=path, plain=True)

    assert out['ok'] is True
    assert out['floor_log'] == []
    assert out['floor_hidden'] == 0
    ids_open = {r['id'] for r in e.open_entries(e.load_state(ALIX, path=path))}
    assert ids_open == {'r1', 'r2', 'r3'}
    # And it actually rendered all three -- the junk row and both twins.
    rendered_titles = (
        [ev['title'] for ev in captured['parsed']['events']]
        + [a['task'] for a in captured['parsed']['action_items']])
    assert rendered_titles.count('Fall Fair') == 2
    assert 'H&M delivery estimate' in rendered_titles


# ---------------------------------------------------------------------------
# 3. Published school calendar is OFFERED, never admitted
# ---------------------------------------------------------------------------

def test_plain_offers_published_calendar_as_evidence_only(tmp_path, monkeypatch):
    path = str(tmp_path / 'p3.json')
    state = e.blank_state(ALIX)
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'event', 'title': 'Existing row', 'date': '2026-09-08'},
        '2026-09-01')
    e.save_state(state, ALIX, path=path)

    monkeypatch.setattr(e, 'published_school_candidates', lambda db, uid, day: [
        {'kind': 'event', 'title': 'Yom Kippur - schools closed',
         'date': '2026-09-21', 'source_label': 'ECFS published calendar',
         'source_uid': 'school_calendar|ecfs|yk-2026'}])

    captured = {}
    def fake_request_ops(children, rows, mail_arg, today_iso, **kw):
        captured['emails'] = mail_arg
        return [], {'model': 'test'}
    monkeypatch.setattr(e, 'request_ops', fake_request_ops)

    out = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=path, plain=True)

    assert out['ok'] is True
    assert captured.get('emails'), 'the writer must be handed the evidence'
    assert any(item.get('_ledger_direct_source')
               for item in captured['emails'])
    # Offered, not admitted: no row was added by code.
    assert set(e.load_state(ALIX, path=path)['rows'].keys()) == {'r1'}
    assert out['source_rows_added'] == 0


# ---------------------------------------------------------------------------
# 4. Separate memory, separate claim, separate artifacts
# ---------------------------------------------------------------------------

def test_plain_and_gated_claims_do_not_collide():
    assert e.claim_day(ALIX, DAY) is True
    assert e.claim_day(ALIX, DAY, plain=True) is True
    # A second claim of either kind, same day, is refused.
    assert e.claim_day(ALIX, DAY) is False
    assert e.claim_day(ALIX, DAY, plain=True) is False


def test_plain_state_path_is_separate_from_the_gated_one():
    gated_path = e.state_path(ALIX)
    plain_path = e.plain_state_path(ALIX)
    assert gated_path != plain_path
    assert plain_path.endswith('.plain.json')


def test_plain_artifacts_carry_the_label_and_resolve():
    label = 'alixgrosbard.plain'
    saved = e.save_artifact(ALIX, 'json', '{}', DAY, label=label)
    assert saved is not None
    name = os.path.basename(saved)
    assert 'plain' in name
    assert e.read_artifact(name) == b'{}'
    assert any(a['name'] == name for a in e.list_artifacts())


def test_journal_shadow_artifacts_are_listed_and_resolve(tmp_path, monkeypatch):
    import letter_ledger_shadow as journal_shadow

    monkeypatch.setenv('DATABASE_PATH', str(tmp_path / 'dailynest.db'))
    runs = tmp_path / 'letter_ledger' / 'runs'
    monkeypatch.setattr(e, 'artifact_dir', lambda: str(runs))

    saved = journal_shadow._artifact(ALIX, DAY, 'html', '<p>Digest</p>')
    name = os.path.basename(saved)

    assert e.read_artifact(name) == b'<p>Digest</p>'
    assert any(a['name'] == name for a in e.list_artifacts())


def test_plain_and_gated_spawns_do_not_collide_the_same_day(monkeypatch):
    import database
    import app_state
    _real_db = database.Database()
    # app_state still needs the real (temp) database.
    monkeypatch.setattr(app_state, '_db', lambda: _real_db)
    monkeypatch.setattr(database, 'Database', lambda: object())
    calls = []

    def fake_run(db, user_id, user_email, day=None, rebuild=False, plain=False):
        calls.append((user_email, day, plain))
        return {'ok': True, 'mode': 'quiet'}
    monkeypatch.setattr(e, 'run_shadow_day', fake_run)

    gated = e.spawn_shadow_day('u1', ALIX, day=DAY)
    plain = e.spawn_shadow_day('u1', ALIX, day=DAY, plain=True)
    assert gated is not None
    assert plain is not None
    gated.join(1)
    plain.join(1)
    assert sorted(calls) == [(ALIX, DAY, False), (ALIX, DAY, True)]

    # A third spawn of either kind the same day is refused -- the claim held.
    assert e.spawn_shadow_day('u1', ALIX, day=DAY) is None
    assert e.spawn_shadow_day('u1', ALIX, day=DAY, plain=True) is None


def test_journal_replacement_is_dark_by_default_and_uses_no_database_object(
        monkeypatch):
    import database
    import letter_ledger_shadow as journal_shadow

    assert journal_shadow.journal_shadow_enabled_for(ALIX) is False
    monkeypatch.setenv('LETTER_LEDGER_JOURNAL_SHADOW_ENABLED', '1')
    monkeypatch.setenv('LETTER_LEDGER_JOURNAL_SHADOW_EMAILS', ALIX)
    called = []
    monkeypatch.setattr(
        journal_shadow, 'run_application_shadow',
        lambda user_id, user_email, day=None, rebuild=False: called.append(
            (user_id, user_email, day)) or {'ok': True, 'mode': 'journal'})
    monkeypatch.setattr(
        database, 'Database',
        lambda: (_ for _ in ()).throw(AssertionError('mutable Database forbidden')))
    thread = e.spawn_shadow_day(
        'u1', ALIX, day='2026-09-04', plain=True, force=True)
    thread.join(1)
    assert called == [('u1', ALIX, '2026-09-04')]


# ---------------------------------------------------------------------------
# 5. Review fix: the plain seed skips the second-reader checker
# ---------------------------------------------------------------------------

def test_plain_seed_skips_the_checker_gated_seed_does_not(tmp_path, monkeypatch):
    """The 2.0 writer's own finalizer runs as it does in every letter;
    the second-reader checker does not, so the opening list plain mode
    measures is the writer's word alone, at the cost of one model call."""
    calls = []

    def fake_run_oneshot_digest(db, user_id, **kwargs):
        calls.append(kwargs)
        return {'events': [], 'action_items': []}
    monkeypatch.setattr(
        oneshot_digest, 'run_oneshot_digest', fake_run_oneshot_digest)

    e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=str(tmp_path / 'checker_plain.json'),
        plain=True)
    e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=str(tmp_path / 'checker_gated.json'),
        plain=False)

    assert len(calls) == 2
    plain_kwargs, gated_kwargs = calls
    assert plain_kwargs.get('check') is False
    assert 'check' not in gated_kwargs


# ---------------------------------------------------------------------------
# 6. Review fix: a published fact is offered once, not forever
# ---------------------------------------------------------------------------

def test_plain_offers_a_published_fact_once_not_forever(tmp_path, monkeypatch):
    path = str(tmp_path / 'p_once.json')
    state = e.blank_state(ALIX)
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'event', 'title': 'Existing row', 'date': '2026-09-08'},
        '2026-09-01')
    e.save_state(state, ALIX, path=path)

    candidate = {
        'kind': 'event', 'title': 'Yom Kippur - schools closed',
        'date': '2026-09-21', 'source_label': 'ECFS published calendar',
        'source_uid': 'school_calendar|ecfs|yk-2026'}
    monkeypatch.setattr(
        e, 'published_school_candidates',
        lambda db, uid, day: [candidate])

    calls = []
    def fake_request_ops(children, rows, mail_arg, today_iso, **kw):
        calls.append(len(mail_arg))
        return [], {'model': 'test'}
    monkeypatch.setattr(e, 'request_ops', fake_request_ops)

    day1 = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day='2026-09-03', emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=path, plain=True)
    assert day1['ok'] is True
    assert day1['mode'] == 'ops'
    assert len(calls) == 1

    day2 = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day='2026-09-04', emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=path, plain=True)
    assert day2['ok'] is True
    # No new mail, the same published candidate, nothing left to ask --
    # the second run must not spend another model call on it.
    assert day2['mode'] == 'quiet'
    assert len(calls) == 1

    expected_key = e._direct_source_key(candidate)
    state_after = e.load_state(ALIX, path=path)
    assert expected_key in (state_after.get('source_offered') or {})


# ---------------------------------------------------------------------------
# 7. Review fix: plain mode does not scrub kid tags
# ---------------------------------------------------------------------------

def test_plain_run_does_not_scrub_kid_tags_gated_does(tmp_path):
    children = [{'name': 'Lucie'}, {'name': 'Jack'}]

    def seeded_state():
        state = e.blank_state(ALIX)
        state['rows']['r1'] = e.new_row(
            'r1', {'kind': 'event', 'title': 'Field trip',
                   'child': 'Lucie', 'date': '2026-09-10'}, '2026-09-01')
        return state

    plain_path = str(tmp_path / 'kidscrub_plain.json')
    e.save_state(seeded_state(), ALIX, path=plain_path)
    out = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=children,
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=plain_path, plain=True)
    assert out['ok'] is True
    assert 'kid_scrub' in out['plain_skipped']
    assert e.load_state(ALIX, path=plain_path)['rows']['r1']['child'] == 'Lucie'

    gated_path = str(tmp_path / 'kidscrub_gated.json')
    e.save_state(seeded_state(), ALIX, path=gated_path)
    out_gated = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=children,
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=gated_path, plain=False)
    assert out_gated['ok'] is True
    assert e.load_state(ALIX, path=gated_path)['rows']['r1']['child'] == ''


# ---------------------------------------------------------------------------
# 8. Review fix: the admin page survives a corrupt plain file
# ---------------------------------------------------------------------------

def test_admin_page_survives_a_corrupt_plain_file(client, monkeypatch, tmp_path):
    key = 'k' * 40
    monkeypatch.setenv('ADMIN_KEY', key)
    monkeypatch.setattr(e, 'ledger_dir', lambda: str(tmp_path / 'll'))
    monkeypatch.setattr(
        'first_letter_freeze.alert_advance_failure',
        lambda subject, body: True)

    import app_state
    plain_path = e.plain_state_path(ALIX)
    app_state.set(e.path_key(plain_path), '{"rows":')

    r = client.get(f'/admin/letter-ledger?key={key}')
    assert r.status_code == 200
    assert f'{ALIX} (plain): ledger quarantined'.encode() in r.data
    with app_state._db()._connection() as conn:
        quarantined = conn.execute(
            "SELECT key FROM app_state WHERE key LIKE ?",
            (f'{e.LEDGER_QUARANTINE_KEY}:%',)).fetchall()
    assert len(quarantined) == 1


# ---------------------------------------------------------------------------
# 9. Review fix: a direct-source pseudo id never enters the read receipts
# ---------------------------------------------------------------------------

def test_plain_ops_run_never_marks_a_direct_source_id_as_seen(tmp_path, monkeypatch):
    path = str(tmp_path / 'p_seen.json')
    state = e.blank_state(ALIX)
    state['rows']['r1'] = e.new_row(
        'r1', {'kind': 'event', 'title': 'Existing row', 'date': '2026-09-08'},
        '2026-09-01')
    e.save_state(state, ALIX, path=path)

    monkeypatch.setattr(
        e, 'published_school_candidates', lambda db, uid, day: [{
            'kind': 'event', 'title': 'Yom Kippur - schools closed',
            'date': '2026-09-21', 'source_label': 'ECFS published calendar',
            'source_uid': 'school_calendar|ecfs|yk-2026'}])

    def fake_request_ops(children, rows, mail_arg, today_iso, **kw):
        return [], {'model': 'test'}
    monkeypatch.setattr(e, 'request_ops', fake_request_ops)

    out = e.run_shadow_day(
        StubDB(), 'u1', ALIX, day=DAY, emails=[], children=[],
        render=lambda parsed: ('<html/>', '', 'subj'),
        shipped_html='', path=path, plain=True)

    assert out['ok'] is True
    assert out['mode'] == 'ops'
    state_after = e.load_state(ALIX, path=path)
    assert not any(
        gid.startswith('direct-source:')
        for gid in (state_after.get('seen_gmail_ids') or []))
