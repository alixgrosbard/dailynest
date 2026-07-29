"""The digest's own rotating closing lines must not claim completeness.

Founder-directed audit, 2026-07-29. Three lines in DAILY_DIGEST_CLOSERS --
"We've got you covered.", "Nothing falling through.", "All accounted for."
-- ship in REAL customer digests today, not marketing copy. Measured recall
on real customers ranges from 56% to 80% (median of 3 runs each, per
HANDOFF_2026-07-28_EVENING.md's own baselines). A parent told "all accounted
for" on a day the digest missed something is the exact trust break the
product depends on avoiding.

This is the highest-stakes completeness-claim fix in this pass: everywhere
else on this list is marketing copy a skeptical visitor reads before
signing up; this is copy a PAYING customer reads every single day.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import digest_sender as ds  # noqa: E402


_RETIRED_PHRASES = (
    "We've got you covered.",
    "Nothing falling through.",
    "All accounted for.",
)


class TestRetiredPhrasesAreGone:
    def test_none_of_the_three_completeness_claims_remain(self):
        for phrase in _RETIRED_PHRASES:
            assert phrase not in ds.DAILY_DIGEST_CLOSERS

    def test_the_non_completeness_lines_were_left_alone(self):
        # Only the three flagged lines should have been removed -- the rest
        # of the library (9 of the original 12) is unaffected copy.
        survivors = (
            "Nothing urgent.", "One quick task today.", "All easy.",
            "Already handled.", "Just a heads-up.", "Light on the calendar.",
            "We'll keep watching.", "Sorted before coffee.",
            "Quick scan, nothing more.",
        )
        for phrase in survivors:
            assert phrase in ds.DAILY_DIGEST_CLOSERS
        assert len(ds.DAILY_DIGEST_CLOSERS) == len(survivors)


class TestPickerCanNeverSurfaceARetiredPhrase:
    """The picker selects by index modulo the CURRENT tuple length, computed
    at call time -- confirm shrinking the tuple didn't leave any stale
    index-based assumption that could still surface a retired phrase."""

    def test_sampled_across_many_users_and_dates_never_returns_a_retired_phrase(self):
        class _Stub(ds.DigestSender):
            def __init__(self, uid):
                self.user_id = uid

            def _v2_now_local(self):
                import datetime
                return datetime.datetime(2026, 7, 29)

        seen = set()
        for i in range(500):
            s = _Stub(f'user-{i}')
            picked = s._v2_pick_closer(ds.DAILY_DIGEST_CLOSERS)
            seen.add(picked)
            assert picked not in _RETIRED_PHRASES

        # Sanity: the picker is actually exercising the library, not
        # returning '' or a constant for every input.
        assert len(seen) > 1
        assert seen <= set(ds.DAILY_DIGEST_CLOSERS)


class TestNoCompletenessLanguageAnywhereInTheClosers:
    """A blunter, forward-looking guard: scan every closer library (not just
    the one with today's known offenders) for the vocabulary this class of
    bug uses, so a future addition can't reintroduce it silently."""

    _BANNED_SUBSTRINGS = (
        'covered', 'accounted for', 'falling through', 'nothing missed',
        'nothing slips', 'everything', 'all set',
    )

    def test_no_library_contains_completeness_vocabulary(self):
        libraries = {
            'SATURDAY_RECAP_CLOSERS': ds.SATURDAY_RECAP_CLOSERS,
            'DAILY_DIGEST_CLOSERS': ds.DAILY_DIGEST_CLOSERS,
            'DAILY_QUIET_CLOSERS': ds.DAILY_QUIET_CLOSERS,
        }
        offenders = []
        for name, lib in libraries.items():
            for phrase in lib:
                low = phrase.lower()
                for bad in self._BANNED_SUBSTRINGS:
                    if bad in low:
                        offenders.append(f'{name}: {phrase!r} contains {bad!r}')
        assert not offenders, '\n'.join(offenders)
