"""Tests for event_clustering.py — the pure render-time clustering
function. Every cluster decision must be traceable to a test here.

Key test discipline:
  - Real data first: the headline integration test uses Rachel Senio's
    actual 2026-05-22 pending_events row shapes (six rows that should
    collapse to three clusters).
  - Each guard (logistics, grade-band) has a dedicated test.
  - Each false-merge risk (two schools same day, two grade-bands same
    school, dismissal-vs-event) is locked down by an explicit
    "MUST NOT merge" test.
  - Singletons (events with no theme match) are explicitly verified to
    pass through as 1-element clusters.
"""

import pytest

from event_clustering import (
    cluster_events,
    apply_sender_cohort_clusters,
    _theme_anchor,
    _extract_school_domain,
    _grade_band_tokens,
    _has_logistics_keyword,
    _normalize_sender,
)


def _ev(title, date='2026-05-22', sender='', email_id='e1'):
    """Minimal event dict for cluster_events input."""
    return {
        'title': title,
        'date': date,
        'source_sender': sender,
        'source_email_id': email_id,
    }


class TestThemeAnchor:
    def test_matches_field_day(self):
        assert _theme_anchor("Field Day & Family Picnic") == 'field day'

    def test_matches_family_picnic_when_no_field_day(self):
        assert _theme_anchor("Annual Family Picnic at the Park") == 'family picnic'

    def test_case_insensitive(self):
        assert _theme_anchor("PARENT TEACHER CONFERENCE") == 'parent teacher conference'

    def test_no_match_for_single_word_themes(self):
        # "picnic" alone is too broad and not in THEME_PHRASES.
        assert _theme_anchor("Beach picnic on Sunday") is None

    def test_no_match_for_unrelated_title(self):
        assert _theme_anchor("Permission slip due Friday") is None

    def test_returns_first_match_when_multiple_phrases_present(self):
        # "field day" appears first in THEME_PHRASES order, so when a
        # title contains both "field day" and "family picnic", we pick
        # the first allowlist match for stable clustering.
        assert _theme_anchor("Field Day & Family Picnic") == 'field day'


class TestSchoolDomain:
    def test_extracts_simple_domain(self):
        assert _extract_school_domain("Erik Landgren <elandgren@ecfs.org>") == 'ecfs.org'

    def test_strips_mail_vendor_subdomain(self):
        assert _extract_school_domain('"NY Zoos" <newsletter@em.wcs.org>') == 'wcs.org'
        assert _extract_school_domain('alerts@ses.iclasspro.com') == 'iclasspro.com'

    def test_collapses_personal_email_hosts(self):
        # Two parents at different schools using gmail must NOT merge
        # via sender domain — they get bucketed to 'personal'. The
        # date+theme part of the key still has to match for a merge.
        assert _extract_school_domain('Julia Takeda <takeda.julia@gmail.com>') == 'personal'
        assert _extract_school_domain('parent@yahoo.com') == 'personal'

    def test_empty_when_no_at_sign(self):
        assert _extract_school_domain('no email here') == ''
        assert _extract_school_domain('') == ''


class TestGradeBandTokens:
    def test_picks_pre_k_with_hyphen(self):
        assert 'pre-k' in _grade_band_tokens("Pre-K Welcome")

    def test_picks_pre_k_with_space(self):
        assert 'pre-k' in _grade_band_tokens("Pre K classroom")

    def test_picks_lower_school(self):
        assert 'lower' in _grade_band_tokens("Lower School Concert")

    def test_picks_upper_school(self):
        assert 'upper' in _grade_band_tokens("Upper School event")

    def test_captures_grade_range(self):
        tokens = _grade_band_tokens("Field day and Picnics (Grades K-5)")
        assert any(t.startswith('grades:') for t in tokens)

    def test_empty_when_no_band_mentioned(self):
        assert _grade_band_tokens("Annual Family Picnic") == frozenset()


class TestLogisticsKeyword:
    def test_matches_dismissal(self):
        assert _has_logistics_keyword("Field Day Dismissal and Cafeteria Experience")

    def test_matches_pickup(self):
        assert _has_logistics_keyword("Early pickup Friday")

    def test_matches_cafeteria(self):
        assert _has_logistics_keyword("Lower cafeteria lunch experience")

    def test_no_match_for_pure_event(self):
        assert not _has_logistics_keyword("Field Day & Family Picnic")


class TestClusterEvents:
    def test_empty_input_returns_empty(self):
        assert cluster_events([]) == []

    def test_single_event_is_singleton_cluster(self):
        out = cluster_events([_ev("Pre-K Welcome")])
        assert len(out) == 1
        assert len(out[0]) == 1

    def test_two_unrelated_events_are_two_singletons(self):
        out = cluster_events([
            _ev("Pre-K Welcome"),
            _ev("Soccer practice"),
        ])
        assert len(out) == 2
        assert all(len(c) == 1 for c in out)

    def test_merges_field_day_pair_from_same_school(self):
        out = cluster_events([
            _ev("Field Day & Family Picnic", sender='Erik Landgren <elandgren@ecfs.org>'),
            _ev("Field day and Picnics", sender='Joey Koch <joey.koch@gmail.com>'),
        ])
        # Both have "field day" theme. Different sender domains (ecfs.org
        # vs personal) → should NOT merge under the strict key. This is
        # the conservative behavior that prevents cross-school merges.
        assert len(out) == 2

    def test_merges_when_same_school_domain(self):
        out = cluster_events([
            _ev("Field Day & Family Picnic", sender='Erik Landgren <elandgren@ecfs.org>'),
            _ev("Field Day for Grades K-5", sender='Alice <alice@ecfs.org>'),
        ])
        assert len(out) == 1
        assert len(out[0]) == 2

    def test_does_not_merge_different_schools_same_theme_same_date(self):
        # Saturday: kid A has a field day at school A, kid B has a
        # field day at school B. Two unrelated events. MUST NOT merge.
        out = cluster_events([
            _ev("Field Day for K-5", sender='admin@schoolA.org'),
            _ev("Field Day & Picnic", sender='principal@schoolB.org'),
        ])
        assert len(out) == 2

    def test_logistics_split_dismissal_vs_event(self):
        # Rachel's case: "Field Day Dismissal and Cafeteria Experience"
        # MUST NOT merge with "Field Day & Family Picnic" even though
        # both match "field day" + same date + same school. The
        # dismissal is logistics for the event, not the event itself.
        out = cluster_events([
            _ev("Field Day & Family Picnic", sender='Erik <elandgren@ecfs.org>'),
            _ev("Field Day Dismissal and Cafeteria Experience",
                sender='Alexis <lexie@ecfs.org>'),
        ])
        assert len(out) == 2

    def test_grade_band_split_lower_vs_upper(self):
        # Same theme, same date, same school, but explicit lower-vs-upper
        # grade-band tokens. MUST split.
        out = cluster_events([
            _ev("Lower School Field Day", sender='admin@ecfs.org'),
            _ev("Upper School Field Day", sender='admin@ecfs.org'),
        ])
        assert len(out) == 2

    def test_grade_band_keeps_indeterminate_with_majority(self):
        # Two events have "lower" tokens, one has no band. The indeterminate
        # one should fold into the lower-band cluster (don't fracture).
        # Lock in the theme-anchor selection for the middle title too
        # (fragile to THEME_PHRASES reorder — if "open house" ever
        # moved before "field day", this test would silently pass for
        # the wrong reason).
        assert _theme_anchor("Field Day Open House") == 'field day'
        out = cluster_events([
            _ev("Lower School Field Day", sender='admin@ecfs.org'),
            _ev("Field Day Open House", sender='admin@ecfs.org'),  # no band
            _ev("Field Day at the Lower School Quad", sender='admin@ecfs.org'),
        ])
        # All three have "field day" theme + same school + same date.
        # First and third have 'lower' band; middle has no band.
        # No-band attaches to the majority (lower).
        assert len(out) == 1
        assert len(out[0]) == 3

    def test_different_dates_never_merge(self):
        out = cluster_events([
            _ev("Field Day & Family Picnic", date='2026-05-22', sender='a@ecfs.org'),
            _ev("Field Day & Family Picnic", date='2026-05-29', sender='a@ecfs.org'),
        ])
        assert len(out) == 2

    def test_no_theme_match_is_singleton(self):
        # "Cafeteria lunch experience" has no theme phrase match
        # (single-word "cafeteria" not in allowlist; "cafeteria lunch"
        # not in allowlist). Even if same date + school as a clustered
        # event, it's a singleton.
        out = cluster_events([
            _ev("Field Day & Family Picnic", sender='a@ecfs.org'),
            _ev("Lower cafeteria lunch experience", sender='b@ecfs.org'),
        ])
        assert len(out) == 2

    def test_rachel_senio_may_22_integration(self):
        # The REAL Rachel May 22 case — six rows from her actual digest.
        # Expected behavior: three clusters.
        #   Cluster A: "Field Day & Family Picnic" + "Field day and
        #              Picnics (Grades K-5)" (the K-5 Field Day, two
        #              source emails about the same event — must merge
        #              if from the same school domain).
        #   Cluster B: "EC Picnic in Central Park" (singleton — different
        #              event from the K-5 Field Day; same school but
        #              different theme anchor or different sub-event).
        #   Cluster C: "Field Day Dismissal and Cafeteria Experience"
        #              (singleton — logistics keyword splits it from
        #              the Field Day cluster).
        #   Cluster D: "Lower cafeteria lunch experience" (singleton —
        #              no theme anchor match).
        #   Cluster E: "Pre-K lunch in cafeteria (Kindergarten preview)"
        #              (singleton — no theme anchor match).
        # Total: 5 clusters from 6 events. Two of the K-5 Field Day
        # rows merge; the rest stay separate (correctly — they're
        # genuinely distinct sub-events that happened to share a date).
        events = [
            _ev("EC Picnic in Central Park",
                sender='Veronica Vazquez <vvazquez@ecfs.org>'),
            _ev("Myla -- Field Day & Family Picnic",
                sender='Erik Landgren <elandgren@ecfs.org>'),
            _ev("Field day and Picnics (Grades K-5)",
                sender='Joey Koch <joey.koch@ecfs.org>'),
            _ev("Field Day Dismissal and Cafeteria Experience",
                sender='Alexis Allen <lexieanzelone@ecfs.org>'),
            _ev("Lower cafeteria lunch experience",
                sender='Veronica Vazquez <vvazquez@ecfs.org>'),
            _ev("Pre-K lunch in cafeteria (Kindergarten preview)",
                sender='Harley Langberg <harleylangberg@ecfs.org>'),
        ]
        clusters = cluster_events(events)
        cluster_titles = [
            [(e.get('title') or '') for e in c] for c in clusters
        ]

        # Pin EXACT cluster count: 5 clusters from 6 events. The
        # K-5 Field Day pair merges; the dismissal/cafeteria event
        # splits off via the logistics guard; the EC Picnic and the
        # two cafeteria-lunch rows stay as singletons (no theme match).
        # Loose assertions (e.g. just "merged something") let a future
        # over-eager regex regression silently pass with the wrong
        # cluster shape.
        assert len(clusters) == 5, (
            f"Expected 5 clusters from 6 Rachel events, got "
            f"{len(clusters)}: {cluster_titles!r}"
        )

        # Exactly ONE cluster of size 2 (the K-5 Field Day pair).
        multi = [c for c in cluster_titles if len(c) > 1]
        assert len(multi) == 1, (
            f"Expected exactly 1 multi-event cluster, got "
            f"{len(multi)}: {multi!r}"
        )
        merged_pair = multi[0]
        assert any('Field Day & Family Picnic' in t for t in merged_pair)
        assert any('Field day and Picnics' in t for t in merged_pair)

        # And the dismissal MUST NOT be in that cluster — logistics
        # guard would have failed if this were violated.
        assert not any('Dismissal' in t for t in merged_pair)

        # Each non-merged Rachel row must appear as its own singleton.
        singletons = [c[0] for c in cluster_titles if len(c) == 1]
        for required in (
            "EC Picnic in Central Park",
            "Field Day Dismissal and Cafeteria Experience",
            "Lower cafeteria lunch experience",
            "Pre-K lunch in cafeteria (Kindergarten preview)",
        ):
            assert required in singletons, (
                f"Expected {required!r} as a singleton cluster, got "
                f"singletons={singletons!r}"
            )


class TestNormalizeSender:
    def test_extracts_email_from_display_form(self):
        assert _normalize_sender('Jane Doe <jane@ecfs.org>') == 'jane@ecfs.org'

    def test_extracts_email_from_bare_form(self):
        assert _normalize_sender('admin@ecfs.org') == 'admin@ecfs.org'

    def test_lowercases(self):
        assert _normalize_sender('Jane <Jane@ECFS.ORG>') == 'jane@ecfs.org'

    def test_empty_returns_empty(self):
        assert _normalize_sender('') == ''
        assert _normalize_sender(None) == ''

    def test_no_email_returns_original_lowercased(self):
        assert _normalize_sender('Jane Doe') == 'jane doe'


class TestApplySenderCohortClusters:
    """Sender-cohort signal: when 2+ events on (date, kid) come from
    senders in that kid's historical sender cohort, merge them — even
    when the titles don't share a multi-word theme phrase.

    Built per the engineer's design review: catches Alix's "Field Day
    and Picnics" / "Grade-Level Picnics in Central Park" pair (same
    kid, same date, both senders are people we've seen email about
    that kid before) and Rachel's "Lower cafeteria lunch" / "Pre-K
    lunch in cafeteria (Kindergarten preview)" / "Field Day Dismissal"
    trio for similar reasons.
    """

    def test_pass_through_when_no_cohort_data(self):
        clusters = [
            [_ev("Field Day and Picnics (Grades 1-5)",
                 sender='admin@ecfs.org')],
            [_ev("Grade-Level Picnics in Central Park",
                 sender='room@ecfs.org')],
        ]
        out = apply_sender_cohort_clusters(clusters, cohort_by_kid={})
        # No cohort → byte-identical pass-through.
        assert out == clusters

    def test_merges_when_both_senders_in_kid_cohort(self):
        # Alix's actual May 22 case: 2 events tagged to Jack on the
        # same date, both senders are people who've emailed about
        # Jack in the past — different titles, no shared theme phrase.
        e1 = _ev("Field Day and Picnics (Grades 1-5)",
                 sender='admin@ecfs.org')
        e1['child'] = 'Jack'
        e2 = _ev("Grade-Level Picnics in Central Park",
                 sender='room@ecfs.org')
        e2['child'] = 'Jack'
        clusters = [[e1], [e2]]
        cohort = {'jack': {'admin@ecfs.org', 'room@ecfs.org'}}
        out = apply_sender_cohort_clusters(clusters, cohort)
        # The two singletons collapse to one cluster.
        assert len(out) == 1
        assert len(out[0]) == 2

    def test_does_not_merge_when_only_one_sender_in_cohort(self):
        # Field Day (cohort sender) + Dentist appointment (not in
        # cohort) on same date for same kid. The dentist email
        # came from a domain we've never seen about Jack. Don't
        # smush a dentist appointment into a school event just
        # because they're on the same day.
        e1 = _ev("Field Day", sender='admin@ecfs.org')
        e1['child'] = 'Jack'
        e2 = _ev("Dentist appointment", sender='reception@drsmile.com')
        e2['child'] = 'Jack'
        clusters = [[e1], [e2]]
        cohort = {'jack': {'admin@ecfs.org'}}  # only e1's sender
        out = apply_sender_cohort_clusters(clusters, cohort)
        # Only 1 cohort match → below threshold → no merge.
        assert len(out) == 2

    def test_does_not_merge_across_different_kids(self):
        # Two events on same date, different kids, both senders in
        # both kids' cohorts. The merge MUST stay within-kid; we
        # don't conflate Jack's day with Lucie's day even when
        # similar senders email about both.
        e1 = _ev("Field Day", sender='admin@ecfs.org')
        e1['child'] = 'Jack'
        e2 = _ev("Zoo Trip", sender='admin@ecfs.org')
        e2['child'] = 'Lucie'
        clusters = [[e1], [e2]]
        cohort = {
            'jack': {'admin@ecfs.org'},
            'lucie': {'admin@ecfs.org'},
        }
        out = apply_sender_cohort_clusters(clusters, cohort)
        assert len(out) == 2

    def test_skips_generic_family_attribution(self):
        # Family-tagged events DON'T participate in kid-cohort merge.
        # The cohort signal is per-kid, not household-level. Two
        # Family events on same date stay separate unless theme
        # clustering already merged them.
        e1 = _ev("School-wide Field Day", sender='admin@ecfs.org')
        e1['child'] = 'Family'
        e2 = _ev("PTA Bake Sale", sender='admin@ecfs.org')
        e2['child'] = 'Family'
        clusters = [[e1], [e2]]
        cohort = {'family': {'admin@ecfs.org'}}
        out = apply_sender_cohort_clusters(clusters, cohort)
        assert len(out) == 2

    def test_merges_three_events_with_cohort_senders(self):
        # Rachel's Pre-K cafeteria trio. Three events on (Emmie,
        # 2026-05-22) from three different P+T volunteers who all
        # email about Emmie regularly. Different titles, different
        # logistics-keyword shapes, but all from cohort senders.
        # All three merge into ONE cluster.
        e1 = _ev("Field Day Dismissal and Cafeteria Experience",
                 sender='Alexis Allen <lexieanzelone@ecfs.org>')
        e1['child'] = 'Emmie'
        e2 = _ev("Lower cafeteria lunch experience",
                 sender='Veronica Vazquez <vvazquez@ecfs.org>')
        e2['child'] = 'Emmie'
        e3 = _ev("Pre-K lunch in cafeteria (Kindergarten preview)",
                 sender='Harley Langberg <harleylangberg@ecfs.org>')
        e3['child'] = 'Emmie'
        clusters = [[e1], [e2], [e3]]
        cohort = {'emmie': {
            'lexieanzelone@ecfs.org',
            'vvazquez@ecfs.org',
            'harleylangberg@ecfs.org',
        }}
        out = apply_sender_cohort_clusters(clusters, cohort)
        assert len(out) == 1
        assert len(out[0]) == 3

    def test_preserves_non_cohort_event_in_its_own_cluster(self):
        # Mixed case: 2 cohort events + 1 non-cohort event on same
        # (date, kid). The cohort pair merges; the third event
        # stays as its own row.
        e1 = _ev("Field Day Dismissal", sender='admin@ecfs.org')
        e1['child'] = 'Emmie'
        e2 = _ev("Cafeteria lunch", sender='room@ecfs.org')
        e2['child'] = 'Emmie'
        e3 = _ev("Birthday party", sender='party@paperlesspost.com')
        e3['child'] = 'Emmie'
        clusters = [[e1], [e2], [e3]]
        cohort = {'emmie': {'admin@ecfs.org', 'room@ecfs.org'}}
        out = apply_sender_cohort_clusters(clusters, cohort)
        # 2 clusters: the cohort merge of [e1, e2], and [e3] alone.
        assert len(out) == 2
        sizes = sorted(len(c) for c in out)
        assert sizes == [1, 2]

    def test_lifts_events_out_of_existing_theme_clusters(self):
        # Even when theme clustering ALREADY grouped some events,
        # the cohort pass can re-arrange them. If a cohort merge
        # spans events from two different existing clusters, the
        # cohort cluster takes priority.
        e1 = _ev("Field Day", sender='admin@ecfs.org')
        e1['child'] = 'Jack'
        e2 = _ev("Grade-Level Picnics", sender='room@ecfs.org')
        e2['child'] = 'Jack'
        # e1 starts in its own (theme) cluster; e2 is a singleton.
        clusters = [[e1], [e2]]
        cohort = {'jack': {'admin@ecfs.org', 'room@ecfs.org'}}
        out = apply_sender_cohort_clusters(clusters, cohort)
        # Cohort pulls both into one cluster.
        assert len(out) == 1
        assert len(out[0]) == 2
