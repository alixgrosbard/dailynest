"""THE DEADLINE-STRIP INVARIANT — stripping an action item's deadline without
forcing parent_actionable=1 is a SILENT DELETE.

THE ASYMMETRY (pinned by test_the_asymmetry_this_invariant_exists_for below, so
this file falsifies itself the day the renderer stops working this way):

  A DATED action item renders in the digest's dated sections REGARDLESS of its
  parent_actionable value. An UNDATED action item renders ONLY if
  todo_promotion.on_your_list_member passes it, and that requires
  parent_actionable == '1'.

So any pass that nulls a deadline without also forcing parent_actionable=1
deletes every parent_actionable != 1 row it touches: not hidden, not in the
recoverable Hidden footer, not in any count, just absent. Three separate passes
introduced this shape independently before it was named:

  1. family_filters.apply_conditional_policy_demotion  (paired correctly when it
     merged, but open-coded; routed through the chokepoint here so a later edit
     cannot drop half the pair)
  2. claude_parser.apply_availability_deadline_guard   (fixed here — was LIVE.
     AVAILABILITY_DATE_SEMANTICS is on in prod, and the coordinator's run of the
     Path A recovery query found 11 real items invisible to 9 users)
  3. database.demote_action_dateless                   (fixed here — the durable
     primitive behind radar_critic_sweep's DEMOTE_DATELESS verdict and
     /admin/repair-availability-deadlines. Never bit in practice: the Path B
     query returned 0)

THE ENFORCEMENT. Two chokepoints are allowed to strip an action deadline, and
each performs both operations atomically:
  * IN-MEMORY : todo_promotion.strip_action_deadline
  * DURABLE   : database.demote_action_dateless / database_pg twin (one UPDATE)
test_no_unsanctioned_deadline_strip_sites scans the repo and FAILS on a fourth
site. That scan, and not an adjacency rule, is the mechanism: instance 3 nulls
the deadline in SQL, so a Python-AST "is parent_actionable set nearby" check
would not have found it.

SECTION 5 ADDS THE OTHER HALF: MINTS. Everything above concerns a row that
arrived DATED and had its date taken away. The larger population is rows MINTED
undated with no parent_actionable at all — 969 of them in prod on 2026-08-03,
across 45 customers, against the 11 the strip class ever produced. Same silent
delete, opposite direction. See todo_promotion's UNDATED-MINT INVARIANT block.
"""
import datetime
import os
import re
import sys

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

from claude_parser import apply_availability_deadline_guard
from digest_sender import DigestSender
from todo_promotion import on_your_list_member, strip_action_deadline

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# --------------------------------------------------------------------------- #
# 0 — the asymmetry itself, through the canonical render path
# --------------------------------------------------------------------------- #

def _sender(tmp_path, email='alixgrosbard@gmail.com'):
    from database import Database
    db = Database(db_path=str(tmp_path / 't.db'))
    uid = db.create_user(email, 'g-' + email, 'Test')
    s = DigestSender(gmail_client=None, base_url='https://dailynest.io',
                     database=db, user_id=uid)
    s._cached_user_email = email
    return s


def _parsed(actions):
    return {'events': [], 'action_items': list(actions), 'schedule_changes': [],
            'items_to_bring': [], 'coming_up': [], 'class_life': []}


TASK = 'Complete the PUSD Annual Update in the Infinite Campus Parent Portal'


def test_the_asymmetry_this_invariant_exists_for(tmp_path, monkeypatch):
    """The whole basis of the bug, asserted rather than assumed: the SAME
    parent_actionable=0 row renders when dated and vanishes when undated."""
    monkeypatch.delenv('TODO_SURFACE', raising=False)
    monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
    s = _sender(tmp_path)
    soon = (datetime.date.today() + datetime.timedelta(days=3)).isoformat()

    dated = s._generate_html_v2(_parsed([
        {'task': TASK, 'deadline': soon, 'child': 'Family',
         'parent_actionable': 0, 'source_email_id': 'e1'}]), email_count=1)
    undated = s._generate_html_v2(_parsed([
        {'task': TASK, 'deadline': None, 'child': 'Family',
         'parent_actionable': 0, 'source_email_id': 'e1'}]), email_count=1)

    assert 'Annual Update' in dated, 'a DATED pa=0 action must render'
    assert 'Annual Update' not in undated, (
        'an UNDATED pa=0 action must NOT render — if this ever fails the '
        'asymmetry is gone and this whole invariant can be retired')


# --------------------------------------------------------------------------- #
# 1 — the in-memory chokepoint
# --------------------------------------------------------------------------- #

class TestStripActionDeadlineHelper:
    def test_strip_nulls_the_deadline_and_forces_parent_actionable(self):
        it = {'task': TASK, 'deadline': '2026-07-31', 'parent_actionable': 0}
        assert strip_action_deadline(it) is True
        assert not (it['deadline'] or '')
        assert str(it['parent_actionable']) == '1'

    def test_stripped_row_passes_the_render_membership_test(self):
        """The one assertion that ties the helper to the bug: a pa=0 row that
        was invisible after a naive strip is a member after this one."""
        naive = {'task': TASK, 'deadline': '2026-07-31', 'parent_actionable': 0}
        naive['deadline'] = None                      # the bug shape
        assert on_your_list_member(naive) is False

        fixed = {'task': TASK, 'deadline': '2026-07-31', 'parent_actionable': 0}
        strip_action_deadline(fixed)
        assert on_your_list_member(fixed) is True

    def test_null_and_missing_parent_actionable_are_also_forced(self):
        for pa in (None, '', '0', 0):
            it = {'task': TASK, 'deadline': '2026-07-31', 'parent_actionable': pa}
            strip_action_deadline(it)
            assert on_your_list_member(it) is True
        it = {'task': TASK, 'deadline': '2026-07-31'}   # column absent entirely
        strip_action_deadline(it)
        assert on_your_list_member(it) is True

    def test_already_undated_row_is_untouched(self):
        it = {'task': TASK, 'deadline': '', 'parent_actionable': 0}
        assert strip_action_deadline(it) is False
        assert it['parent_actionable'] == 0        # no gratuitous widening

    def test_stashes_the_previous_deadline_and_reason(self):
        it = {'task': TASK, 'deadline': '2026-07-31'}
        strip_action_deadline(it, reason='availability_window')
        assert it['_deadline_stripped_from'] == '2026-07-31'
        assert it['_deadline_strip_reason'] == 'availability_window'

    def test_fail_open_on_garbage(self):
        assert strip_action_deadline(None) is False
        assert strip_action_deadline('junk') is False
        assert strip_action_deadline([]) is False


# --------------------------------------------------------------------------- #
# 2 — instance 2: claude_parser.apply_availability_deadline_guard (was LIVE)
# --------------------------------------------------------------------------- #

def _ordinal(n):
    if n % 100 in (11, 12, 13):
        return f'{n}th'
    return f"{n}{ {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th') }"


AVAIL_D = datetime.date.today() + datetime.timedelta(days=30)
AVAIL_ISO = AVAIL_D.isoformat()
AVAIL_TXT = f'{AVAIL_D.strftime("%B")} {_ordinal(AVAIL_D.day)}'

PUSD_EMAIL = {
    'id': 'g-pusd-1',
    'sender': 'PUSD <no-replies@piedmont.k12.ca.us>',
    'subject': f'Complete Your Annual Update Starting {AVAIL_TXT}',
    'body': ('The PUSD Annual Update is available in your Infinite Campus '
             f'Parent Portal starting {AVAIL_TXT} at 9:00 AM.'),
}


def _avail_action(pa):
    return {'task': TASK, 'deadline': AVAIL_ISO, 'urgency': 'high',
            'child': 'Family', 'gmail_id': 'g-pusd-1', 'parent_actionable': pa}


class TestAvailabilityGuard:
    def test_guard_forces_parent_actionable_so_the_row_still_renders(self):
        res = {'events': [], 'action_items': [_avail_action(0)],
               'schedule_changes': [], 'items_to_bring': []}
        assert apply_availability_deadline_guard(res, [PUSD_EMAIL]) == 1
        it = res['action_items'][0]
        assert it['deadline'] is None
        assert str(it['parent_actionable']) == '1'
        assert on_your_list_member(it) is True

    @pytest.mark.parametrize('pa', [None, 0, '0', ''])
    def test_every_non_one_value_is_rescued(self, pa):
        res = {'events': [], 'action_items': [_avail_action(pa)],
               'schedule_changes': [], 'items_to_bring': []}
        apply_availability_deadline_guard(res, [PUSD_EMAIL])
        assert on_your_list_member(res['action_items'][0]) is True

    def test_a_guarded_row_actually_renders_in_the_digest(self, tmp_path,
                                                          monkeypatch):
        """End-to-end through the canonical render, not the membership test."""
        monkeypatch.delenv('TODO_SURFACE', raising=False)
        monkeypatch.delenv('TODO_LIST_ENABLED', raising=False)
        res = {'events': [], 'action_items': [_avail_action(0)],
               'schedule_changes': [], 'items_to_bring': []}
        apply_availability_deadline_guard(res, [PUSD_EMAIL])
        html = _sender(tmp_path)._generate_html_v2(
            _parsed(res['action_items']), email_count=1)
        assert 'Annual Update' in html

    def test_obligation_deadlines_are_still_left_completely_alone(self):
        """The fix must not widen what the guard touches."""
        due = (datetime.date.today() + datetime.timedelta(days=45))
        email = dict(PUSD_EMAIL, id='g-due-1',
                     body=f'All forms are due {due.strftime("%B")} '
                          f'{_ordinal(due.day)}.')
        it = {'task': TASK, 'deadline': due.isoformat(), 'child': 'Family',
              'gmail_id': 'g-due-1', 'parent_actionable': 0}
        res = {'events': [], 'action_items': [it], 'schedule_changes': [],
               'items_to_bring': []}
        assert apply_availability_deadline_guard(res, [email]) == 0
        assert it['deadline'] == due.isoformat()
        assert it['parent_actionable'] == 0      # untouched, not widened


# --------------------------------------------------------------------------- #
# 3 — instance 3: the durable primitive
# --------------------------------------------------------------------------- #

def _stored_action(db, uid, deadline, pa):
    iid = db.add_action_item(
        f'a-{pa}-{deadline}', TASK, uid, deadline=deadline, urgency='high',
        child_name='Family', source_email_id='e1', item_type='action',
        parent_actionable=pa)
    return iid


class TestDemoteActionDateless:
    @pytest.mark.parametrize('pa', [None, 0, 1])
    def test_demote_nulls_the_deadline_and_forces_parent_actionable(
            self, tmp_path, pa):
        from database import Database
        db = Database(db_path=str(tmp_path / 'd.db'))
        uid = db.create_user('u@example.com', 'g-u', 'U')
        iid = _stored_action(db, uid, '2026-07-31', pa)
        assert db.demote_action_dateless(uid, iid) is True
        row = db.get_action_item(iid)
        assert not (row['deadline'] or '')
        assert str(row['parent_actionable']) == '1'
        assert on_your_list_member(dict(row)) is True

    def test_demote_stays_reversible(self, tmp_path):
        """The 2026-06-13 never-destroy property must survive this change."""
        from database import Database
        db = Database(db_path=str(tmp_path / 'd.db'))
        uid = db.create_user('u@example.com', 'g-u', 'U')
        iid = _stored_action(db, uid, '2026-07-31', 0)
        db.demote_action_dateless(uid, iid)
        assert db.get_action_item(iid)['demoted_deadline'] == '2026-07-31'
        assert db.restore_action_date(uid, iid) is True
        assert db.get_action_item(iid)['deadline'] == '2026-07-31'

    def test_postgres_twin_writes_the_same_two_columns(self):
        """database_pg has no local server here, so the guarantee is asserted on
        the statement text — the two backends must not drift on an invariant
        whose whole failure mode is invisibility."""
        import inspect

        import database_pg
        src = inspect.getsource(
            database_pg.PostgresDatabase.demote_action_dateless)
        assert 'deadline = NULL' in src
        assert 'parent_actionable = 1' in src


# --------------------------------------------------------------------------- #
# 4 — THE ENFORCEMENT: no fourth site may appear
# --------------------------------------------------------------------------- #

# Every file allowed to strip an action item's deadline, and why. Adding a file
# here is a deliberate act that a reviewer will see in the diff.
SANCTIONED = {
    'todo_promotion.py':  'the in-memory chokepoint (strip_action_deadline)',
    'database.py':        'the durable chokepoint (demote_action_dateless)',
    'database_pg.py':     'the durable chokepoint, Postgres twin',
    'retro_cleanup.py':   ('inlines the FULL demote shape (demoted_deadline '
                           'stash + parent_actionable=1 in the same UPDATE) '
                           'because its batch runs inside one open write '
                           'transaction, where calling the database.py '
                           'chokepoint would open a second connection and '
                           'deadlock SQLite; shape pinned below in '
                           'test_the_sanctioned_files_actually_still_do_'
                           'both_operations'),
}

# Python: nulling the key on a dict.
_PY_NULL_RE = re.compile(r"""\[\s*['"]deadline['"]\s*\]\s*=\s*(None|''|"")""")
# Python: removing the key outright (same effect on the renderer).
_PY_DROP_RE = re.compile(
    r"""(?:\.pop\(\s*['"]deadline['"]|del\s+\w+\[\s*['"]deadline['"]\s*\])""")
# SQL: nulling the column. `deadline = NULL` is unambiguously a WRITE — as a
# comparison it is always false, so SQL spells the read `deadline IS NULL`.
# That is what keeps this precise against a file full of WHERE clauses. The
# negative lookbehind keeps `demoted_deadline = NULL` (the RESTORE path's stash
# clear, which puts a deadline BACK) out of the net.
_SQL_NULL_RE = re.compile(r"(?<![_a-zA-Z])deadline\s*=\s*NULL")
# SQL: blanking the column. Only counted inside a SET clause, since
# `deadline = ''` is a legitimate (and very common) read comparison.
_SQL_BLANK_RE = re.compile(
    r"\bSET\b.*?(?<![_a-zA-Z])deadline\s*=\s*''", re.IGNORECASE)


def _repo_py_files():
    # `.worktrees` holds other sessions' checkouts of this same repo. Their
    # copies of database.py are not shipped code, but they carry the sanctioned
    # chokepoint's own `deadline = NULL` under a path that no longer matches
    # SANCTIONED (which keys on top-level filename), so the scan reported them
    # as offenders. A guard that fires on a teammate's worktree is a guard
    # people learn to ignore, and this one is what stops a fourth silent-delete.
    skip_dirs = {'.git', 'tests', 'node_modules', '__pycache__', 'venv',
                 '.venv', 'scratch', '.claude', '.worktrees', 'docs', 'scripts'}
    for root, dirs, files in os.walk(REPO):
        dirs[:] = [d for d in dirs if d not in skip_dirs]
        for f in files:
            if f.endswith('.py'):
                yield os.path.join(root, f)


def test_no_unsanctioned_deadline_strip_sites():
    """Scan the repo. Any deadline-null site outside the two chokepoints is a
    silent-delete waiting to happen — call strip_action_deadline or
    demote_action_dateless instead of open-coding it.

    This is the mechanism that prevents a fourth instance. Note it deliberately
    covers SQL as well as Python: instance 3 nulled the column in an UPDATE
    statement, so a Python-only or AST-adjacency check would have missed it."""
    offenders = []
    for path in _repo_py_files():
        rel = os.path.relpath(path, REPO)
        if rel in SANCTIONED:
            continue
        try:
            with open(path, encoding='utf-8') as fh:
                lines = fh.readlines()
        except (OSError, UnicodeDecodeError):
            continue
        for n, line in enumerate(lines, 1):
            if line.lstrip().startswith('#'):
                continue
            if (_PY_NULL_RE.search(line) or _PY_DROP_RE.search(line)
                    or _SQL_NULL_RE.search(line)
                    or _SQL_BLANK_RE.search(line)):
                offenders.append(f'{rel}:{n}: {line.strip()[:110]}')

    assert not offenders, (
        'Unsanctioned action-item deadline strip(s) found. Stripping a deadline '
        'without forcing parent_actionable=1 SILENTLY DELETES the row from the '
        'digest (see this module\'s docstring). Use '
        'todo_promotion.strip_action_deadline for in-memory rows or '
        'database.demote_action_dateless for stored rows. If the site genuinely '
        'is not an action-item deadline, add its file to SANCTIONED with a '
        'reason.\n  ' + '\n  '.join(offenders))


def test_the_sanctioned_files_actually_still_do_both_operations():
    """A guard on the guard: the allowlist above must not silently become a way
    to keep a broken chokepoint."""
    import inspect

    import database
    import todo_promotion

    helper = inspect.getsource(todo_promotion.strip_action_deadline)
    assert "item['deadline'] = None" in helper
    assert "item['parent_actionable'] = 1" in helper

    sqlite = inspect.getsource(database.Database.demote_action_dateless)
    assert 'deadline = NULL' in sqlite
    assert 'parent_actionable = 1' in sqlite

    # retro_cleanup inlines the demote inside its batch transaction (see
    # SANCTIONED): every strip statement there must carry the stash and the
    # parent_actionable force in the SAME statement, chokepoint-shaped.
    import retro_cleanup
    src = inspect.getsource(retro_cleanup)
    strips = [m.start() for m in
              re.finditer(r'deadline = NULL, parent_actionable = 1', src)]
    bare = [m.start() for m in re.finditer(r'deadline = NULL(?!,)', src)]
    assert strips, 'retro_cleanup lost its demote-shaped strip statements'
    assert not bare, 'retro_cleanup has a bare deadline strip again'
    for pos in strips:
        stmt = src[max(0, pos - 300):pos]
        assert 'demoted_deadline' in stmt, (
            'a retro_cleanup strip lost its reversibility stash')


def test_every_known_strip_pass_routes_through_the_chokepoint():
    """The scan proves nobody open-codes a strip. This proves the passes that
    legitimately need one actually call the helper, rather than having quietly
    stopped stripping at all."""
    import inspect

    import claude_parser
    import family_filters

    for fn in (claude_parser.apply_availability_deadline_guard,
               family_filters.apply_conditional_policy_demotion):
        src = inspect.getsource(fn)
        assert 'strip_action_deadline(' in src, (
            f'{fn.__module__}.{fn.__name__} no longer routes its deadline strip '
            'through todo_promotion.strip_action_deadline')


# --------------------------------------------------------------------------- #
# 5 — THE OTHER HALF: MINTS, not strips
#
# The scan above only ever sees a row that ARRIVED dated and had its date taken
# away. It is blind to the far larger population: rows MINTED undated with no
# parent_actionable on them at all. Measured against prod 2026-08-03 — 969 such
# rows, 45 customers, ~41% real parent obligations — versus the 11 rows the
# strip class ever produced.
#
# WHY THIS IS AN AST SCAN AND NOT A GREP. A text grep for "an action built
# without parent_actionable" was measured at 29 false positives in 32 hits: the
# codebase is full of dicts that carry a 'task' key and are READ shapes, not
# mints (admin diagnostic payloads, QA projections, recall-review rows). The
# discriminator that separates them cleanly is whether the author WROTE OUT an
# undated deadline: `'deadline': None` next to `'task'` is an unambiguous
# declaration that this dict is an undated action item, and no read projection
# in the repo does that. On the current tree this rule has ZERO hits, so a new
# one is signal.
#
# DELIBERATELY PRECISION-OVER-RECALL. A dict whose deadline is a dynamic
# expression (`'deadline': item.get('deadline')`) is NOT flagged — it may well
# be dated, and flagging it is what made the grep useless. Those are covered at
# runtime instead, by the durable chokepoint inside add_action_item, which is
# the reason that chokepoint exists.
# --------------------------------------------------------------------------- #

import ast   # noqa: E402  (kept beside the scan it belongs to)

# Files allowed to write a literal-undated action dict WITHOUT a
# parent_actionable, and why. Empty on purpose: there is currently no legitimate
# reason to mint one, and an addition here should be argued in review.
MINT_SANCTIONED: dict = {}


def _const_str_keys(node):
    """{key_string: value_node} for the constant-string keys of a dict literal."""
    out = {}
    for k, v in zip(node.keys, node.values):
        if isinstance(k, ast.Constant) and isinstance(k.value, str):
            out[k.value] = v
    return out


def _is_literal_undated(node):
    return isinstance(node, ast.Constant) and (
        node.value is None or node.value == '')


def _parsed_repo_modules():
    for path in _repo_py_files():
        rel = os.path.relpath(path, REPO)
        try:
            with open(path, encoding='utf-8') as fh:
                tree = ast.parse(fh.read())
        except (OSError, UnicodeDecodeError, SyntaxError):
            continue
        yield rel, tree


def test_no_action_dict_is_minted_undated_without_parent_actionable():
    """Scan the repo for a dict literal that declares itself an UNDATED action
    item (`'task'` + `'deadline': None`) and carries no parent_actionable.

    Such a row renders NOWHERE: on_your_list_member requires
    parent_actionable == '1', so NULL is treated exactly like a deliberate 0
    even though nobody decided anything. It is not hidden, carries no
    hidden_reason, never reaches the recoverable Hidden footer, is excluded
    from the family timeline, and is then destroyed by cleanup_old_records 30
    days later. That is the same silent delete the strip half of this file
    exists to prevent, arrived at from the other direction."""
    offenders = []
    for rel, tree in _parsed_repo_modules():
        if rel in MINT_SANCTIONED:
            continue
        for node in ast.walk(tree):
            if not isinstance(node, ast.Dict):
                continue
            keys = _const_str_keys(node)
            if 'task' not in keys or 'deadline' not in keys:
                continue
            if 'parent_actionable' in keys:
                continue
            if _is_literal_undated(keys['deadline']):
                offenders.append(f'{rel}:{node.lineno}')

    assert not offenders, (
        'Undated action item(s) minted with no parent_actionable. An UNDATED '
        "action renders only when todo_promotion.on_your_list_member passes it, "
        "and that requires parent_actionable == '1' — so this row renders "
        'nowhere, is not hidden, reaches no Hidden footer, and is deleted at 30 '
        'days with no trace. Set parent_actionable=1 in the literal (see '
        'claude_parser._recover_pdf_pointers and '
        'family_filters.apply_conditional_policy_demotion), or call '
        'todo_promotion.mint_undated_actionable.\n  ' + '\n  '.join(offenders))


def test_no_add_action_item_call_mints_undated_without_a_tag():
    """The call-site half of the same rule. `add_action_item` defaults
    `deadline=None`, so a call that omits the kwarg (or passes a literal
    None/'') is definitionally minting an UNDATED row; if it also omits
    parent_actionable, that row is born unreachable.

    Same precision rule as above: a dynamic deadline expression is not flagged,
    because it may be dated. Zero hits on the current tree."""
    offenders = []
    for rel, tree in _parsed_repo_modules():
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            fname = getattr(node.func, 'attr', None) or getattr(
                node.func, 'id', None)
            if fname != 'add_action_item':
                continue
            kwargs = {k.arg: k.value for k in node.keywords if k.arg}
            if 'parent_actionable' in kwargs:
                continue
            if 'deadline' not in kwargs or _is_literal_undated(
                    kwargs['deadline']):
                offenders.append(f'{rel}:{node.lineno}')

    assert not offenders, (
        'add_action_item call(s) minting an UNDATED row with no '
        'parent_actionable. Pass parent_actionable=1, or pass the deadline the '
        'row actually has.\n  ' + '\n  '.join(offenders))


def test_the_scan_actually_catches_a_violating_mint():
    """A guard on the guard: the rule above is only worth anything if it FAILS
    on the shape it claims to catch. Runs the identical predicate over a
    synthetic module, so a future 'simplification' of the scan that quietly
    stops matching is caught here rather than in prod."""
    violating = (
        "actions.append({\n"
        "    'task': 'Register for the 2026-2027 Afterschool Program',\n"
        "    'deadline': None,\n"
        "    'urgency': 'medium',\n"
        "    'child': 'Family',\n"
        "})\n")
    compliant = violating.replace(
        "    'urgency': 'medium',\n",
        "    'urgency': 'medium',\n    'parent_actionable': 1,\n")
    dated = violating.replace("'deadline': None", "'deadline': '2026-09-01'")

    def _hits(src):
        found = []
        for node in ast.walk(ast.parse(src)):
            if not isinstance(node, ast.Dict):
                continue
            keys = _const_str_keys(node)
            if 'task' not in keys or 'deadline' not in keys:
                continue
            if 'parent_actionable' in keys:
                continue
            if _is_literal_undated(keys['deadline']):
                found.append(node.lineno)
        return found

    assert _hits(violating), 'the scan must flag an untagged undated mint'
    assert not _hits(compliant), 'a parent_actionable=1 mint must pass'
    assert not _hits(dated), 'a DATED mint needs no tag and must not be flagged'


def test_both_mint_chokepoints_still_do_the_work():
    """The mirror of test_the_sanctioned_files_actually_still_do_both_operations
    for the mint half: the in-memory chokepoint (the parser's final pass) and
    the durable one (both database backends) must still be wired up."""
    import inspect

    import claude_parser
    import database
    import database_pg

    # run_post_extraction_pipeline, not parse_emails: that is the SHARED pass
    # list production and the september_class_audit replay instrument both run,
    # so putting the stamp there means the instrument measures what ships.
    parser_src = inspect.getsource(
        claude_parser.ClaudeParser.run_post_extraction_pipeline)
    assert 'mint_undated_actionable' in parser_src, (
        'the parser pipeline no longer applies the undated-mint invariant to '
        'its action_items — every untagged undated to-do the model emits goes '
        'back to rendering nowhere')

    for mod, cls in ((database, database.Database),
                     (database_pg, database_pg.PostgresDatabase)):
        src = inspect.getsource(cls.add_action_item)
        assert 'resolve_minted_parent_actionable' in src, (
            f'{mod.__name__}.add_action_item lost the durable half of the '
            'undated-mint invariant; the two backends must not drift on an '
            'invariant whose failure mode is invisibility')
