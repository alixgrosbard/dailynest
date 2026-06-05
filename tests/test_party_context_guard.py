"""Render-time guard: a party row's subtitle must describe THAT party, not a
different kid's party. Reproduces the rachel.senio spot-check defect where
"Birthday party for Maude" rendered Myla's party description (cross-wired by the
AI batch parser). Standing bar: no-context beats wrong-context."""
from digest_sender import DigestSender


def test_party_subtitle_dropped_when_honoree_not_in_title():
    # The live defect: title is Maude's party, description is Myla's party.
    item = {
        'title': 'Birthday party for Maude',
        'description': (
            "Myla's 7th birthday party with beach theme, magician performance, "
            "seashell decorating station, and bubble dance party."
        ),
    }
    out = DigestSender._v2_why_subtitle(item)
    assert 'Myla' not in out, "foreign-party description must be suppressed"


def test_party_subtitle_kept_when_honoree_matches_title():
    # Correct row: description honoree (Maude) appears in the title -> keep it.
    item = {
        'title': 'Birthday party for Maude',
        'description': "Maude's 5th birthday party at the park near the carousel.",
    }
    out = DigestSender._v2_why_subtitle(item)
    assert 'Maude' in out, "correct party context must be retained"


def test_party_subtitle_kept_when_title_names_honoree_with_extra_kids():
    # Real rachel row: "Myla & Emmie -- Maxc's 5th Birthday Party at Cocoon"
    item = {
        'title': "Maxc's 5th Birthday Party at Cocoon",
        'description': "Maxc's 5th birthday party at Cocoon for 30 children.",
    }
    out = DigestSender._v2_why_subtitle(item)
    assert 'Maxc' in out


def test_nonparty_description_unaffected():
    # A normal informational row must still render its actionable description.
    item = {
        'title': 'Summer Library Loan Program',
        'description': 'Return all borrowed books by June 12. The deadline is firm.',
    }
    out = DigestSender._v2_why_subtitle(item)
    assert 'June 12' in out, "non-party descriptions must be unaffected"
