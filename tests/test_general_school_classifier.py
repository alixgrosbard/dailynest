"""General School section (2026-06-05): school-WIDE items (not tied to a kid's own
schedule) collapse into a compact, small-font section at the bottom — for ALL users
— to declutter and shrink the digest under Gmail's clip.

The classifier must be ROBUST TO THE CORRUPT activity_type tag: live data (Rachel)
showed 'Community Conversation about AI' and 'All School Shabbat Dinner' stored as
'camp'/'religious', yet they're plainly school-wide. And a real kid activity that
resolves to a specific kid ('Friday Play Club' -> Emmie/Myla pills) must STAY a
normal row. Compact != hidden: nothing is dropped, just rendered small.
"""
from digest_sender import DigestSender


def _gs(kid_for=None):
    ds = DigestSender.__new__(DigestSender)
    # effective_kid resolves to the item's 'child' (Family items -> Family; a kid
    # activity like Friday Play Club -> the resolved kid)
    ds._v2_effective_kid = lambda it: (it.get('child') or 'Family')
    ds._general_school_kid_names = lambda: ['emmie', 'myla']
    ds._general_school_children = lambda: [{'name': 'Emmie'}, {'name': 'Myla'}]
    return ds


def _item(title, child='Family', act='school'):
    return {'title': title, 'child': child, 'child_name': child, 'activity_type': act}


def test_collapses_schoolwide_family_items_even_when_mis_tagged():
    g = _gs()
    assert g._v2_is_general_school(_item('RSVP to school for ECFS Tech Working Group meeting'))
    assert g._v2_is_general_school(_item('Community Conversation about AI - Zoom event', act='camp'))
    assert g._v2_is_general_school(_item('All School Shabbat Dinner (6:00pm-8:00pm)', act='religious'))
    assert g._v2_is_general_school(_item('After School Enrichment Fair in Social Hall', act=None))
    assert g._v2_is_general_school(_item('NYC Pride March - ECFS Community Group'))
    assert g._v2_is_general_school(_item('Closing of School Assembly', act='camp'))
    assert g._v2_is_general_school(_item('Summer Library Book Loans End', act='camp'))
    assert g._v2_is_general_school(_item('Current semester wraps up', act='other'))


def test_collapses_samantha_ecfs_dalton_schoolwide_items():
    # The fuller list from Samantha's review (2026-06-05): ECFS + Dalton schoolwide
    # info/program items should collapse into General School.
    g = _gs()
    for title in [
        'Greek Festival Performance Recording Available',
        'BennyK-5 Girls Chess Friendly',
        '2026-27 Peer Tutoring and Peer Leadership Applications Due',
        'Clean Out Gym Lockers Deadline',
        'End-of-Year Breakout Space and Extended Afternoon (June 8)',
        'Annual Fund Gift Deadline (Arch Day)',
        'First Program Human Rights Club Begins',
        'Last Week to Visit the Little Dalton Post Office! ends',
        'Sign-up deadline for Fun House/Kids Club drop-in service on June 8 and/or 9',
    ]:
        assert g._v2_is_general_school(_item(title, child='Benny', act='other')), title


def test_collapses_teacher_appreciation_but_keeps_named_kid_program():
    # From Samantha's ECFS digest (2026-06-05): the whole-school Teacher
    # Appreciation Gift Drive collapses, but "EC Link Family Program" names Addie
    # in the body (tagged to her) and must STAY a normal kid row -- it's not a
    # general schoolwide notice.
    g = _gs()
    assert g._v2_is_general_school(
        _item('FL End of Year Teacher Appreciation Gift Drive - Last Day to Donate', child='Addie'))
    assert not g._v2_is_general_school(
        _item('Welcome to EC Link Family Program (ECFS)', child='Addie'))


def test_collapses_pt_survey_and_lost_and_found():
    # Two more from Rachel's live digest that were rendering as full cards and
    # bloating the clip: the P+T (parent-teacher org) survey, and a lost & found
    # donation deadline. 'FamilyP+T' is a real glued render artifact.
    g = _gs()
    assert g._v2_is_general_school(
        _item('FamilyP+T Social Venues and Recommendations Survey deadline (extended)'))
    assert g._v2_is_general_school(_item('P+T Social Venues Survey', act='camp'))
    assert g._v2_is_general_school(_item('Lost & Found donation deadline', act=None))
    assert g._v2_is_general_school(_item('Lost and Found items donated Friday'))


def test_explicit_schoolwide_collapses_even_when_tagged_to_kids():
    # 'All School Shabbat Dinner' / 'Community Conversation' are school-wide no
    # matter which kids they resolve to (live: both stored Family but resolved to
    # Emmie+Myla, so they were rendering as full cards). Explicit markers collapse.
    g = _gs()
    assert g._v2_is_general_school(_item('All School Shabbat Dinner', child='Emmie'))
    assert g._v2_is_general_school(_item('Community Conversation about AI', child='Myla', act='camp'))


def test_keeps_kid_items_alerts_and_non_school():
    g = _gs()
    # resolves to a specific kid -> KEEP (Friday Play Club rendered with kid pills)
    assert not g._v2_is_general_school(_item('Friday Play Club (3:30pm-5:00pm)', child='Emmie'))
    # 'Family Friday' = kid-participation class event -> KEEP
    assert not g._v2_is_general_school(_item('1C Family Friday: Inclusive Playground'))
    # grade-specific -> KEEP (full row)
    assert not g._v2_is_general_school(_item('5th Grade Graduation'))
    # safety / early-dismissal alert -> KEEP prominent
    assert not g._v2_is_general_school(_item('Early Dismissal at noon'))
    # non-school Family items -> KEEP (no school signal)
    assert not g._v2_is_general_school(_item("Russell's birthday party", act='kid_party'))
    assert not g._v2_is_general_school(_item('Prescription Medication Due to Camp Office', act='camp'))
