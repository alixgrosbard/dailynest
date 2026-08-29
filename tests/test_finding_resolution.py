"""A finding someone has ANSWERED stops leading the morning email.

`record_finding_repaired` has existed since 2026-07-29 and the morning report
never read it, so the only way a repeat offender could retire was a positive
fix signal somewhere on that CUSTOMER's account. That made "is this in the
alarm section" a question about whether anyone happened to touch that
customer, and eight activity-coverage alerts ran 9-15 consecutive days.
"""

from morning_report import (repaired_lookup, split_repeat_offenders,
                            _annotate_findings)


def _finding(user, msg):
    return {'user_email': user, 'message': msg, 'bucket': 'known',
            'severity': 'high', 'check_id': 'camp_coverage_missing',
            'digest_date': 'Aug 25'}


class TestRepairedLookup:
    def test_a_repair_after_the_first_sighting_counts(self):
        out = repaired_lookup({'fp1': '2026-08-20 03:00:00'},
                              history={'fp1': {'first_seen':
                                               '2026-08-11 03:00:00'}})
        assert out == {'fp1'}

    def test_a_repair_before_the_finding_proves_nothing(self):
        out = repaired_lookup({'fp1': '2026-07-01 03:00:00'},
                              history={'fp1': {'first_seen':
                                               '2026-08-11 03:00:00'}})
        assert out == set()

    def test_an_unreadable_timestamp_is_ignored(self):
        assert repaired_lookup({'fp1': 'sometime'}) == set()

    def test_no_history_still_counts_the_repair(self):
        assert repaired_lookup({'fp1': '2026-08-20 03:00:00'}) == {'fp1'}


class TestRepeatOffenderRetirement:
    ANNOTATED = [({'message': 'old thing'}, 'fp-old', 15, False),
                 ({'message': 'new thing'}, 'fp-new', 1, False)]

    def test_without_a_repair_mark_it_keeps_nagging(self):
        repeats, fresh = split_repeat_offenders(self.ANNOTATED)
        assert [i[1] for i in repeats] == ['fp-old']
        assert [i[1] for i in fresh] == ['fp-new']

    def test_a_repair_mark_retires_it(self):
        repeats, fresh = split_repeat_offenders(self.ANNOTATED,
                                                repaired={'fp-old'})
        assert repeats == []
        assert [i[1] for i in fresh] == ['fp-old', 'fp-new']

    def test_a_retired_finding_reads_as_fixed(self):
        _, fresh = split_repeat_offenders(self.ANNOTATED,
                                          repaired={'fp-old'})
        assert fresh[0][3] is True

    def test_it_only_retires_what_was_marked(self):
        repeats, _ = split_repeat_offenders(
            [({'message': 'a'}, 'fp-a', 9, False),
             ({'message': 'b'}, 'fp-b', 9, False)], repaired={'fp-a'})
        assert [i[1] for i in repeats] == ['fp-b']

    def test_off_is_byte_identical(self):
        # No repair set is the shipped behaviour, unchanged.
        assert (split_repeat_offenders(self.ANNOTATED)
                == split_repeat_offenders(self.ANNOTATED, repaired=set()))


class TestEndToEnd:
    def test_a_fortnight_old_coverage_alert_can_finally_retire(self):
        findings = [_finding('linz@example.com',
                             'Kingsley is signed up for "Kappa Delta", but no '
                             'emails about it have come through.')]
        history_days = 12
        annotated = _annotate_findings(findings)
        fp = annotated[0][1]
        annotated = [(annotated[0][0], fp, history_days, False)]

        repeats, _ = split_repeat_offenders(annotated)
        assert len(repeats) == 1

        repaired = repaired_lookup({fp: '2026-08-26 03:00:00'},
                                   history={fp: {'first_seen':
                                                 '2026-08-14 03:00:00'}})
        repeats, fresh = split_repeat_offenders(annotated, repaired=repaired)
        assert repeats == []
        assert len(fresh) == 1
