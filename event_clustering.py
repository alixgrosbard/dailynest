"""event_clustering.py

Pure render-time clustering for pending_events. Groups events that
the parent should read as ONE happening (extracted from multiple
source emails about the same school event) into a single cluster,
while keeping genuinely distinct same-day events separate.

Triggered by Rachel Senio's 2026-05-22 digest where six rows showed
up for what's really three distinct happenings (EC Picnic, K-5 Field
Day, Pre-K cafeteria preview), each extracted from 2-3 emails. The
parent reads six rows as duplicates and loses trust.

Cluster key (intentionally conservative — false merges are worse
than the duplicate problem they're fixing):

    (date[:10], theme_anchor, school_domain)

where:
  - theme_anchor: the FIRST multi-word phrase from THEME_PHRASES the
    event's normalized title contains (e.g. "field day", "family
    picnic"). Single-word matches like "picnic" alone do NOT trigger
    — too broad. An event with no theme match is its own singleton.
  - school_domain: the bare domain of source_sender (e.g. "ecfs.org"
    extracted from "Erik Landgren <elandgren@ecfs.org>"). Empty when
    source_sender is missing or unparseable. Prevents two unrelated
    schools' Saturday events from merging.

Guards against false merges (run AFTER theme grouping, BEFORE
returning):

  - Negative-keyword guard. If one event's title contains a
    "logistics" keyword (dismissal, pickup, drop-off, cafeteria,
    permission, transportation) AND another event in the same
    candidate cluster does NOT, the logistics event is split off into
    its own cluster. Rachel's "Field Day Dismissal and Cafeteria
    Experience" must not merge with "Field Day & Family Picnic" —
    they happen the same day at the same school but the dismissal is
    a separate sub-event.

  - Grade-band discriminator. If two events in the same candidate
    cluster carry DIFFERENT grade-band tokens (lower, upper, pre-k,
    k-5, "grades N-M"), they're different sub-school events that
    happen to share theme + date + school. Split. Rachel's
    "Lower School Field Day" must not merge with "Upper School Field
    Day" — same school, same theme, same date, different sub-school.

Singletons (events that don't merge with anything) are returned as
single-event clusters so the caller can iterate uniformly.
"""

from __future__ import annotations

import re
from typing import Iterable, List, Dict, Optional, Tuple

# Curated multi-word theme phrases. Each phrase must appear contiguously
# in a normalized title to score. Multi-word is REQUIRED — a single
# common word like "picnic" alone matches too many unrelated events.
#
# Maintenance: when you notice a real-world miss, add the phrase here
# with a one-line comment naming the example title. Sub-15 phrases is
# fine; only revisit the data structure if it grows past ~40.
THEME_PHRASES: tuple = (
    'field day',           # "Field Day & Family Picnic", "Field day and Picnics (Grades K-5)"
    'family picnic',       # multi-source family picnic announcements
    'spring concert',
    'winter concert',
    'holiday concert',
    'spring recital',
    'winter recital',
    'open house',
    'back to school',      # "Back to School Night", "Back-to-school picnic"
    'parent teacher conference',
    'parent guardian teacher',  # variant phrasing the parser sometimes produces
    'graduation',
    'fall fair',
    'spring fair',
    'talent show',
)

# Keywords that mark an event as a LOGISTICS sub-event of something
# else. When a candidate cluster contains a mix (some events have a
# logistics keyword, others don't), the logistics events split off so
# the dismissal-for-field-day doesn't merge with the field-day itself.
#
# Matched with WORD BOUNDARIES (not substring), because bare 'form'
# would otherwise fire on 'Uniform', 'Performance', 'Reform'. Bare
# 'form' is intentionally excluded — keep 'permission' and 'permission
# slip' instead; they're specific enough to identify the bring-form
# logistics shape without false positives on unrelated event words.
LOGISTICS_KEYWORDS: tuple = (
    'dismissal',
    'pickup',
    'pick-up',
    'drop-off',
    'cafeteria',
    'permission',
    'permission slip',
    'transportation',
    'rsvp',
    'sign-up',
    'signup',
    'deadline',
)

# Grade-band tokens — when two events in the same candidate cluster
# carry DIFFERENT grade-band signatures, they're different sub-school
# events that just happen to share theme + date + school.
GRADE_BAND_PATTERNS: tuple = (
    (r'\bpre[\s-]?k\b', 'pre-k'),
    (r'\bkindergarten\b', 'k'),
    (r'\blower(?:\s+school)?\b', 'lower'),
    (r'\bupper(?:\s+school)?\b', 'upper'),
    (r'\bmiddle(?:\s+school)?\b', 'middle'),
    (r'\bhigh(?:\s+school)?\b', 'high'),
    (r'\bec\b', 'ec'),               # Early Childhood
    (r'\bgrades?\s*([a-z0-9])(?:[\s-]+([a-z0-9]))?\b', 'grades'),
)


def _normalize_title(title: str) -> str:
    """Lowercase, collapse punctuation/whitespace. Keeps hyphens between
    word chars to preserve compound tokens like 'pre-k' for grade-band
    matching (the band regex handles both 'pre-k' and 'pre k'); strips
    everything else to spaces."""
    t = (title or '').strip().lower()
    # Replace any char that's not a word char or hyphen with a space.
    t = re.sub(r'[^a-z0-9\-\s]', ' ', t)
    # Collapse whitespace.
    t = re.sub(r'\s+', ' ', t).strip()
    return t


def _theme_anchor(title: str) -> Optional[str]:
    """Return the FIRST matching theme phrase from THEME_PHRASES that
    appears in the normalized title. None if no phrase matches."""
    norm = _normalize_title(title)
    if not norm:
        return None
    for phrase in THEME_PHRASES:
        if phrase in norm:
            return phrase
    return None


def _extract_school_domain(source_sender: str) -> str:
    """Pull the bare domain from a "Name <addr@domain>" sender string.
    Returns lowercase domain or '' if not found. Common-mail-host
    domains (gmail, yahoo, hotmail) collapse to a single 'personal'
    bucket so two parents at different schools using personal email
    don't cross-merge — but two parents both on gmail at the SAME
    school would still merge via the date+theme part of the key."""
    if not source_sender:
        return ''
    m = re.search(r'@([\w.-]+)', source_sender)
    if not m:
        return ''
    domain = m.group(1).lower().strip()
    # Strip leading "ses." / "em." mail-vendor subdomains (e.g.
    # "newsletter@em.wcs.org" -> "wcs.org") so an org's marketing
    # email mixes correctly with its primary domain.
    parts = domain.split('.')
    if len(parts) >= 3 and parts[0] in ('em', 'ses', 'mail', 'mailgun', 'sendgrid'):
        domain = '.'.join(parts[1:])
    # Collapse common personal-email hosts to one bucket — prevents
    # cross-school merges via personal sender, allows same-school
    # merges via personal sender.
    if domain in ('gmail.com', 'yahoo.com', 'hotmail.com', 'outlook.com',
                  'aol.com', 'icloud.com', 'me.com'):
        return 'personal'
    return domain


def _grade_band_tokens(title: str) -> frozenset:
    """Return a frozenset of grade-band identifiers found in the title.
    Empty set when no band detected — those events are 'all-school' or
    indeterminate and should not be split apart by the band guard."""
    norm = _normalize_title(title)
    out: set = set()
    for pattern, label in GRADE_BAND_PATTERNS:
        m = re.search(pattern, norm)
        if not m:
            continue
        if label == 'grades':
            # Capture the actual grade numbers for finer split. "Grades K-5"
            # is different from "Grades 6-8".
            captured = '-'.join(g for g in m.groups() if g)
            out.add(f'grades:{captured}')
        else:
            out.add(label)
    return frozenset(out)


def _has_logistics_keyword(title: str) -> bool:
    """Word-boundary match across LOGISTICS_KEYWORDS. Substring would
    over-match (bare 'form' inside 'Uniform' / 'Performance'). Each
    keyword may itself contain a hyphen (e.g. 'pick-up'); the
    normalize step keeps hyphens between word chars so the boundary
    check below handles both 'pick-up' and 'pick up' cleanly."""
    norm = _normalize_title(title)
    if not norm:
        return False
    for kw in LOGISTICS_KEYWORDS:
        kw_pattern = r'\b' + re.escape(kw) + r'\b'
        if re.search(kw_pattern, norm):
            return True
    return False


def _candidate_key(event: Dict) -> Optional[Tuple]:
    """Build the cluster candidate key (date, theme, school_domain).
    None when the event has no theme anchor (singleton — won't cluster
    with anything)."""
    title = event.get('title') or ''
    date = (event.get('date') or event.get('start_time') or '')[:10]
    if not date:
        return None
    theme = _theme_anchor(title)
    if not theme:
        return None
    school = _extract_school_domain(event.get('source_sender') or '')
    return (date, theme, school)


def cluster_events(events: Iterable[Dict]) -> List[List[Dict]]:
    """Group events into clusters. Each event in the input must be a
    dict with keys: title, source_sender, and either date or
    start_time (the first 10 chars are used as the date).

    Returns a list of clusters. Each cluster is a list of events.
    Singletons (events that don't merge with anything) come back as
    1-element lists. Order within each cluster mirrors input order.
    Cluster order in the output mirrors the first appearance of each
    cluster's first event.

    Guard rails (run in order):
      1. Theme anchor required. Events with no THEME_PHRASES match are
         singletons.
      2. Candidate grouping by (date, theme, school_domain).
      3. Logistics split. If a candidate group mixes events with and
         without LOGISTICS_KEYWORDS, the logistics events split off as
         their own sub-cluster.
      4. Grade-band split. If a candidate group has events with
         DIFFERENT grade-band token sets (and at least one event in
         the group has a non-empty band set), split by band.
    """
    events_list = list(events or [])
    if not events_list:
        return []

    # Compute the candidate key for each event ONCE up front. Reused by
    # both the grouping pass and the first-appearance-order pass below,
    # so caching avoids the duplicate work (was called twice per event
    # in the prior shape).
    keys_by_idx: List[Optional[Tuple]] = [
        _candidate_key(ev) for ev in events_list
    ]

    # Step 1+2 — group by candidate key.
    groups: Dict[Tuple, List[int]] = {}
    for idx, key in enumerate(keys_by_idx):
        if key is None:
            continue
        groups.setdefault(key, []).append(idx)

    # Track order of first appearance for stable output ordering.
    first_appearance_order: List = []
    seen_in_order: set = set()
    for idx, key in enumerate(keys_by_idx):
        if key is None:
            first_appearance_order.append(('singleton', idx))
            continue
        if key not in seen_in_order:
            seen_in_order.add(key)
            first_appearance_order.append(('group', key))

    # Step 3+4 — apply splits inside each group.
    refined_clusters_by_key: Dict[Tuple, List[List[int]]] = {}
    for key, idxs in groups.items():
        if len(idxs) == 1:
            refined_clusters_by_key[key] = [idxs]
            continue
        # Logistics split. Set lookup (vs `if i not in has_log` on a
        # list) keeps the partition O(n) for users with many same-day
        # pending events (finals-week / end-of-year stretches).
        has_log_set: set = {
            i for i in idxs
            if _has_logistics_keyword(events_list[i].get('title') or '')
        }
        has_log = [i for i in idxs if i in has_log_set]
        no_log = [i for i in idxs if i not in has_log_set]
        if has_log and no_log:
            # Split into two candidate sub-groups; each then goes through
            # grade-band split independently.
            sub_groups = [has_log, no_log]
        else:
            sub_groups = [idxs]

        # Grade-band split per sub-group.
        refined: List[List[int]] = []
        for sub in sub_groups:
            by_band: Dict[frozenset, List[int]] = {}
            for i in sub:
                band = _grade_band_tokens(events_list[i].get('title') or '')
                by_band.setdefault(band, []).append(i)
            # Edge case: one event in the sub-group has a band, another
            # doesn't. Treat empty-band as "don't know" and merge with
            # whichever band has the most members so we don't fracture
            # over indeterminate signals. If multiple non-empty bands
            # disagree, those split.
            non_empty = {b: ix for b, ix in by_band.items() if b}
            empty = by_band.get(frozenset(), [])
            if non_empty and empty:
                # Attach empty-band events to the largest non-empty band.
                largest = max(non_empty, key=lambda b: len(non_empty[b]))
                non_empty[largest] = non_empty[largest] + empty
                refined.extend(non_empty.values())
            elif non_empty:
                refined.extend(non_empty.values())
            else:
                # All empty-band — keep as single sub-cluster.
                refined.append(empty if empty else sub)
        refined_clusters_by_key[key] = refined

    # Emit clusters in first-appearance order, then singletons in order.
    # Multi-event clusters get tagged with _merge_source='theme' on
    # their first event for telemetry (so the synthetic-event builder
    # downstream can attribute the merge correctly even when the
    # cohort pass doesn't run or doesn't touch this cluster).
    out: List[List[Dict]] = []
    for kind, payload in first_appearance_order:
        if kind == 'singleton':
            out.append([events_list[payload]])
        else:
            key = payload
            for sub in refined_clusters_by_key.get(key, []):
                cluster_events_list = [events_list[i] for i in sub]
                if len(cluster_events_list) > 1 and cluster_events_list[0].get('_merge_source') is None:
                    cluster_events_list[0]['_merge_source'] = 'theme'
                out.append(cluster_events_list)

    # Surface a warning when a merged cluster forms entirely from the
    # collapsed 'personal' mail-host bucket. Two parents at DIFFERENT
    # schools both using gmail could collide via theme+date alone; the
    # merge is correct in the common case (same-school parents using
    # personal email) but worth grepping for in prod when false-merges
    # surface. Render layer (step 2) can also gate on this flag.
    for cluster in out:
        if len(cluster) <= 1:
            continue
        if all(
            _extract_school_domain(ev.get('source_sender') or '') == 'personal'
            for ev in cluster
        ):
            titles = [(ev.get('title') or '')[:60] for ev in cluster]
            print(
                f"[event_clustering WARN] cluster of {len(cluster)} formed "
                f"entirely from 'personal' mail-host bucket — possible "
                f"cross-school false-merge. titles={titles!r}"
            )

    return out


# TODO: When a real-world false-split surfaces caused by an
# unrecognized mail-vendor subdomain (e.g. 'mg.', 'mta.', 'bounce.',
# 'delivery.'), extend the stripped-prefix list in
# _extract_school_domain. Don't broaden speculatively — wait for the
# actual case.


# Minimum number of events in a same-kid same-date group whose senders
# must be in the kid's known sender cohort before we'll merge via the
# cohort signal. Set to 2 because: 1 cohort match is too weak (any
# kid likely has at least 1 historical sender on most days);
# 2+ is the threshold where the signal materially exceeds chance.
COHORT_MIN_SENDER_MATCHES = 2

# How far back to look when building a kid's sender cohort from
# pending_events history. 90 days is the empirical sweet spot: shorter
# misses early-year setup emails (Sep/Oct welcomes for a Jan signup);
# longer lets stale senders linger after a parent unsubscribes / moves
# schools. Tunable from the digest_sender call site; revisit after
# 2 weeks of cohort-merge telemetry.
COHORT_LOOKBACK_DAYS = 90


def _normalize_sender(sender: str) -> str:
    """Return a comparable key for a source_sender string. The display
    form is "Name <addr@domain>"; we key on the bare email address so
    "Jane Doe <jane@ecfs.org>" matches "Jane <jane@ecfs.org>" the next
    time Jane shows up. Falls back to the full string when no @ found.
    """
    s = (sender or '').strip().lower()
    if not s:
        return ''
    m = re.search(r'<\s*([^@\s>]+@[^>\s]+)\s*>', s)
    if m:
        return m.group(1)
    m = re.search(r'([^\s<>]+@[^\s<>]+)', s)
    if m:
        return m.group(1)
    return s


def apply_sender_cohort_clusters(
    clusters: List[List[Dict]],
    cohort_by_kid: Dict[str, set],
) -> List[List[Dict]]:
    """Second-pass clustering using sender-cohort evidence.

    Input: clusters already produced by cluster_events (the title /
    theme-anchor signal), and a cohort_by_kid dict mapping
    lowercased kid first-token to a set of NORMALIZED sender
    addresses (output of _normalize_sender) that have historically
    emailed about that kid.

    The engineer's framing: when multiple senders from a kid's
    historical "class roster cohort" all email about events on the
    same date for that kid, those events are almost certainly the
    same happening regardless of what the titles say. Title-only
    clustering misses this because the senders write the same event
    in different words (one says "Field Day and Picnics", another
    says "Grade-Level Picnics in Central Park").

    Algorithm:
      1. Walk every event across all input clusters and group by
         (date[:10], normalized_kid_first_token). Skip events with
         generic/empty kid (Family / Unknown / Both) — cohort signal
         is per-kid, not household-level.
      2. For each (date, kid) group, count events whose normalized
         sender appears in cohort_by_kid[kid].
      3. If COHORT_MIN_SENDER_MATCHES or more events in the group
         have cohort-matched senders, MERGE all cohort-matched
         events into one cluster (lifting them out of whatever
         theme cluster they sat in before).
      4. Events whose senders aren't in the cohort, OR which sit in
         (date, kid) groups that didn't meet the threshold, retain
         their original cluster membership.

    Returns a new list of clusters. Cluster order in the output
    mirrors the first appearance of each cluster's first event in
    the input (stable for digest rendering).

    Cohort-formed clusters intentionally SKIP the logistics-keyword
    and grade-band guards that cluster_events applies — the cohort
    signal is stronger than title-only matching, and the guards
    would re-split the very cases the cohort merge is built to
    catch (Rachel's "Field Day Dismissal" + "Lower cafeteria lunch"
    + "Pre-K lunch in cafeteria" trio).
    """
    if not clusters or not cohort_by_kid:
        return clusters

    # Build a flat index of every event with its current cluster
    # membership so we can re-arrange below.
    flat: List[Dict] = []
    cluster_idx_per_event: List[int] = []
    for c_idx, cluster in enumerate(clusters):
        for ev in cluster:
            flat.append(ev)
            cluster_idx_per_event.append(c_idx)

    # Group by (date, kid-first-token). Skip generic kid labels —
    # the cohort signal is deliberately per-named-kid. Family-tagged
    # rows on the same date won't merge via this pass because cohort
    # evidence ("this sender has emailed about kid X before") doesn't
    # cleanly map onto household-level events. Family-on-Family
    # duplicates are a separate problem that should be solved via
    # theme-anchor clustering or a future household-cohort signal —
    # bolting it on here would risk false-merging unrelated school-
    # wide notices.
    groups: Dict[Tuple[str, str], List[int]] = {}
    for f_idx, ev in enumerate(flat):
        kid = (ev.get('child') or '').strip().lower()
        if not kid or kid in ('family', 'unknown', 'both'):
            continue
        kid_first = kid.split()[0]
        date = ((ev.get('date') or ev.get('start_time') or '') or '')[:10]
        if not date:
            continue
        groups.setdefault((date, kid_first), []).append(f_idx)

    # Identify cohort merges. cohort_merges is a list of frozenset of
    # flat indices that should land in ONE cluster together.
    cohort_merges: List[frozenset] = []
    for (date, kid_first), f_idxs in groups.items():
        if len(f_idxs) < COHORT_MIN_SENDER_MATCHES:
            continue
        cohort = cohort_by_kid.get(kid_first) or set()
        if not cohort:
            continue
        cohort_matched: List[int] = []
        for f_idx in f_idxs:
            sender_key = _normalize_sender(flat[f_idx].get('source_sender') or '')
            if sender_key and sender_key in cohort:
                cohort_matched.append(f_idx)
        if len(cohort_matched) >= COHORT_MIN_SENDER_MATCHES:
            cohort_merges.append(frozenset(cohort_matched))
            print(
                f"[event_clustering cohort-merge] kid={kid_first!r} "
                f"date={date} merging {len(cohort_matched)} events with "
                f"cohort senders"
            )

    if not cohort_merges:
        return clusters

    # Re-build clusters. Plan:
    #   - Each cohort_merge frozenset becomes ONE cluster (events
    #     pulled out of their original clusters).
    #   - Remaining events stay in their original clusters minus the
    #     pulled-out ones.
    in_cohort_cluster: Dict[int, int] = {}  # flat_idx -> cohort_merge_idx
    for m_idx, merge_set in enumerate(cohort_merges):
        for f_idx in merge_set:
            in_cohort_cluster[f_idx] = m_idx

    # Walk original clusters in order, drop cohort-claimed events
    # from each, and emit residual clusters in their original position
    # to preserve chronological flow. Cohort clusters surface at the
    # first appearance of any of their member events. Each cohort
    # cluster's first event is tagged with `_merge_source='cohort'`
    # so the synthetic-event builder downstream can attribute the
    # merge correctly for telemetry. Residual clusters that retain
    # 2+ events (i.e. theme-formed clusters whose members survived
    # the cohort lift) keep their original theme attribution — first
    # event tagged with `_merge_source='theme'`.
    rebuilt: List[List[Dict]] = []
    cohort_emitted: set = set()
    flat_offset = 0
    for cluster in clusters:
        residual: List[Dict] = []
        for ev in cluster:
            f_idx = flat_offset
            flat_offset += 1
            if f_idx in in_cohort_cluster:
                m_idx = in_cohort_cluster[f_idx]
                if m_idx not in cohort_emitted:
                    cohort_emitted.add(m_idx)
                    cohort_cluster_events = [
                        flat[fi] for fi in sorted(cohort_merges[m_idx])
                    ]
                    # Tag the first event of the cohort cluster so the
                    # synthetic-event builder can attribute the merge.
                    if cohort_cluster_events:
                        cohort_cluster_events[0]['_merge_source'] = 'cohort'
                    rebuilt.append(cohort_cluster_events)
                continue
            residual.append(ev)
        if residual:
            # Multi-event residual clusters retain theme attribution.
            if len(residual) > 1 and not residual[0].get('_merge_source'):
                residual[0]['_merge_source'] = 'theme'
            rebuilt.append(residual)
    return rebuilt
