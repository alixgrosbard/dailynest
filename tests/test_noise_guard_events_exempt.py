"""NOISE_GUARD_EVENTS_EXEMPT — events leave the family-noise guard.

THE DEFECT. `apply_family_noise_guard` admits ONLY rows it could not attribute
to a kid (`family_filters._is_family_attributed`, the gate at the top of the
per-item loop). Everything downstream of that gate — the deterministic drop
cascade and the residue LLM, whose prompt names "Final session" as a DROP
exemplar — is reachable only by rows whose child we failed to resolve. So
failing to name the child is the sole ticket into a junk-drop cascade, and the
identical event with a resolved kid is unconditionally exempt.

Measured in prod, 60 days: 737 `family_noise` EVENT hides across 49 users,
every one still upcoming when it was hidden. Real casualties from one week:
"First day of scouts", "Girl Scout Wildflower Workshop", "First music class",
"Wreck it, Rex! at Hampton Library", "Summer Reading Challenge ends".

THE CHANGE. The admission list is hoisted out of main.py's inline literal into
`family_filters.NOISE_GUARD_LISTS` + `noise_guard_lists()`, which drops the
two event entries when NOISE_GUARD_EVENTS_EXEMPT is on. That converts an
untestable literal buried in a 2,500-line function into a testable fact.
To-dos are deliberately untouched (founder: "to-dos are less important than
events; we should filter to-dos tighter, but events need to be perfect").

WHAT EACH TEST PINS
  T3a  data       — the admission list itself, both flag states.
  T3b  behavioral — patch BOTH verdict functions to raise, drive the REAL
                    main.py block, prove no event row ever reaches them AND
                    that action rows still do (inertness, not a dead harness).
                    Survives a future signal family added inside the guard,
                    because anything new is downstream of admission.
  T3c  source     — the family-noise admission list has exactly one home.
  T3d  invariant  — blank every child_name, re-run, the hidden EVENT id set is
                    identical. This is the rule itself, and it is what catches
                    a coupling none of T3a-c anticipated.
"""
import os
import re
import sys
import textwrap

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import family_filters
from family_filters import NOISE_GUARD_LISTS, noise_guard_lists

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MAIN_PY = os.path.join(REPO, 'main.py')

# The exact admission list as it shipped before this change. Frozen here as a
# literal so "OFF is byte-identical to today" is asserted against a constant,
# not against the thing under test.
TODAYS_LISTS = (
    ('events', 'event', True),
    ('coming_up', 'event', True),
    ('action_items', 'action', False),
    ('items_to_bring', 'action', False),
)

ON = ('1', 'true', 'yes', 'on', 'TRUE', 'On')
OFF_VALUES = ('', '0', 'false', 'no', 'off', 'maybe', 'yes please')


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    """Every test states the flag state it wants. Nothing inherits."""
    monkeypatch.delenv('NOISE_GUARD_EVENTS_EXEMPT', raising=False)
    monkeypatch.setenv('FAMILY_NOISE_FILTER', '1')
    monkeypatch.setenv('FAMILY_NOISE_LLM', '0')   # no network in the suite
    yield


# --------------------------------------------------------------------------- #
# T3a — DATA: the admission list, both states
# --------------------------------------------------------------------------- #

class TestT3aAdmissionListData:
    def test_off_is_byte_identical_to_todays_four_entries(self):
        assert noise_guard_lists() == TODAYS_LISTS
        assert NOISE_GUARD_LISTS == TODAYS_LISTS

    @pytest.mark.parametrize('raw', OFF_VALUES)
    def test_every_non_truthy_value_is_todays_behavior(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert noise_guard_lists() == TODAYS_LISTS

    @pytest.mark.parametrize('raw', ON)
    def test_on_admits_no_event_entry(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert not any(is_ev for _k, _kind, is_ev in noise_guard_lists())

    @pytest.mark.parametrize('raw', ON)
    def test_on_admits_exactly_the_two_action_lists(self, monkeypatch, raw):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert {k for k, _kind, _ev in noise_guard_lists()} == {
            'action_items', 'items_to_bring'}

    @pytest.mark.parametrize('raw', ON)
    def test_the_todo_side_is_untouched_in_both_states(self, monkeypatch, raw):
        """The asymmetry is the point: this change must not loosen to-dos."""
        off = [t for t in noise_guard_lists() if not t[2]]
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
        assert [t for t in noise_guard_lists() if not t[2]] == off

    def test_read_at_call_time_not_at_import(self, monkeypatch):
        """A Render flip must take effect on the next digest, no redeploy."""
        assert noise_guard_lists() == TODAYS_LISTS
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        assert len(noise_guard_lists()) == 2
        monkeypatch.delenv('NOISE_GUARD_EVENTS_EXEMPT')
        assert noise_guard_lists() == TODAYS_LISTS

    def test_registered_in_admin_flags(self):
        """Five unregistered flags governing hide behavior were already found
        in one night. /admin/flags must be able to answer 'is this on?'."""
        import web_server
        row = [r for r in web_server._KNOWN_FLAGS
               if r[0] == 'NOISE_GUARD_EVENTS_EXEMPT']
        assert row, 'NOISE_GUARD_EVENTS_EXEMPT is missing from _KNOWN_FLAGS'
        assert row[0][1] == 'bool', 'default-OFF flag, not a kill switch'
        assert row[0][2] is None, 'not chained — see the registry comment'


# --------------------------------------------------------------------------- #
# The harness: run the REAL main.py (B3) block, not a copy of it
# --------------------------------------------------------------------------- #

_B3_START = '# (B3) Family-noise guard'
_B3_END = '# (B3.2) Legal/ToS-boilerplate guard'


def b3_source() -> str:
    """The literal bytes of main.py's family-noise step. Extracted rather than
    reimplemented so these tests cannot pass against a stale copy of the code —
    if the block is renamed or moved, this raises loudly instead of quietly
    testing nothing."""
    with open(MAIN_PY, encoding='utf-8') as fh:
        src = fh.read()
    i = src.index(_B3_START)
    start = src.rindex('\n', 0, i) + 1          # back up to column 0
    end = src.index(_B3_END)
    end = src.rindex('\n', 0, end) + 1
    block = textwrap.dedent(src[start:end])
    assert block.lstrip().startswith('# (B3)')
    assert 'apply_family_noise_guard' in block
    return block


class _RecordingDB:
    """Records the hides the real block asks for. Everything the block calls
    on `db` and nothing else."""

    def __init__(self):
        self.hidden_events = []
        self.hidden_actions = []

    def mark_event_hidden(self, user_id, pid, reason):
        self.hidden_events.append((pid, reason))
        return True

    def mark_action_hidden(self, user_id, pid, reason):
        self.hidden_actions.append((pid, reason))
        return True


def run_b3(parsed_data):
    """Execute the real block over `parsed_data`. Returns the recording db.
    Mutates parsed_data in place, exactly as the pipeline does."""
    db = _RecordingDB()
    ns = {'os': os, 'parsed_data': parsed_data, 'db': db,
          'user_id': 'u-1', 'user': {'email': 'test@example.com'},
          'print': lambda *a, **k: None}
    exec(compile(b3_source(), '<main.py B3>', 'exec'), ns)
    return db


# A row that the guard drops deterministically once it is admitted:
# is_marketing_domain_strict fires on doordash.com, which is verdict 'drop'
# before any activity_type or LLM consideration.
def _junk(pid, child, kind='event'):
    row = {'child_name': child, 'source_sender': 'promo@doordash.com',
           'activity_type': 'other'}
    row['title' if kind == 'event' else 'task'] = 'Order dinner tonight'
    row['event_id' if kind == 'event' else '_action_id'] = pid
    return row


def _real_event(pid, child, title='First day of scouts'):
    return {'event_id': pid, 'child_name': child, 'title': title,
            'source_sender': 'troop@scouts.example.org',
            'activity_type': 'other'}


# --------------------------------------------------------------------------- #
# T3b — BEHAVIORAL: no content-junk verdict is ever COMPUTED for an event
# --------------------------------------------------------------------------- #

class _Reached(BaseException):
    """Deliberately NOT an Exception: main.py's (B3) block wraps everything in
    `except Exception` (correctly — the guard must never break a digest), which
    would swallow a plain assert and make this test unfalsifiable."""


@pytest.fixture
def verdicts_are_landmines(monkeypatch):
    """Both verdict functions become landmines that record who stepped on them.
    Anything a future signal family adds inside the guard runs downstream of
    these two, so it inherits the assertion."""
    seen = []

    def _boom(item, item_kind, *a, **k):
        seen.append(item_kind)
        raise _Reached(item_kind)

    def _boom_llm(residue, item_kind, *a, **k):
        seen.append(item_kind)
        raise _Reached(item_kind)

    monkeypatch.setattr(family_filters, 'deterministic_verdict', _boom)
    monkeypatch.setattr(family_filters, '_classify_residue_llm', _boom_llm)
    return seen


def _mixed_parsed_data():
    return {
        'events': [_real_event('e1', 'Family'),
                   _real_event('e2', 'Unknown', 'First music class')],
        'coming_up': [_real_event('e3', '', 'Summer Reading Challenge ends')],
        'action_items': [{'_action_id': 'a1', 'child_name': 'Family',
                          'task': 'Sign liability waiver online',
                          'source_sender': 'info@thelittlegym.example.com'}],
        'items_to_bring': [],
    }


class TestT3bEventInertness:
    def test_no_event_row_reaches_a_verdict_function(
            self, monkeypatch, verdicts_are_landmines):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        with pytest.raises(_Reached):
            run_b3(_mixed_parsed_data())
        assert 'event' not in verdicts_are_landmines, (
            'an EVENT row reached a content-junk verdict with '
            'NOISE_GUARD_EVENTS_EXEMPT on')

    def test_the_action_list_still_reaches_them(
            self, monkeypatch, verdicts_are_landmines):
        """Proves inertness rather than a broken harness: to-dos are still
        judged, and are still judged FIRST now that events are gone."""
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        with pytest.raises(_Reached):
            run_b3(_mixed_parsed_data())
        assert verdicts_are_landmines == ['action']

    def test_control_off_events_do_reach_them(
            self, monkeypatch, verdicts_are_landmines):
        """The falsifier. With the flag off the very first thing judged is an
        event — so if this ever stops holding, the test above has gone
        vacuous for a reason unrelated to the flag."""
        with pytest.raises(_Reached):
            run_b3(_mixed_parsed_data())
        assert verdicts_are_landmines == ['event']

    def test_flag_on_hides_no_event_end_to_end(self, monkeypatch):
        """Same block, no monkeypatching: a row the guard genuinely drops
        today survives as an event and is still dropped as a to-do."""
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        pd = {'events': [_junk('e-junk', 'Family')],
              'coming_up': [],
              'action_items': [_junk('a-junk', 'Family', kind='action')],
              'items_to_bring': []}
        db = run_b3(pd)
        assert db.hidden_events == []
        assert [p for p, _r in db.hidden_actions] == ['a-junk']
        assert [e['event_id'] for e in pd['events']] == ['e-junk']

    def test_flag_off_is_byte_identical_to_today(self, monkeypatch):
        """The rollback state, asserted rather than assumed."""
        pd = {'events': [_junk('e-junk', 'Family')],
              'coming_up': [],
              'action_items': [_junk('a-junk', 'Family', kind='action')],
              'items_to_bring': []}
        db = run_b3(pd)
        assert [p for p, _r in db.hidden_events] == ['e-junk']
        assert [p for p, _r in db.hidden_actions] == ['a-junk']
        assert pd['events'] == []

    def test_a_row_with_no_persisted_id_is_still_never_lost(self, monkeypatch):
        """The pre-existing never-silently-drop property must survive the
        refactor in BOTH flag states."""
        for raw in ('0', '1'):
            monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', raw)
            row = _junk('', 'Family', kind='action')
            row.pop('_action_id')
            pd = {'events': [], 'coming_up': [], 'items_to_bring': [],
                  'action_items': [row]}
            db = run_b3(pd)
            assert db.hidden_actions == []
            assert pd['action_items'] == [row]


# --------------------------------------------------------------------------- #
# T3c — SOURCE: the family-noise admission list has exactly one home
# --------------------------------------------------------------------------- #

# Copied from tests/test_deadline_strip_invariant.py, which learned via commit
# ecd387d that the walk must skip a nested checkout or the suite goes red in
# any worktree. '.claude' covers .claude/worktrees/*; '.worktrees' is belt and
# braces for a differently-rooted one.
SKIP_DIRS = {'.git', 'tests', 'node_modules', '__pycache__', 'venv', '.venv',
             'scratch', '.claude', '.worktrees', 'docs', 'scripts'}

_EVENT_ADMISSION_RE = re.compile(
    r"""\(\s*['"](?:events|coming_up)['"]\s*,\s*['"]event['"]\s*,\s*True\s*\)""")


def _repo_py_files():
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in SKIP_DIRS]
        for f in files:
            if f.endswith('.py'):
                yield os.path.join(root, f)


class TestT3cOneHome:
    def test_no_file_re_inlines_the_family_noise_admission_list(self):
        """SCOPED DELIBERATELY to the family-noise guard, and here is why: two
        SIBLING guards in the same main.py region (B3.2 legal-boilerplate and
        B3.3 marketing-content) each carry their own copy of the same tuple
        shape. They are different guards with different admission policies and
        are out of scope for this change; a repo-wide scan on the bare literal
        would either drag them in or need an allowlist that makes the test
        toothless. So the scan asks the precise question instead: does any
        caller of apply_family_noise_guard have an inline event-admission
        literal next to it?"""
        offenders = []
        for path in _repo_py_files():
            rel = os.path.relpath(path, REPO)
            if rel == 'family_filters.py':
                continue
            try:
                with open(path, encoding='utf-8') as fh:
                    lines = fh.readlines()
            except (OSError, UnicodeDecodeError):
                continue
            calls = [n for n, ln in enumerate(lines)
                     if 'apply_family_noise_guard' in ln]
            if not calls:
                continue
            for c in calls:
                lo, hi = max(0, c - 60), min(len(lines), c + 20)
                for n in range(lo, hi):
                    if lines[n].lstrip().startswith('#'):
                        continue
                    if _EVENT_ADMISSION_RE.search(lines[n]):
                        offenders.append(f'{rel}:{n + 1}: {lines[n].strip()[:110]}')
        assert not offenders, (
            'The family-noise admission list was re-inlined. It has exactly '
            'one home, family_filters.NOISE_GUARD_LISTS, so that whether an '
            'EVENT can be judged as junk is data a test can read. Iterate '
            'family_filters.noise_guard_lists() instead.\n  '
            + '\n  '.join(sorted(set(offenders))))

    def test_main_iterates_the_function(self):
        """The other half: the block must not have quietly stopped honoring
        the flag by hardcoding the full list somewhere else."""
        block = b3_source()
        assert 'noise_guard_lists()' in block
        assert not _EVENT_ADMISSION_RE.search(block)

    def test_the_one_home_is_where_we_think_it_is(self):
        import inspect
        src = inspect.getsource(family_filters)
        assert src.count("('events', 'event', True)") == 1


# --------------------------------------------------------------------------- #
# T3d — THE INVARIANT: blank every child_name, re-run, hidden ids identical
# --------------------------------------------------------------------------- #

def _blind(parsed_data):
    """Overwrite every attribution field the pipeline reads. This is the rule
    made executable — attribution may decide how an item is LABELED and which
    of two duplicates SURVIVES; it may never decide whether an item is SHOWN."""
    out = {}
    for k, lst in parsed_data.items():
        rows = []
        for it in lst:
            it = dict(it)
            it['child_name'] = ''
            it['child'] = ''
            rows.append(it)
        out[k] = rows
    return out


def _replay_corpus():
    """Deliberately spans all three attribution classes with IDENTICAL content,
    so any difference between the two runs is attribution and nothing else."""
    return {
        'events': [
            _junk('e-kid', 'Charlie'),      # kid-named: exempt today
            _junk('e-fam', 'Family'),
            _junk('e-unk', 'Unknown'),
            _real_event('e-scouts', 'Charlie,Isabelle'),
            _real_event('e-music', 'Unknown', 'First music class'),
        ],
        'coming_up': [_junk('c-kid', 'Isabelle')],
        'action_items': [],
        'items_to_bring': [],
    }


class TestT3dAttributionBlindReplay:
    def test_hidden_event_ids_are_identical_when_attribution_is_blanked(
            self, monkeypatch):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        as_is = run_b3(_replay_corpus())
        blinded = run_b3(_blind(_replay_corpus()))
        assert {p for p, _r in as_is.hidden_events} == {
            p for p, _r in blinded.hidden_events}, (
            'Blanking child_name changed which EVENTS got hidden. Attribution '
            'is deciding visibility again.')

    def test_and_that_identical_set_is_empty(self, monkeypatch):
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        for pd in (_replay_corpus(), _blind(_replay_corpus())):
            assert run_b3(pd).hidden_events == []

    def test_control_the_invariant_is_violated_today(self):
        """The falsifier, and the defect itself. With the flag off, a
        kid-named row is exempt and the SAME row with a blank name is hidden —
        which is the coupling this whole change exists to cut. If this ever
        stops failing, the test above has gone vacuous."""
        as_is = {p for p, _r in run_b3(_replay_corpus()).hidden_events}
        blinded = {p for p, _r in run_b3(_blind(_replay_corpus())).hidden_events}
        assert as_is != blinded
        assert 'e-kid' not in as_is and 'e-kid' in blinded
        assert 'c-kid' not in as_is and 'c-kid' in blinded

    def test_the_named_prod_casualties_survive(self, monkeypatch):
        """The rows the founder actually lost, by name."""
        monkeypatch.setenv('NOISE_GUARD_EVENTS_EXEMPT', '1')
        titles = ['First day of scouts', 'Girl Scout Wildflower Workshop',
                  'Oakland Roots SC Soccer Girl Scout Night',
                  'Wreck it, Rex! at Hampton Library',
                  'Hero Eats August Lunch Menu Available',
                  'Five Below Free School Supply Personalization Event',
                  'Cumming Recreation & Parks Fall Programs Open Registration',
                  'First music class', 'Summer Reading Challenge ends']
        pd = {'events': [_real_event(f'e{i}', 'Unknown', t)
                         for i, t in enumerate(titles)],
              'coming_up': [], 'action_items': [], 'items_to_bring': []}
        db = run_b3(pd)
        assert db.hidden_events == []
        assert [e['title'] for e in pd['events']] == titles
