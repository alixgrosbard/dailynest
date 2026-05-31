"""Tests for render-time title sanitization + the Memory-kept kid-label fix
(2026-05-30 vagueness pass).

The sanitizer is deterministic and conservative: it fixes mechanical garbage
from verbatim parser output (SHOUTING, raw addresses, marketing suffixes)
while leaving well-formed titles — and short acronyms — untouched.
"""
from digest_sender import DigestSender

S = DigestSender._v2_sanitize_title


# --- reschedule / meta-date suffix (the "(1J) - alternate date" noise) ---

def test_strips_alternate_date_suffix():
    assert S("Give cards to teachers (1J) - alternate date") \
        == "Give cards to teachers (1J)"


def test_strips_various_reschedule_suffixes():
    assert S("Spring Concert - new date") == "Spring Concert"
    assert S("Bake Sale (rescheduled)") == "Bake Sale"
    assert S("Field Day - date change") == "Field Day"
    assert S("Picnic – updated date") == "Picnic"


def test_reschedule_strip_never_empties():
    # a title that is ONLY the meta-phrase falls back to the original
    assert S("alternate date") == "alternate date"


def test_reschedule_strip_leaves_midtitle_date_words_alone():
    # 'date' mid-title is content (e.g. a real date-night event), not a suffix
    assert S("Parent Date Night") == "Parent Date Night"
    assert S("Update your contact info") == "Update your contact info"


# --- de-shouting --------------------------------------------------------

def test_deshouts_caps_runs():
    assert S("LITTLE CHAMPS") == "Little Champs"
    assert S("OUTDOOR HIIT CAMP") == "Outdoor Hiit Camp"
    assert S("KIDS BBT INTERMEDIATE/ADVANCED") == "Kids Bbt Intermediate/Advanced"
    assert S("END OF SEASON PARTY/HANG") == "End Of Season Party/Hang"


def test_deshouts_long_single_word():
    assert S("MATILDA") == "Matilda"
    assert S("HAMILTON") == "Hamilton"


def test_preserves_short_acronyms():
    # Lone acronyms (<=5 chars) must survive — they are not shouting.
    assert S("RSVP for Charlie's party") == "RSVP for Charlie's party"
    assert S("ECFS Chess Tournament") == "ECFS Chess Tournament"
    assert S("PTA Meeting") == "PTA Meeting"
    assert S("STEM Fair") == "STEM Fair"


# --- raw data / marketing ----------------------------------------------

def test_strips_mailing_address():
    assert S("send checks to Camp Cedar, 1758 Beacon Street, Brookline, MA 02445 (before this date)") \
        == "send checks to Camp Cedar (before this date)"
    assert S("send check to Camp Cedar, 112 Camp Cedar Road, Casco, Maine 04015 (after this date)") \
        == "send check to Camp Cedar (after this date)"


def test_strips_marketing_suffix():
    assert S("Free Adventure Zone Admission for International Day Of Play PERK") \
        == "Free Adventure Zone Admission for International Day Of Play"
    assert S("VIP Bring a Friend Day EVENT") == "VIP Bring a Friend Day"


# --- safety: good titles untouched -------------------------------------

def test_good_titles_pass_through_unchanged():
    for good in [
        "Field Day and Central Park Picnic",
        "Brownstone School Art Show",
        "Sign Jack's field trip permission slip",
        "Closing Assembly",
        "Charlie's 4th Birthday",
        "Pre-K Rooftop Welcome",
        "RSVP for Areef's birthday party",
    ]:
        assert S(good) == good, f"changed a good title: {good!r} -> {S(good)!r}"


def test_never_returns_empty():
    assert S("LITTLE CHAMPS")        # non-empty
    assert S("") == ""
    assert S(None) is None


# --- Memory-kept kid label (the "Charlie,louie's timeline" garble) ------

def test_memory_footer_splits_comma_kids_and_titlecases():
    sender = DigestSender(None, "https://dailynest.io", None, user_id=None)
    events = [
        {"child": "charlie,louie", "title": "School-wide notice"},
        {"child": "Jack", "title": "Field Day"},
        {"child": "mary jane", "title": "Recital"},
    ]
    html = sender._v2_render_memory_hook_footer(events, [])
    # garbled comma label never reaches the rendered line
    assert "Charlie,louie" not in html
    assert "louie's" not in html
    # each kid rendered, properly title-cased
    assert "Charlie" in html
    assert "Louie" in html
    assert "Jack" in html
    assert "Mary Jane" in html
