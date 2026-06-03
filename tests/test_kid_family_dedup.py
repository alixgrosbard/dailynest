"""_v2_drop_dup_family: drop the FAMILY copy when a named-kid copy of the same
event exists (same date). Fuzzy match (identical word-set OR >=75% overlap with
a >=3 shared-word floor) so slight title variations collapse, while two
genuinely different same-day items never do, and only the Family copy is ever
removed."""
from digest_sender import DigestSender

def _ds(): return DigestSender.__new__(DigestSender)
def _ev(t, k, d): return {'title': t, 'child': k, 'date': d}

def test_title_variation_drops_family():
    r = _ds()._v2_drop_dup_family([
        _ev("End of Year Class Picnic - Class (2B)", 'Addie', '2026-06-02'),
        _ev("End of Year Class Picnic - Addie's Class (2B)", 'Family', '2026-06-02')])
    assert len(r) == 1 and r[0]['child'] == 'Addie'

def test_identical_title_drops_family():
    r = _ds()._v2_drop_dup_family([
        _ev("Tech Working Group conversation on AI", 'Addie', '2026-06-05'),
        _ev("Tech Working Group conversation on AI", 'Family', '2026-06-05')])
    assert len(r) == 1 and r[0]['child'] == 'Addie'

def test_identical_two_word_drops_family():
    r = _ds()._v2_drop_dup_family([
        _ev("Field Day", 'Addie', '2026-06-09'),
        _ev("Field Day", 'Family', '2026-06-09')])
    assert len(r) == 1 and r[0]['child'] == 'Addie'

def test_different_events_same_date_kept():
    r = _ds()._v2_drop_dup_family([
        _ev("Class 2B Pizza Party", 'Addie', '2026-06-02'),
        _ev("Class 2B Science Fair Setup", 'Family', '2026-06-02')])
    assert len(r) == 2

def test_two_named_kids_never_merged():
    r = _ds()._v2_drop_dup_family([
        _ev("Birthday Party", 'Charlie', '2026-06-06'),
        _ev("Birthday Party", 'Celina', '2026-06-06')])
    assert len(r) == 2

def test_different_date_kept():
    r = _ds()._v2_drop_dup_family([
        _ev("Shabbat Dinner", 'Addie', '2026-06-05'),
        _ev("Shabbat Dinner", 'Family', '2026-06-12')])
    assert len(r) == 2


def test_multi_kid_comma_drops_family():
    # Meg Vlasto: an all-school event over-attributed to BOTH ECFS kids
    # (child='Charlie, Louie') plus a Family copy. The Family copy must drop.
    r = _ds()._v2_drop_dup_family([
        _ev("Coffee with the Principals", 'Charlie, Louie', '2026-06-04'),
        _ev("Coffee with the Principals", 'Family', '2026-06-04')])
    assert len(r) == 1 and r[0]['child'] == 'Charlie, Louie'


def test_multi_kid_shabbat_drops_family():
    r = _ds()._v2_drop_dup_family([
        _ev("All School Shabbat Dinner", 'Charlie, Louie', '2026-06-05'),
        _ev("All School Shabbat Dinner", 'Family', '2026-06-05')])
    assert len(r) == 1 and r[0]['child'] != 'Family'
