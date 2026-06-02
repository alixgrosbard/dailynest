"""Rising/incoming next-grade relevance (end-of-year). A child rising into the
next grade should KEEP an event for that grade when the text says so — only the
IMMEDIATE next grade, only with explicit rising/incoming language, only in the
May-Aug window. Additive: it can only turn a grade-mismatch DROP into a keep.
"""
import grade_utils as gu

def _ex(title, eff, named, month=6, desc=''):
    return gu._rising_grade_exception(title, desc, eff, named, now_month=month)

def test_rank_map():
    assert gu._grade_token_rank('nursery') == -2
    assert gu._grade_token_rank('pre-k') == -1
    assert gu._grade_token_rank('kindergarten') == 0
    assert gu._grade_token_rank('5th grade') == 5

def test_lucie_preschool_into_prek_keeps():
    # nursery (-2) + 'pre-k' (-1) named + rising language + June
    assert _ex('Pre-K Welcome for families entering pre-k next year', {'nursery'}, {'pre-k'}) is True

def test_rising_5th_for_4th_grader_keeps():
    assert _ex('Rising 5th Grade Orientation', {'4th grade'}, {'5th grade'}) is True

def test_held_back_does_not_pull_next_grade():
    # current 5th, event '5th' -> same grade, not next -> no exception
    assert _ex('Rising 5th Grade Picnic', {'5th grade'}, {'5th grade'}) is False

def test_requires_rising_language():
    # next grade but NO rising/incoming language -> no exception
    assert _ex('Pre-K Curriculum Night', {'nursery'}, {'pre-k'}) is False

def test_only_immediate_next_grade():
    # nursery (-2) + 'kindergarten' (0) is TWO steps -> no exception
    assert _ex('Welcome incoming Kindergarten families', {'nursery'}, {'kindergarten'}) is False

def test_window_gate_excludes_offseason():
    # same as Lucie case but February -> outside May-Aug -> no exception
    assert _ex('Pre-K Welcome for families entering pre-k next year', {'nursery'}, {'pre-k'}, month=2) is False

def test_full_guard_keeps_lucie_event_in_window():
    import datetime
    if datetime.datetime.now().month not in (5,6,7,8):
        return  # window-dependent; deterministic logic covered above
    items = [{'title': 'Pre-K Welcome — for families entering pre-k next year',
              'child': 'Lucie', 'description': 'For incoming pre-k families.'}]
    kept, filtered = gu.apply_grade_mismatch_guard(
        items, registered_grades=['nursery'], item_kind='event',
        kid_grades={'lucie': 'nursery'})
    assert len(kept) == 1 and len(filtered) == 0
