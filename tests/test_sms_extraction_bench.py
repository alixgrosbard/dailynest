"""
Offline coverage for sms_extraction_bench.py's own logic (the date-check
and the newer bucket-check), using the injectable parser_factory seam so
these run without ANTHROPIC_API_KEY. The bench itself is proven against
the real model server-side via /admin/sms/extraction-bench -- this file
only guards the bench's comparison logic from silently breaking.
"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), '..'))

import sms_extraction_bench


class _FakeUser(dict):
    def get(self, k, default=None):
        return dict.get(self, k, default)


class _FakeParser:
    """Returns the same fixed dict for both parse_emails and _parse_batch
    (the bench's raw-capture step) -- fine for testing comparison logic,
    since the bench doesn't care that they'd differ for a real model."""
    def __init__(self, result):
        self._result = result

    def parse_emails(self, emails):
        return self._result

    def _parse_batch(self, emails):
        return self._result


def test_save_the_date_case_is_registered():
    names = [c['name'] for c in sms_extraction_bench.CASES]
    assert 'save_the_date_camp_flyer' in names


def test_bucket_check_passes_when_classified_as_event():
    parsed = {'events': [{'title': 'One More Day of Camp',
                          'date': '2026-10-04'}],
             'action_items': []}
    result = sms_extraction_bench.run_bench(
        None, _FakeUser(timezone='America/New_York'),
        only='save_the_date_camp_flyer',
        parser_factory=lambda u, d: _FakeParser(parsed))
    r = result['results'][0]
    assert r['passed'] is True
    assert r['wrong_bucket'] == []


def test_bucket_check_fails_when_classified_as_action_item():
    """The exact founder defect: dated correctly, wrong bucket."""
    parsed = {'events': [],
             'action_items': [{'task': 'Save the date for One More Day '
                               'of Camp at Ramapo', 'deadline': '2026-10-04'}]}
    result = sms_extraction_bench.run_bench(
        None, _FakeUser(timezone='America/New_York'),
        only='save_the_date_camp_flyer',
        parser_factory=lambda u, d: _FakeParser(parsed))
    r = result['results'][0]
    assert r['passed'] is False
    assert 'camp' in r['wrong_bucket']


def test_bucket_check_ignored_for_cases_without_the_field():
    """expect_events_not_actions is optional; a case without it must not
    be penalized by the new check."""
    parsed = {'events': [], 'action_items': [
        {'task': 'Return library books', 'deadline': '2026-09-15'}]}
    result = sms_extraction_bench.run_bench(
        None, _FakeUser(timezone='America/New_York'),
        only='typed_kid_reminder',
        parser_factory=lambda u, d: _FakeParser(parsed))
    r = result['results'][0]
    assert r['wrong_bucket'] == []
