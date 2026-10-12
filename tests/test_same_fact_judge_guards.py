"""The two gaps Astra's review of PR 633 found once the repeat-spotter ran
for every family (2026-10-11). Each case injects a wrong or stale AI answer
on purpose: the code's checks must hold whatever the judge says.
"""
import pytest

import same_fact_judge as sfj
from tests.test_same_fact_oct4 import FakeJudge, ac, ev, _parsed, _verdicts


@pytest.fixture(autouse=True)
def _fresh_cache():
    sfj._CACHE.clear()
    yield
    sfj._CACHE.clear()


KIDS = [{'name': 'Mia'}]


class TestRealAskNeverSwallowsItsEvent:
    def _run(self, task, verdict='same', quote='Class trip to zoo'):
        e = ev('Zoo field trip', '2026-10-15', '', 'Mia', 'Class trip to zoo.',
               gmail_id='g', event_id='e-zoo')
        t = ac(task, '2026-10-15', 'Mia', 'Class trip to zoo.', gmail_id='g',
               _action_id='a-zoo')
        parsed = _parsed([e], [t])
        n = sfj.apply(parsed, KIDS, client=FakeJudge(_verdicts((verdict, quote))),
                      model='m')
        return n, e, t

    @pytest.mark.parametrize('task', [
        'Pay the $50 zoo trip fee',
        'Sign the zoo trip permission form',
        'Reply to the teacher about the zoo trip',
        'RSVP for the zoo trip',
    ])
    def test_same_keeps_the_event_beside_a_real_ask(self, task):
        n, e, t = self._run(task)
        assert n == 0
        assert not e.get('_check_hidden') and not t.get('_check_hidden')
        assert not t.get('_judged_prep')

    def test_prep_still_keeps_both(self):
        n, e, t = self._run('Pay the $50 zoo trip fee', verdict='prep')
        assert n == 0 and not e.get('_check_hidden')
        assert not t.get('_judged_prep')

    def test_asked_again_todo_keeps_the_event(self):
        e = ev('Zoo field trip', '2026-10-15', '', 'Mia', 'Class trip to zoo.',
               gmail_id='g')
        t = ac('Zoo trip', '2026-10-15', 'Mia', 'Class trip to zoo.',
               gmail_id='g', _asked_again=True)
        sfj.apply(_parsed([e], [t]), KIDS, client=FakeJudge(
            _verdicts(('same', 'Class trip to zoo'))), model='m')
        assert not e.get('_check_hidden')

    def test_a_plain_restatement_still_folds(self):
        e = ev('Dentist: Oliver', '2026-10-16', '9:30 AM', 'Oliver',
               'Dentist visit for Oliver.', gmail_id='g')
        t = ac('Go to the dentist', '2026-10-16', 'Oliver', 'Go to the dentist.',
               gmail_id='g')
        n = sfj.apply(_parsed([e], [t]), [{'name': 'Oliver'}], client=FakeJudge(
            _verdicts(('same', 'Dentist visit for Oliver'))), model='m')
        assert n == 1 and e['_check_hidden'] and not t.get('_check_hidden')


class TestRememberedAnswerFollowsTheEvidence:
    # Longer than the 80 characters the old cache key kept, so only the tail
    # and the subject change: the case the old key could not see.
    PREFIX = ('Science fair judging for the third grade classes takes place '
              'in the school gym with parent volunteers. ')

    def _rows(self, moved):
        if moved:
            da = self.PREFIX + 'Moved from 1:30 PM to 1:00 PM.'
            db = self.PREFIX + 'Now at 1:00 PM instead of 1:30 PM.'
            sa = sb = 'Science fair time change'
        else:
            da = self.PREFIX + 'First session for room 101.'
            db = self.PREFIX + 'Second session for room 102.'
            sa, sb = 'Science fair session 1', 'Science fair session 2'
        a = ev('Science fair', '2026-10-22', '1:00 PM', 'Mia', da,
               gmail_id='g1', source_subject=sa)
        b = ev('Science fair judging', '2026-10-22', '1:30 PM', 'Mia', db,
               gmail_id='g1', source_subject=sb)
        return a, b

    def test_changed_evidence_is_asked_again_and_rechecked(self):
        a, b = self._rows(moved=True)
        warm = FakeJudge(_verdicts(('same', 'Moved from 1:30 PM to 1:00 PM')))
        assert sfj.apply(_parsed([a, b]), KIDS, client=warm, model='m',
                         user_id='fam') == 1
        a, b = self._rows(moved=False)
        again = FakeJudge(_verdicts(('same', 'Science fair judging for the third grade')))
        n = sfj.apply(_parsed([a, b]), KIDS, client=again, model='m',
                      user_id='fam')
        assert len(again.prompts) == 1          # new evidence: asked again
        assert n == 0                           # two clocks, no change wording
        assert not a.get('_check_hidden') and not b.get('_check_hidden')

    def test_warm_cache_matches_a_fresh_cache(self):
        a, b = self._rows(moved=True)
        sfj.apply(_parsed([a, b]), KIDS, model='m', user_id='fam',
                  client=FakeJudge(_verdicts(('same', 'Moved from 1:30 PM to 1:00 PM'))))
        a, b = self._rows(moved=False)
        warm = sfj.apply(_parsed([a, b]), KIDS, model='m', user_id='fam',
                         client=FakeJudge(_verdicts(('same', 'Science fair'))))
        sfj._CACHE.clear()
        a2, b2 = self._rows(moved=False)
        fresh = sfj.apply(_parsed([a2, b2]), KIDS, model='m', user_id='fam',
                          client=FakeJudge(_verdicts(('same', 'Science fair'))))
        assert warm == fresh == 0

    def test_a_cached_answer_is_rechecked_against_todays_evidence(self):
        a, b = self._rows(moved=True)
        sig_rows = (a, b)
        sfj.apply(_parsed([a, b]), KIDS, model='m', user_id='fam',
                  client=FakeJudge(_verdicts(('same', 'Moved from 1:30 PM to 1:00 PM'))))
        assert len(sfj._CACHE) == 1
        # Poison the remembered answer with a quote the evidence lacks: a hit
        # must still fail the quote check.
        key = next(iter(sfj._CACHE))
        sfj._CACHE[key] = ('same', 'words that are nowhere')
        a, b = self._rows(moved=True)
        client = FakeJudge(_verdicts(('different', '')))
        assert sfj.apply(_parsed([a, b]), KIDS, client=client, model='m',
                         user_id='fam') == 0
        assert not client.prompts                # remembered, not asked
        assert not a.get('_check_hidden') and not b.get('_check_hidden')
        del sig_rows

    def test_identical_evidence_is_still_remembered(self):
        client = FakeJudge(_verdicts(('different', '')))
        for _ in range(2):
            a, b = self._rows(moved=False)
            sfj.apply(_parsed([a, b]), KIDS, client=client, model='m',
                      user_id='fam')
        assert len(client.prompts) == 1
