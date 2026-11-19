"""The auditor must never report a clean board it did not earn.

Every case here is shaped by a real Production Log value or a real failure
mode. The blocking property is the last class: an outage must never render
as "nothing missing" -- that is the only way a checker like this can be
worse than not having one.
"""

import os
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import production_log_audit as pla  # noqa: E402


class TestShaExtraction(unittest.TestCase):
    """Real `Commit` field values, copied from the live board."""

    def test_two_shas_plus_a_pr_number(self):
        self.assertEqual(
            pla.shas_in_commit_field('a92c700 + 859c75d (PR #192)'),
            {'a92c700', '859c75d'})

    def test_pr_number_is_never_a_sha(self):
        self.assertEqual(pla.shas_in_commit_field('(PR #192)'), set())

    def test_no_code_change_yields_nothing(self):
        self.assertEqual(pla.shas_in_commit_field('n/a (no code change)'), set())

    def test_long_chain_of_shas(self):
        got = pla.shas_in_commit_field(
            '16112250 + 5111283a + db3b1a5d + 97ca7f0d + 7b1bf392 + e2b81d4d')
        self.assertEqual(len(got), 6)
        self.assertIn('db3b1a5d', got)

    def test_parenthetical_live_sha_counts(self):
        self.assertEqual(
            pla.shas_in_commit_field('94e1b76b + 3ab7ac0e (live 520278f8)'),
            {'94e1b76b', '3ab7ac0e', '520278f8'})

    def test_empty_and_none_are_safe(self):
        self.assertEqual(pla.shas_in_commit_field(''), set())
        self.assertEqual(pla.shas_in_commit_field(None), set())

    def test_a_date_is_not_a_sha(self):
        self.assertEqual(pla.shas_in_commit_field('2026-08-27'), set())


class TestShaMatching(unittest.TestCase):
    def test_short_row_covers_full_commit(self):
        # The board records 7 chars; git hands us 40.
        self.assertTrue(pla.sha_is_logged(
            'a59aa8912345678901234567890123456789abcd', {'a59aa89'}))

    def test_full_row_covers_short_commit(self):
        self.assertTrue(pla.sha_is_logged(
            'a59aa89', {'a59aa8912345678901234567890123456789abcd'}))

    def test_unrelated_sha_does_not_match(self):
        self.assertFalse(pla.sha_is_logged('da01ada', {'a59aa89', '93e6d95'}))

    def test_empty_sha_never_matches(self):
        self.assertFalse(pla.sha_is_logged('', {'a59aa89'}))


class TestDocsOnlyExemption(unittest.TestCase):
    """CLAUDE.md exempts docs, memory files and agent config."""

    def test_docs_only_commit_is_exempt(self):
        self.assertTrue(pla.is_docs_only(
            ['CLAUDE.md', 'AGENTS.md', 'docs/plans/2026-08-27-ledger.md']))

    def test_memory_and_cursor_config_are_exempt(self):
        self.assertTrue(pla.is_docs_only(
            ['memory/lup_notes.md', '.cursor/rules/voice.mdc']))

    def test_one_code_file_makes_it_countable(self):
        self.assertFalse(pla.is_docs_only(['CLAUDE.md', 'oneshot_digest.py']))

    def test_tests_are_not_exempt(self):
        # A tests-only change still ships behaviour we promised; the
        # protocol does not exempt it.
        self.assertFalse(pla.is_docs_only(['tests/test_letter_ledger.py']))

    def test_unreadable_file_list_is_never_exempt(self):
        # We would rather flag a commit we could not read than forgive it.
        self.assertFalse(pla.is_docs_only([]))
        self.assertFalse(pla.is_docs_only(None))


class TestGitLogParsing(unittest.TestCase):
    def _log(self, *records):
        return ''.join('\x1e' + r for r in records)

    def test_parses_sha_date_subject_and_files(self):
        raw = self._log(
            'a59aa8900000000000000000000000000000abcd\x1f'
            '2026-08-28T00:20:11+00:00\x1fLetter ledger: row identity\n'
            'letter_ledger.py\ntests/test_letter_ledger.py\n')
        got = pla.parse_git_log(raw)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['short'], 'a59aa89')
        self.assertEqual(got[0]['date'], '2026-08-28')
        self.assertEqual(got[0]['subject'], 'Letter ledger: row identity')
        self.assertEqual(got[0]['files'],
                         ['letter_ledger.py', 'tests/test_letter_ledger.py'])

    def test_a_subject_with_punctuation_does_not_break_the_parse(self):
        raw = self._log(
            'da01ada0000000000000000000000000000abcde\x1f2026-08-27T10:00:00Z\x1f'
            'Fix: "first day" -- 1 of 2, see #193\noneshot_digest.py\n')
        got = pla.parse_git_log(raw)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['subject'], 'Fix: "first day" -- 1 of 2, see #193')

    def test_commit_with_no_files_still_parses(self):
        raw = self._log('abc1234000000000000000000000000000000000\x1f'
                        '2026-08-27T10:00:00Z\x1fEmpty\n')
        got = pla.parse_git_log(raw)
        self.assertEqual(got[0]['files'], [])

    def test_empty_output_is_no_commits(self):
        self.assertEqual(pla.parse_git_log(''), [])
        self.assertEqual(pla.parse_git_log(None), [])


class TestFindGaps(unittest.TestCase):
    def _c(self, sha, files=('web_server.py',), subject='x', shas=None):
        return {'sha': sha, 'short': sha[:7], 'date': '2026-08-28',
                'subject': subject, 'files': list(files),
                'shas': set(shas or [sha])}

    def test_logged_commit_is_not_a_gap(self):
        gaps, _ = self._run([self._c('a59aa89')], {'a59aa89'})
        self.assertEqual(gaps, [])

    def test_unlogged_commit_is_a_gap(self):
        gaps, _ = self._run([self._c('da01ada')], {'a59aa89'})
        self.assertEqual(len(gaps), 1)

    def test_docs_only_gap_is_reported_separately_not_dropped(self):
        gaps, skipped = self._run([self._c('da01ada', files=('CLAUDE.md',))], set())
        self.assertEqual(gaps, [])
        self.assertEqual(len(skipped), 1)

    def _run(self, commits, logged):
        return pla.find_gaps(commits, logged)


class TestNeverAFalseAllClear(unittest.TestCase):
    """The blocking property. An outage must read as unknown, never clean."""

    class _DeadNotion:
        def query_database_pages(self, db_id):
            raise RuntimeError('Notion 502')

    class _OkNotion:
        def query_database_pages(self, db_id):
            return []

    def test_unreadable_git_is_not_ok_and_reports_zero_missing(self):
        res = pla.audit(self._OkNotion(), days=3, repo_dir='/nonexistent-repo')
        self.assertFalse(res['ok'])
        self.assertTrue(res['reason'])
        self.assertEqual(res['missing'], 0)   # count is meaningless when not ok

    def test_dead_notion_is_not_ok(self):
        res = pla.audit(self._DeadNotion(), days=1)
        self.assertFalse(res['ok'])
        self.assertIn('Production Log', res['reason'])

    def test_read_git_log_returns_a_reason_not_an_empty_list(self):
        commits, why = pla.read_git_log(3, repo_dir='/nonexistent-repo')
        self.assertIsNone(commits)
        self.assertTrue(why)


class TestClampDays(unittest.TestCase):
    def test_default_on_garbage(self):
        self.assertEqual(pla.clamp_days('abc'), pla.DEFAULT_DAYS)
        self.assertEqual(pla.clamp_days(None), pla.DEFAULT_DAYS)

    def test_clamped_to_range(self):
        self.assertEqual(pla.clamp_days(0), 1)
        self.assertEqual(pla.clamp_days(999), pla.MAX_DAYS)
        self.assertEqual(pla.clamp_days('7'), 7)


class TestFlagDefaultOff(unittest.TestCase):
    def setUp(self):
        os.environ.pop('PRODUCTION_LOG_AUDIT_ENABLED', None)

    tearDown = setUp

    def test_default_off(self):
        self.assertFalse(pla.audit_enabled())

    def test_on_variants(self):
        for v in ('1', 'true', 'yes', 'on', 'ON'):
            os.environ['PRODUCTION_LOG_AUDIT_ENABLED'] = v
            self.assertTrue(pla.audit_enabled(), v)


class TestDayLevelAlarm(unittest.TestCase):
    """The alarm is a day nobody wrote anything for. A day that DID get
    rows never raises one, however many of its commit codes are missing --
    that noise is what made the per-change version unreadable."""

    def _u(self, sha, day, files=('web_server.py',)):
        return {'sha': sha, 'short': sha[:7], 'date': day, 'subject': 's',
                'files': list(files), 'shas': {sha}}

    def test_a_day_with_no_row_is_the_alarm(self):
        got = pla.days_with_no_row(
            [self._u('aaaaaaa', '2026-08-25')], {'2026-08-26': 3})
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]['day'], '2026-08-25')

    def test_one_row_clears_the_day_however_many_changes_landed(self):
        units = [self._u(f'{i:07d}', '2026-08-25') for i in range(9)]
        self.assertEqual(pla.days_with_no_row(units, {'2026-08-25': 1}), [])

    def test_a_docs_only_day_owes_nothing(self):
        got = pla.days_with_no_row(
            [self._u('aaaaaaa', '2026-08-25', files=('CLAUDE.md',))], {})
        self.assertEqual(got, [])

    def test_days_are_newest_first(self):
        units = [self._u('aaaaaaa', '2026-08-24'),
                 self._u('bbbbbbb', '2026-08-26')]
        got = pla.days_with_no_row(units, {})
        self.assertEqual([d['day'] for d in got],
                         ['2026-08-26', '2026-08-24'])

    def test_rows_are_dated_by_their_own_date_field(self):
        rows = [{'properties': {'Date': '2026-08-25', 'Commit': 'abc1234'}},
                {'properties': {'Date': '2026-08-25T00:00:00', 'Commit': ''}},
                {'properties': {'Date': None, 'Commit': 'x'}}]
        self.assertEqual(pla.rows_by_day(rows), {'2026-08-25': 2})


class TestCardBody(unittest.TestCase):
    def _days(self, n, per=2):
        return [{'day': f'2026-08-{25 - i:02d}',
                 'units': [{'short': f'{j:07d}', 'subject': f'change {j}'}
                           for j in range(per)]}
                for i in range(n)]

    def _unmatched(self, n):
        return [{'short': f'{i:07d}', 'date': '2026-08-27',
                 'subject': f'u{i}'} for i in range(n)]

    def test_carries_the_marker_so_the_next_run_finds_its_own_card(self):
        body = pla.build_card_body(self._days(1), [], 3, 10, 1, 'now')
        self.assertIn(pla.CARD_MARKER, body)

    def test_each_missed_day_is_a_checkbox(self):
        body = pla.build_card_body(self._days(3), [], 3, 10, 0, 'now')
        self.assertEqual(body.count('- [ ]'), 3)

    def test_unmatched_are_listed_but_never_as_checkboxes(self):
        body = pla.build_card_body([], self._unmatched(4), 3, 10, 0, 'now')
        self.assertEqual(body.count('- [ ]'), 0)
        self.assertIn('NOT counted above', body)
        self.assertIn('not an alarm', body)

    def test_a_clean_audit_says_so_plainly(self):
        body = pla.build_card_body([], [], 3, 10, 0, 'now')
        self.assertIn('Nothing to do', body)

    def test_a_long_day_truncates_its_change_list(self):
        body = pla.build_card_body(self._days(1, per=20), [], 3, 40, 0, 'now')
        self.assertIn('and 14 more that day', body)

    def test_singular_plural_reads_like_english(self):
        one = pla.build_card_body(self._days(1), [], 1, 1, 1, 'now')
        self.assertIn('on 1 day in the last 1 day ', one)
        many = pla.build_card_body(self._days(2), [], 3, 5, 0, 'now')
        self.assertIn('on 2 days in the last 3 days ', many)


class TestWriteBehaviour(unittest.TestCase):
    """It may create its OWN card and append to it. Nothing else."""

    class _Notion:
        def __init__(self, rows=None, body=''):
            self.rows, self.body = rows or [], body
            self.created, self.appended = [], []

        def query_database_pages(self, db_id):
            if db_id == pla.PRODUCTION_LOG_DB:
                return []
            return self.rows

        def get_page_content(self, page_id):
            return self.body

        def update_page_content(self, page_id, content):
            self.appended.append((page_id, content))

        def create_database_page(self, db_id, props, markdown=''):
            self.created.append((db_id, props, markdown))
            return {'id': 'new', 'url': 'http://x'}

    def _commits(self):
        return [{'sha': 'd' * 40, 'short': 'ddddddd', 'date': '2026-08-28',
                 'subject': 'unlogged', 'files': ['web_server.py'],
                 'shas': {'d' * 40}}]

    def _audit(self, notion, write):
        import unittest.mock as mock
        with mock.patch.object(pla, 'read_units',
                               return_value=(self._commits(), None)):
            return pla.audit(notion, days=3, write=write)

    def test_dry_run_writes_nothing(self):
        n = self._Notion()
        res = self._audit(n, write=False)
        self.assertEqual(res['missing'], 1)
        self.assertEqual(n.created, [])
        self.assertEqual(n.appended, [])
        self.assertIsNone(res['wrote'])

    def test_first_run_creates_one_card(self):
        n = self._Notion()
        res = self._audit(n, write=True)
        self.assertEqual(len(n.created), 1)
        self.assertEqual(n.created[0][0], pla.CURSOR_TASKS_DB)
        self.assertEqual(n.created[0][1]['Name'], pla.CARD_TITLE)
        self.assertEqual(res['wrote']['action'], 'created')

    def test_second_run_appends_instead_of_spamming_the_board(self):
        n = self._Notion(
            rows=[{'id': 'p1', 'url': 'u', 'title': pla.CARD_TITLE,
                   'properties': {'Column': 'In progress'}}],
            body='old body\n' + pla.CARD_MARKER)
        res = self._audit(n, write=True)
        self.assertEqual(n.created, [])
        self.assertEqual(len(n.appended), 1)
        self.assertEqual(res['wrote']['action'], 'appended')

    def test_a_human_card_with_the_same_title_is_never_written_into(self):
        # No marker in the body => not ours => make our own instead.
        n = self._Notion(
            rows=[{'id': 'human', 'url': 'u', 'title': pla.CARD_TITLE,
                   'properties': {'Column': 'In progress'}}],
            body='Alix wrote this by hand')
        self._audit(n, write=True)
        self.assertEqual(n.appended, [])
        self.assertEqual(len(n.created), 1)

    def test_a_done_card_is_not_reopened(self):
        n = self._Notion(
            rows=[{'id': 'p1', 'url': 'u', 'title': pla.CARD_TITLE,
                   'properties': {'Column': 'Done'}}],
            body=pla.CARD_MARKER)
        self._audit(n, write=True)
        self.assertEqual(n.appended, [])
        self.assertEqual(len(n.created), 1)

    def test_no_gaps_writes_nothing_even_when_write_is_on(self):
        import unittest.mock as mock
        n = self._Notion()
        with mock.patch.object(pla, 'read_units', return_value=([], None)):
            res = pla.audit(n, days=3, write=True)
        self.assertTrue(res['ok'])
        self.assertEqual(res['missing'], 0)
        self.assertEqual(n.created, [])

    def test_a_failed_write_is_not_reported_as_a_clean_run(self):
        import unittest.mock as mock

        class _Broken(self._Notion.__mro__[0]):
            def create_database_page(self, db_id, props, markdown=''):
                raise RuntimeError('Notion 500')

        n = _Broken()
        with mock.patch.object(pla, 'read_units',
                               return_value=(self._commits(), None)):
            res = pla.audit(n, days=3, write=True)
        self.assertFalse(res['ok'])
        self.assertIn('could not be written', res['reason'])


class TestUnitCoverage(unittest.TestCase):
    """A PR merge is written down when ANY commit it carried is recorded.

    Measured 2026-08-28: four days on this repo carried 108 commits but
    only 66 things landed on main. A row records whichever SHAs the author
    had to hand, so requiring the exact one would flag nearly everything.
    """

    def _merge(self, sha, members):
        return {'sha': sha, 'short': sha[:7], 'date': '2026-08-28',
                'subject': 'a PR', 'files': ['oneshot_digest.py'],
                'shas': {sha} | set(members)}

    def test_a_member_sha_covers_the_whole_merge(self):
        # Real shape: row "bcedd5d + 8fe62bb + 23f28a5" recorded branch
        # commits; the merge itself has a different SHA.
        unit = self._merge('23f28a5', {'bcedd5d', '8fe62bb'})
        self.assertTrue(pla.unit_is_logged(unit, {'8fe62bb'}))

    def test_the_merge_sha_alone_also_covers_it(self):
        unit = self._merge('23f28a5', {'bcedd5d'})
        self.assertTrue(pla.unit_is_logged(unit, {'23f28a5'}))

    def test_an_unrelated_sha_does_not_cover_it(self):
        unit = self._merge('23f28a5', {'bcedd5d'})
        self.assertFalse(pla.unit_is_logged(unit, {'a59aa89'}))

    def test_a_unit_with_no_shas_key_falls_back_to_its_own_sha(self):
        self.assertTrue(pla.unit_is_logged({'sha': 'a59aa89'}, {'a59aa89'}))

    def test_gaps_count_units_not_commits(self):
        units = [self._merge('23f28a5', {'bcedd5d', '8fe62bb', 'cafe123'}),
                 self._merge('037903c', {'c5133d7', 'eab5e32'})]
        gaps, _ = pla.find_gaps(units, {'cafe123'})
        self.assertEqual(len(gaps), 1)
        self.assertEqual(gaps[0]['short'], '037903c')


class TestExpansionCapIsSafe(unittest.TestCase):
    """The expansion cap may cost a false alarm. It must never buy a
    false all-clear -- an unexpanded merge is matched on its own SHA
    only, which can only make it look MISSING."""

    def test_unexpanded_merge_without_its_own_sha_reads_as_a_gap(self):
        unit = {'sha': 'deadbee', 'short': 'deadbee', 'date': '2026-08-28',
                'subject': 'unexpanded merge', 'files': ['x.py'],
                'shas': {'deadbee'}}
        self.assertFalse(pla.unit_is_logged(unit, {'bcedd5d'}))

    def test_expand_merge_falls_back_to_the_merge_itself_on_failure(self):
        members, files = pla.expand_merge('nope', repo_dir='/nonexistent-repo')
        self.assertEqual(members, {'nope'})
        self.assertEqual(files, [])


class TestReadUnitsOnThisRepo(unittest.TestCase):
    """Reads the real repository, so the git plumbing is exercised for
    real rather than only against a fixture."""

    def test_units_cover_every_raw_commit(self):
        """Every non-merge commit that landed in the window belongs to some
        unit. (Not "fewer units than commits": a merge inside the window
        whose member commits are older than the window is one unit with no
        raw commit in it, which made the old count assertion fail for a
        few minutes after each such merge's 4-day anniversary.)"""
        units, why = pla.read_units(4)
        if units is None:
            self.skipTest(f'no git history here: {why}')
        commits, _ = pla.read_git_log(4)
        if not units and not commits:
            # A quiet stretch is not a failure: when nothing has landed on
            # main for four days there is nothing to cover. Asserting
            # "some history" here turned the whole suite red on the fifth
            # quiet day (Nov 12 to Nov 18, 2026).
            self.skipTest('nothing landed on main in the last 4 days')
        covered = set().union(*(u['shas'] for u in units))
        missing = [c['sha'] for c in commits or []
                   if c['sha'].lower() not in covered]
        self.assertEqual(missing, [])

    def test_every_unit_carries_itself_in_its_sha_set(self):
        units, why = pla.read_units(4)
        if units is None:
            self.skipTest(f'no git history here: {why}')
        for u in units:
            self.assertIn(u['sha'].lower(), u['shas'])


class TestMergeDetectionIsByParentCount(unittest.TestCase):
    """`--first-parent` shows the first-parent DIFF since git 2.36, so a
    merge does list files and the old "no files means merge" tell never
    fired. Expansion was dead code and ~37% of landed work read as
    unrecorded forever."""

    def test_parents_are_parsed(self):
        raw = ('\x1e' + 'a' * 40 + '\x1f2026-08-28\x1fa merge\x1f'
               + 'b' * 40 + ' ' + 'c' * 40 + '\nweb_server.py\n')
        got = pla.parse_git_log(raw)
        self.assertTrue(got[0]['is_merge'])

    def test_a_single_parent_commit_is_not_a_merge(self):
        raw = ('\x1e' + 'a' * 40 + '\x1f2026-08-28\x1fplain\x1f'
               + 'b' * 40 + '\nweb_server.py\n')
        self.assertFalse(pla.parse_git_log(raw)[0]['is_merge'])

    def test_a_merge_that_lists_files_is_still_a_merge(self):
        # The exact case the old detector got wrong.
        raw = ('\x1e' + 'a' * 40 + '\x1f2026-08-28\x1fMerge PR\x1f'
               + 'b' * 40 + ' ' + 'c' * 40 + '\noneshot_digest.py\n')
        got = pla.parse_git_log(raw)
        self.assertTrue(got[0]['is_merge'])
        self.assertEqual(got[0]['files'], ['oneshot_digest.py'])

    def test_a_merge_expands_no_matter_how_old_the_last_real_one_is(self):
        # Main is often squash-only. Looking back a few more days only
        # postpones the same false failure. This history always contains
        # one two-parent merge, so the check does not depend on age.
        if pla._git(['--version'])[0] is None:
            self.skipTest('git is not installed')
        env = dict(os.environ, TZ='UTC',
                   GIT_AUTHOR_NAME='Test', GIT_AUTHOR_EMAIL='test@example.com',
                   GIT_COMMITTER_NAME='Test',
                   GIT_COMMITTER_EMAIL='test@example.com')

        def git(args, cwd):
            out = subprocess.run(
                ['git', *args], cwd=cwd, env=env,
                capture_output=True, text=True)
            self.assertEqual(out.returncode, 0, out.stderr or out.stdout)
            return out.stdout

        with tempfile.TemporaryDirectory() as tmp:
            origin = os.path.join(tmp, 'origin.git')
            work = os.path.join(tmp, 'work')
            git(['init', '--bare', '-b', 'main', origin], tmp)
            git(['init', '-b', 'main', work], tmp)
            git(['remote', 'add', 'origin', origin], work)
            git(['config', 'user.email', 'test@example.com'], work)
            git(['config', 'user.name', 'Test'], work)
            with open(os.path.join(work, 'a.txt'), 'w', encoding='utf-8') as fh:
                fh.write('a\n')
            git(['add', 'a.txt'], work)
            git(['commit', '-m', 'start'], work)
            git(['checkout', '-b', 'side'], work)
            with open(os.path.join(work, 'b.txt'), 'w', encoding='utf-8') as fh:
                fh.write('b\n')
            git(['add', 'b.txt'], work)
            git(['commit', '-m', 'side work'], work)
            side = git(['rev-parse', 'HEAD'], work).strip()
            git(['checkout', 'main'], work)
            git(['merge', '--no-ff', 'side', '-m', 'Merge side'], work)
            merge = git(['rev-parse', 'HEAD'], work).strip()
            git(['push', 'origin', 'main'], work)

            units, why = pla.read_units(4, repo_dir=work, branch='origin/main')
            self.assertIsNotNone(units, why)
            expanded = [u for u in units if u['sha'].lower() == merge.lower()]
            self.assertEqual(len(expanded), 1)
            self.assertGreater(len(expanded[0]['shas']), 1)
            self.assertIn(side.lower(), expanded[0]['shas'])
            self.assertIn('b.txt', expanded[0]['files'])


class TestTheAuditMeasuresAgainstWhatIsLive(unittest.TestCase):
    """Live-only rule (founder 2026-09-20). The Production Log records
    what a customer can see, so "shipped with nothing written down" has to
    mean shipped, not merged. Deploys here are batched, so against `main`
    everything merged since the last deploy would alarm as an unwritten
    row when it is really work correctly waiting for its deploy."""

    def test_a_ceiling_narrows_the_walk_to_that_commit(self):
        everything, why = pla.read_units(30)
        if everything is None:
            self.skipTest(f'no git history here: {why}')
        if len(everything) < 3:
            self.skipTest('not enough history to have a ceiling below the tip')
        # Pretend the deploy stopped a couple of changes back.
        older = everything[2]['sha']
        narrowed, why = pla.read_units(30, ceiling=older)
        self.assertIsNotNone(narrowed, why)
        self.assertLess(len(narrowed), len(everything))
        shipped = {u['sha'] for u in narrowed}
        # The changes above the ceiling are merged but not live, so the
        # audit must not be able to see them at all.
        self.assertNotIn(everything[0]['sha'], shipped)
        self.assertIn(older, shipped)

    def test_the_result_says_which_question_it_answered(self):
        class _Ok:
            def query_database_pages(self, db_id):
                return []

        head, _ = pla._git(['rev-parse', 'HEAD'])
        if not head:
            self.skipTest('no git history here')
        head = head.strip()

        with_ceiling = pla.audit(_Ok(), days=1, ceiling=head)
        self.assertIn(head[:12], with_ceiling['measured_against'])

        without = pla.audit(_Ok(), days=1)
        # A clean answer must never leave a reader guessing whether it
        # came from the site or from main.
        self.assertIn('main', without['measured_against'])
        self.assertIn('unreadable', without['measured_against'])


class TestStaleHistoryIsRefusedNotReportedClean(unittest.TestCase):
    """The web service reads a DEPLOY-TIME checkout and deploys are
    batched, so without a fetch everything merged since the last deploy is
    invisible and the board reads clean. That is the false all-clear."""

    def test_a_failed_fetch_stops_the_audit(self):
        import unittest.mock as mock

        class _Ok:
            def query_database_pages(self, db_id):
                return []

        with mock.patch.object(pla, 'fetch_branch',
                               return_value='network down'):
            res = pla.audit(_Ok(), days=3)
        self.assertFalse(res['ok'])
        self.assertIn('network down', res['reason'])
        self.assertEqual(res['missing'], 0)

    def test_read_units_returns_the_fetch_reason(self):
        import unittest.mock as mock
        with mock.patch.object(pla, 'fetch_branch', return_value='no remote'):
            units, why = pla.read_units(3)
        self.assertIsNone(units)
        self.assertIn('no remote', why)


class TestCardIsOnlyWrittenForARealAlarm(unittest.TestCase):
    """Appending "Nothing to do" nightly to a card titled "Changes that
    shipped with nothing written down" is how a board stops being read."""

    class _Notion:
        def __init__(self):
            self.created, self.appended = [], []

        def query_database_pages(self, db_id):
            return []

        def get_page_content(self, page_id):
            return ''

        def update_page_content(self, page_id, content):
            self.appended.append(content)

        def create_database_page(self, db_id, props, markdown=''):
            self.created.append(props)
            return {'id': 'n', 'url': 'u'}

    def _audit(self, units, rows):
        import unittest.mock as mock

        class _N(self._Notion):
            def query_database_pages(inner, db_id):
                return rows if db_id == pla.PRODUCTION_LOG_DB else []

        n = _N()
        with mock.patch.object(pla, 'read_units', return_value=(units, None)):
            return n, pla.audit(n, days=3, write=True)

    def test_unmatched_only_writes_no_card(self):
        # Work landed, the day DID get a row, but the row records a
        # different SHA. That is a tidy-up note, not an alarm.
        units = [{'sha': 'd' * 40, 'short': 'ddddddd', 'date': '2026-08-28',
                  'subject': 'follow-up', 'files': ['web_server.py'],
                  'shas': {'d' * 40}}]
        rows = [{'properties': {'Date': '2026-08-28', 'Commit': 'abc1234'}}]
        n, res = self._audit(units, rows)
        self.assertTrue(res['ok'])
        self.assertEqual(res['missing'], 0)
        self.assertEqual(len(res['unmatched']), 1)
        self.assertEqual(n.created, [])
        self.assertEqual(n.appended, [])

    def test_a_day_with_no_row_does_write_a_card(self):
        units = [{'sha': 'd' * 40, 'short': 'ddddddd', 'date': '2026-08-28',
                  'subject': 'unlogged', 'files': ['web_server.py'],
                  'shas': {'d' * 40}}]
        n, res = self._audit(units, [])
        self.assertEqual(res['missing'], 1)
        self.assertEqual(len(n.created), 1)


class TestABrokenBoardLookupNeverDuplicatesTheCard(unittest.TestCase):
    def test_lookup_failure_is_an_error_not_a_second_card(self):
        import unittest.mock as mock

        class _N:
            def __init__(self):
                self.created = []

            def query_database_pages(self, db_id):
                if db_id == pla.PRODUCTION_LOG_DB:
                    return []
                raise RuntimeError('Notion 502')

            def create_database_page(self, db_id, props, markdown=''):
                self.created.append(props)
                return {'id': 'n', 'url': 'u'}

        units = [{'sha': 'd' * 40, 'short': 'ddddddd', 'date': '2026-08-28',
                  'subject': 'unlogged', 'files': ['web_server.py'],
                  'shas': {'d' * 40}}]
        n = _N()
        with mock.patch.object(pla, 'read_units', return_value=(units, None)):
            res = pla.audit(n, days=3, write=True)
        self.assertFalse(res['ok'])
        self.assertIn('Cursor Tasks', res['reason'])
        self.assertEqual(n.created, [], 'must not create a duplicate card')

    def test_find_open_card_reports_the_error(self):
        class _Dead:
            def query_database_pages(self, db_id):
                raise RuntimeError('boom')

        row, err = pla.find_open_card(_Dead())
        self.assertIsNone(row)
        self.assertIn('boom', err)


if __name__ == '__main__':
    unittest.main()
