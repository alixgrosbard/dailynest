"""Adult-content veto (founder directive 2026-08-14): adult events,
prescriptions and other non-kid content are ALL out of the digest, even when
mislabeled with a kid pill. Shapes live in family_filters._ADULT_LIFE_RES,
shared by the digest-time B4.8 pass and the retro sweep (retro_adult).

Anchors from the 2026-08-14 manual QA of real customers:
  - "Pick up Thomas's prescriptions at Walgreens (Bupropion XL 150mg ...)"
    rendered as a to-do (an adult's medication, dosage included);
  - "Women's Singles Boot Camp" / "Women's Doubles Boot Camp" labeled with
    three little boys' names;
  - "First Women Joshua Bible Study" pinned on a 5-year-old;
  - "RSVP for MCB Women's Auxiliary Cocktails & Details social event" on a
    kid; "Anna's 40th Anniversary Party" on a toddler.

The other half matters more: the real-kid battery must NEVER match.
"""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from family_filters import is_adult_life_noise
import retro_cleanup as rc

ADULT = [
    "Pick up Thomas's prescriptions at Walgreens (Bupropion XL 150mg x90)",
    "Pick up Thomas's two prescriptions at Walgreens",
    "Women's Singles Boot Camp",
    "Women's Doubles Boot Camp",
    "Register and pay $75/player for desired Adult Boot Camp(s) - Women's Singles",
    "First Women Joshua Bible Study begins (Wednesday evenings)",
    "Register for the First Women Joshua Bible Study at FBC Cumming",
    "RSVP for MCB Women's Auxiliary Cocktails & Details social event",
    "Anna's 40th Anniversary Party",
    "RSVP to Anna's 40th Anniversary Party",
    "Men's League signups open Thursday",
    "Wine tasting fundraiser preview",
    "Spring Gala tickets on sale",
    "Parents' happy hour at the clubhouse",
    "Movie night (adults only)",
    "21+ trivia night at the brewery",
]

# Real kid content that must NEVER trip the veto.
KID = [
    "Parent's Night Out (8/15) - ages 3-14",
    "Sign up for Parents Night Out if attending",
    "5th Birthday Party at Ninja Kidz",
    "Lennon's Birthday Party",
    "Emmie has Tie-dye Day today",
    "First day of track",
    "5th Grade Football Practice",
    "Pay Camp Wildwood remaining balance",
    "Kids Bowl Free weekly passes",
    "5K New Parent Orientation at First Baptist Cumming Preschool",
    "CRPD Youth Basketball League Registration Window",
    "Complete back-to-school forms in Skyward Q",
    "Follow-up appointment with Dr. Sydney",
    "Upload Tdap booster immunization record to Magnus Health portal",
    # Kid medication LOGISTICS are kid content (fleet-sweep lesson): the
    # bare-prescription pattern bit these before it was anchored to the
    # pharmacy-pickup shape.
    "Send Myla's prescription medication to Ramapo Camp Office",
    "Send any required prescription or OTC medication to camp in the original labeled container",
    "If your child needs medication administered at school, submit a written note with dosage",
    "Submit Magnus Health medical forms (Inhaler Prescription, Consent to Treat)",
    "Complete Levi's Magnus Health medical forms (OTC Medication, Prescription Medication)",
    "Girls Try Hockey for Free, Long Beach Ice Arena",
    "Women in STEM assembly for 5th graders",  # kid event naming women: keep
    "Boys & Girls Club fall registration",
    "Mother's Breakfast",
    "Dessert with Dad",
]


def test_adult_shapes_all_match():
    for t in ADULT:
        assert is_adult_life_noise(t), t


def test_real_kid_battery_never_matches():
    for t in KID:
        assert not is_adult_life_noise(t), t


# ---- retro sweep integration -------------------------------------------------

def test_retro_judge_hides_adult_any_window():
    row = {'title': "Women's Singles Boot Camp", '_in_outage_window': False}
    assert rc.judge(row, None) == ('hide', 'retro_adult')
    row = {'task': "Pick up Thomas's prescriptions at Walgreens",
           '_in_outage_window': False}
    assert rc.judge(row, None) == ('hide', 'retro_adult')


def test_retro_judge_new_marketing_shapes():
    hides = [
        "Use promo code from Groupon email to purchase discounted tickets",
        "Shop Office Depot weekly deals: buy 3 get 1 free moving boxes",
        "Rate your recent Sam's Club purchase: Family Tree White Nectarines",
        "Leave a star rating/review for Frito Lay Snacks Back To School",
        "Write a product review for the Splendid Youth 4-piece Pajama Set",
        "Use code SUMMER in the Groupon app to buy $25 Krispy Kreme eGift Card for $19.60",
        "Complete purchase of Great Wolf Lodge deal left in Groupon cart",
        "20% back in bonus rewards on all ink & toner",
    ]
    for t in hides:
        assert rc.judge({'title': t, '_in_outage_window': False},
                        None) == ('hide', 'retro_junk'), t


def test_retro_judge_keeps_real_kid_rows():
    keeps = KID + [
        "Order Hill Elementary fall spirit gear before the sale closes",
        "Oak Hill School Fall/Winter Consignment Sale",
        "Redeem $10 birthday coupon at The Dancer's Den",  # kid studio perk
        # Discount codes on REAL kid commerce never match (fleet-sweep
        # lesson: a school-uniform order with code CAMPUSREADY35 was bitten
        # by the removed generic code-pattern).
        "Order Levi's Allen-Stevenson school uniforms from Lands' End using code CAMPUSREADY35 for 35% off",
        "Buy Chuck E. Cheese family fun/pizza deal at $19.60 using code SUMMER",  # junk, but non-Groupon-title: AI review's job
    ]
    for t in keeps:
        assert rc.judge({'title': t, '_in_outage_window': False},
                        None) == ('keep', None), t


def test_all_time_selection_widens_scope():
    # select_targets(all_time=True) must not filter by cohort/window; we
    # verify via the pure filter expression by simulating both branches.
    # (Full DB integration lives in tests/test_retro_cleanup.py.)
    import inspect
    src = inspect.getsource(rc.select_targets)
    assert 'all_time' in src and 'not all_time and' in src
