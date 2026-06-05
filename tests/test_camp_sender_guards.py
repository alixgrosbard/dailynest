"""Fix #2 (2026-06-04): camp-keyed render guards honor the trustworthy camp-SENDER
signal, not the bidirectionally-corrupted activity_type column, and obvious
over-tags ('camp' on a school/temple event) are demoted at store time.

Live data showed the column is corrupt in BOTH directions:
 - UNDER-tag: real camp rows stored activity_type=NULL (Meg's Camp Takajo Family
   rows) -> miss the family-noise HARD-KEEP fence + the promote _is_camp guard ->
   dropped / de-prioritized.
 - OVER-tag: non-camp rows stored 'camp' ('Community Conversation about AI', 'All
   School Shabbat Dinner') -> wrongly fence-kept as camp.
"""
from digest_sender import DigestSender


def _ds():
    ds = DigestSender.__new__(DigestSender)  # bypass __init__ — pure-logic test
    return ds


# ---- promote guard: a NULL-tagged camp-SENDER row is protected from the cap ----
def test_promote_protects_null_tagged_camp_sender_row():
    ds = _ds()
    cu = [
        {'date': '2026-07-10', 'title': 'School far 1', 'source_sender': 'PS 9 <a@ps9school.org>'},
        {'date': '2026-07-11', 'title': 'School far 2', 'source_sender': 'PS 9 <a@ps9school.org>'},
        # real camp row, but stored activity_type=None (the under-tag defect)
        {'date': '2026-07-29', 'title': 'Ramapo Country Day Camp', 'activity_type': None,
         'source_sender': 'Ramapo Country Day Camp <office@ramapocamp.com>'},
    ]
    kept = ds._v2_promote_near_term_kids(cu, cap=2, kid_names=set(), today_str='2026-06-04')
    assert 'Ramapo Country Day Camp' in [e['title'] for e in kept]


# ---- family-noise: a NULL-tagged camp-SENDER row is hard-kept, not sent to LLM ----
def test_family_noise_hard_keeps_null_tagged_camp_sender():
    from family_filters import deterministic_verdict
    item = {'title': 'Camp Opens', 'activity_type': None,
            'source_sender': 'Camp Takajo <info@camptakajo.com>'}
    assert deterministic_verdict(item, 'event') == 'keep'


def test_family_noise_camp_promo_blast_still_drops():
    # The camp-sender keep runs AFTER the promo drop, so a camp PROMO still drops.
    from family_filters import deterministic_verdict
    item = {'title': 'Sitewide 20% off camp gear', 'activity_type': None,
            'source_sender': 'Camp Takajo Store <shop@camptakajo.com>'}
    assert deterministic_verdict(item, 'event') == 'drop'


# ---- store-time demotion of obvious over-tags (founder's choice) ----
def test_demote_overtagged_camp():
    from activity_normalize import demote_overtagged_camp as d
    # obvious non-camp titles tagged 'camp', from NON-camp senders -> demote to None
    assert d('Community Conversation about AI', 'camp', 'PS 9 <news@ps9school.org>') is None
    assert d('All School Shabbat Dinner', 'camp', 'Temple Beth <office@templebeth.org>') is None
    # a real camp sender is NEVER demoted, whatever the title
    assert d('All School Shabbat Dinner', 'camp', 'Ramapo <office@ramapocamp.com>') == 'camp'
    assert d('Camp Opens', 'camp', 'Camp Takajo <info@camptakajo.com>') == 'camp'
    # not 'camp'-tagged -> untouched
    assert d('Soccer Practice', 'sports', 'PS 9 <news@ps9school.org>') == 'sports'
    # 'camp'-tagged, non-camp sender, but NO high-precision non-camp marker ->
    # leave alone (high precision: never demote a possibly-real camp row)
    assert d('Week 3 Theme Day', 'camp', 'PS 9 <news@ps9school.org>') == 'camp'


# ---- high-precision camp TITLE signal (catches platform-relayed camps) ----
def test_is_camp_title_positive_and_negative():
    from activity_normalize import is_camp_title as c
    # real camps relayed via non-camp platforms (live: Fastbreak/dashplatform,
    # NORY, Asphalt Green, Veracross school camps) -> caught by TITLE
    assert c('All-Sports Summer Camp (Ages 6-13)')
    assert c('Flag Football Summer Camp')
    assert c('SUMMER DAY CAMP')
    assert c('LHOC Chess Camp at CGPS')
    assert c('Nory Summer Camp - Water Park Carnival')
    assert c('Camp Week 1 Ends')
    assert c('Week 2 Camp Begins')
    assert c('Westhampton Camps Start')
    # NON-camp -> never caught (no false-keep)
    assert not c('Community Conversation about AI')
    assert not c('All School Shabbat Dinner')
    assert not c('Public Registration Opens')
    assert not c('Kindergarten pick-up change')
    assert not c('Boot camp fitness class')        # promo/fitness negative guard
    assert not c('Camp store sale - 20% off gear')  # commerce negative guard
    assert not c('')


def test_promote_protects_title_matched_camp_from_noncamp_sender():
    ds = _ds()
    cu = [
        {'date': '2026-07-10', 'title': 'School far 1', 'source_sender': 'PS 9 <a@ps9school.org>'},
        {'date': '2026-07-11', 'title': 'School far 2', 'source_sender': 'PS 9 <a@ps9school.org>'},
        # real sports camp relayed via a NON-camp platform sender, stored act=None
        {'date': '2026-07-29', 'title': 'Flag Football Summer Camp', 'activity_type': None,
         'source_sender': 'Ayah Harfouch <dash@dashplatform.com>'},
    ]
    kept = ds._v2_promote_near_term_kids(cu, cap=2, kid_names=set(), today_str='2026-06-04')
    assert 'Flag Football Summer Camp' in [e['title'] for e in kept]


def test_family_noise_keeps_title_matched_camp_from_noncamp_sender():
    from family_filters import deterministic_verdict
    item = {'title': 'Flag Football Summer Camp', 'activity_type': None,
            'source_sender': 'Ayah Harfouch <dash@dashplatform.com>'}
    assert deterministic_verdict(item, 'event') == 'keep'
