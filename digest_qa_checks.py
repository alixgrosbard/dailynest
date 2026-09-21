"""
digest_qa_checks — deterministic (no-LLM) gate + coverage checks for the
daily Digest Spot-Check QA email.

Strict firewall: NOTHING in this module calls Anthropic. The determinism
rule applies here. The AI review layer lives in digest_spotcheck.py and is
kept separate on purpose.

Every check is a pure function: it takes already-extracted structured input
and returns a list of Finding. That shape is the "graduation seam" — a future
pre-send hook can call the same functions, filter to
`can_pre_send and severity == 'catastrophic'`, and fail open. For now every
caller is the report-only QA email; nothing here blocks a send.
"""

import re
from dataclasses import dataclass

# ------------------------------------------------------------------ clip math
# ONE definition of "how big is too big", imported by every caller that used to
# hardcode its own number. Before 2026-08-04 four different literals (102000,
# 102_400, 95000, 78_000) were scattered across digest_sender, web_server and
# digest_safety_gate, several of them comparing a RAW-HTML byte count against
# Gmail's ON-THE-WIRE limit — a unit mismatch that made those checks silently
# unfireable.
#
# The distinction that matters: Gmail's ~102KB clip applies to the ENCODED
# message. Transfer-encoding (quoted-printable / base64) inflates the HTML body
# on the wire, so a digest clips for the reader well before its raw HTML
# reaches 102KB. Compare raw HTML against GMAIL_CLIP_HTML_BYTES; compare an
# on-wire size against GMAIL_CLIP_ENCODED_BYTES. Never cross them.
GMAIL_CLIP_ENCODED_BYTES = 102_400   # Gmail's clip point, ON THE WIRE (encoded)
CLIP_ENCODING_INFLATION = 1.38       # measured 2026-08-03: observed 1.34-1.43
GMAIL_CLIP_HTML_BYTES = 74_200       # the RAW-HTML line a reader actually clips at

# Back-compat alias: imported by name in tests/test_digest_qa_checks.py and
# tests/test_digest_css_class_links.py. Same meaning, now derived rather than
# guessed (it was 78_000, from an assumed 1.31 inflation).
CLIP_HTML_WARN_BYTES = GMAIL_CLIP_HTML_BYTES

# What the RENDERER trims to, and the ceiling its tier-5 hard-fit re-render
# guarantees. These are content decisions, not health-check numbers — the
# safety gate's size tiers key off them so the gate measures the renderer's own
# contract rather than a Gmail number it was never really testing.
#
# Both used to be independent hardcoded literals (95_000 / 100_000) left over
# from the SAME raw-vs-encoded unit mismatch fixed above for
# GMAIL_CLIP_HTML_BYTES — 100_000 was picked as "margin under Gmail's 102KB"
# by comparing a raw-HTML count directly against the ENCODED limit. Because
# nothing linked them to GMAIL_CLIP_HTML_BYTES they drifted out of sync with
# it: a digest landing between 74_200 (the real clip line) and 95_000 (where
# the trim ladder used to start) shipped completely untrimmed and still got
# clipped by Gmail — becky's 86,009-byte digest on 2026-08-05 is exactly that
# gap. Deriving both from GMAIL_CLIP_ENCODED_BYTES closes the gap and makes
# the drift structurally impossible to repeat (see
# tests/test_digest_qa_checks.py::TestRenderConstantsStayBelowClipLine).
#
# HARD_FIT_CEILING must be the TRUE worst-case-safe raw ceiling, not the
# midpoint one. GMAIL_CLIP_HTML_BYTES (74_200) already divides by the
# midpoint inflation (1.38) for the detection/measurement side. The
# renderer's hard ceiling has to hold even at the WORST observed inflation
# (1.43) — more inflation per raw byte means FEWER raw bytes fit before the
# on-wire size hits Gmail's limit — so it divides by the high end instead.
CLIP_ENCODING_INFLATION_WORST_CASE = 1.43   # measured 2026-08-03 high end

# The TRUE hard ceiling for the renderer's last-resort tier-5 hard-fit pass.
# Tier 5 asserts its own result <= this, so it must sit AT or BELOW the real
# no-clip line (GMAIL_CLIP_HTML_BYTES) — never above it.
HARD_FIT_CEILING = int(GMAIL_CLIP_ENCODED_BYTES / CLIP_ENCODING_INFLATION_WORST_CASE)

# The renderer's normal (tiers 1-3) soft-trim target: comfortably below
# HARD_FIT_CEILING so the cheap soft-trim resolves the overwhelming majority
# of over-budget digests before the expensive tier 4/5 last-resort ever fires.
FINAL_BYTE_BUDGET = HARD_FIT_CEILING - 10_000

# One kid holding this share or more of the household's items, while a sibling
# gets zero, is the mis-attribution signature.
UNEVEN_DOMINANCE_SHARE = 0.8
# With a baseline: a starved kid only counts if they NORMALLY get at least this
# share of items. Filters "Leo just had a quiet day" from "Leo's mail went to Maya".
UNEVEN_BASELINE_MIN_SHARE = 0.2
# Without a baseline we can't tell variance from a bug, so only the extreme
# single-snapshot case fires: a large digest where a sibling is completely empty.
UNEVEN_STRONG_MIN_ITEMS = 8

# Buckets that are not a real child and must never count toward kid skew.
_NON_KID_BUCKETS = {"family", "unknown", "", "all", "everyone"}

# Generic camp/program words that carry no identity — dropped before token
# matching so "Sunshine Day Camp" isn't "covered" by sharing only "day"/"camp".
_CAMP_STOPWORDS = {
    "camp", "camps", "day", "summer", "the", "of", "at", "and", "kids", "kid",
    "program", "programs", "session", "sessions", "week", "weeks", "country",
    "for", "a", "an", "school", "academy", "center", "centre", "club",
}


def _mailed_bytes(html):
    """Bytes as Resend gets them. Imported lazily so this module keeps its
    no-dependency posture; falls back to the raw count if letter_fit is
    unavailable, which can only over-report, never under-report."""
    try:
        import letter_fit
        return letter_fit.mailed_bytes(html)
    except Exception:
        return len((html or "").encode("utf-8"))


@dataclass(frozen=True)
class Finding:
    """One QA observation about one digest (or one household, for coverage).

    layer:        'gate' (deterministic) | 'coverage' | 'review' (AI)
                  | 'pre_send' (digest_safety_gate.py)
    severity:     'low' | 'medium' | 'high' | 'major' | 'catastrophic'
                  ('major' is the pre-send gate's send+alert tier)
    bucket:       'known' (matches a catalogued recurring issue) | 'novel'
    can_pre_send: forward-looking — may this check graduate to a pre-send
                  fail-open gate? GRADUATED 2026-06-11: digest_safety_gate.py
                  now runs its own pre-send checks with this same Finding
                  shape; the checks in THIS module remain report-only.
    """
    check_id: str
    layer: str
    severity: str
    message: str
    user: str = ""
    bucket: str = "known"
    can_pre_send: bool = False


def check_clip_size(html, user=""):
    """Flag a rendered digest big enough that the reader's copy gets clipped.

    Measures raw-HTML UTF-8 bytes (not characters) against GMAIL_CLIP_HTML_BYTES
    — the raw size that inflates past Gmail's on-wire limit once encoded.
    Measured on the MAILED bytes (letter_fit.mailed_bytes): the stored copy
    carries an invisible snapshot comment the provider never gets.
    """
    size = _mailed_bytes(html)
    if size >= CLIP_HTML_WARN_BYTES:
        return [Finding(
            check_id="clip_size",
            layer="gate",
            severity="high",
            message=("This digest is long enough that Gmail cuts off the bottom — "
                     "the reader misses the last items unless they tap "
                     "'View entire message'."),
            user=user,
            bucket="known",
            can_pre_send=False,
        )]
    return []


def _counts_by_registered_kid(item_counts, registered_kids):
    """Map each registered kid to its count, matching keys case-insensitively
    (the renderer's labels and the roster's names often differ in case)."""
    lowered = {}
    for k, v in (item_counts or {}).items():
        lowered[(k or "").strip().lower()] = lowered.get((k or "").strip().lower(), 0) + int(v or 0)
    return {kid: lowered.get(kid.strip().lower(), 0) for kid in registered_kids}


def check_uneven_distribution(kid_item_counts, registered_kids, user="",
                              baseline_counts=None):
    """Flag a multi-kid household whose digest items pile onto one child while a
    sibling gets none — the aggregate symptom of the multi-kid attribution bug
    cluster that no single guard catches.

    A single digest can't tell a real mis-attribution from a kid's quiet day,
    so we lean on the household's own history when we have it:
      - baseline_counts given: only flag a starved kid who NORMALLY gets a
        meaningful share of items (>= UNEVEN_BASELINE_MIN_SHARE).
      - no baseline: only the extreme case (a large digest, sibling at zero)
        fires, so we don't cry wolf on normal variance.

    kid_item_counts / baseline_counts: {kid_name: count}, matched to the roster
    case-insensitively. baseline_counts is the per-kid total over recent digests.
    """
    kids = [k for k in (registered_kids or []) if (k or "").strip()]
    if len(kids) < 2:
        return []

    counts = _counts_by_registered_kid(kid_item_counts, kids)
    total = sum(counts.values())
    if total < UNEVEN_STRONG_MIN_ITEMS and not baseline_counts:
        return []  # too sparse, and no history to lean on
    if total <= 0:
        return []

    top_kid, top_count = max(counts.items(), key=lambda kv: kv[1])
    if top_count / total < UNEVEN_DOMINANCE_SHARE:
        return []

    starved = [k for k in kids if k != top_kid and counts[k] == 0]
    if not starved:
        return []  # dominance alone isn't enough; need a sibling at zero

    if baseline_counts:
        base = _counts_by_registered_kid(baseline_counts, kids)
        base_total = sum(base.values())
        if base_total <= 0:
            return []
        # Keep only starved kids who normally pull a real share of the mail.
        starved = [k for k in starved
                   if base[k] / base_total >= UNEVEN_BASELINE_MIN_SHARE]
        if not starved:
            return []
    else:
        # No history: require the strong-floor large digest.
        if total < UNEVEN_STRONG_MIN_ITEMS:
            return []

    starved = sorted(starved)
    share = round(100 * top_count / total)
    return [Finding(
        check_id="uneven_distribution",
        layer="gate",
        severity="medium",
        message=(f"Almost everything in this digest ({share}%) went to {top_kid}, "
                 f"and {', '.join(starved)} got nothing. Worth checking the emails "
                 "were tagged to the right kid."),
        user=user,
        bucket="known",
        can_pre_send=False,
    )]


# --- Known-issue catalogue -------------------------------------------------
# Maps the recurring digest problems we've already fought to detector phrase
# groups. An AI review finding is "known" when ANY group fully matches (every
# substring in the group present, case-insensitive); else it's "novel" and gets
# surfaced separately so a fresh problem jumps out. Extend as patterns recur —
# the email *suggests* promotion, a human edits this list.
KNOWN_ISSUE_CATALOG = [
    ("camp_label_lost", "camp items lose their camp label",
     [["camp", "label"], ["camp", "orphan"], ["bring", "no camp"]]),
    ("marketing_leakage", "marketing/promo noise as a kid item",
     [["promo"], ["marketing"], ["sale", "item"], ["package", "pickup"], ["% off"]]),
    ("todo_overflow_cap", "to-do list capped with no '+N more'",
     [["+n more"], ["+ n more"], ["to-do", "8"], ["more", "link"], ["overflow"]]),
    ("wrong_kid", "item attributed to the wrong kid",
     [["wrong kid"], ["wrong child"], ["mis-attribut"], ["misattribut"]]),
    ("uneven_distribution", "lopsided kid distribution",
     [["lopsided"], ["one kid", "all"], ["dominat", "kid"]]),
    ("family_leakage", "adult/family-only item in the kid digest",
     [["adult", "item"], ["family-only"], ["family only"]]),
    ("clip_size", "digest clipped by Gmail",
     [["clip"], ["over the gmail"], ["102kb"], ["100kb"], ["truncat", "gmail"]]),
    ("undated_todo", "undated to-do renders nowhere",
     [["undated"], ["no date", "rsvp"], ["dateless"]]),
    ("missing_date", "event has a date but renders undated/past",
     [["renders undated"], ["stamped", "past"], ["past-dated"]]),
    ("garbled_title", "garbled/duplicated/empty title",
     [["garbl"], ["raw template"], ["{{"], ["duplicate", "row"], ["empty title"]]),
    ("wrong_section", "item in the wrong section/grouping",
     [["wrong section"], ["mis-group"], ["misgroup"], ["this week", "coming up"],
      ["person", "school"]]),
    ("school_wide_grouping", "school-wide items mis-grouped",
     [["school-wide"], ["general school"], ["schoolwide"]]),
    ("subject_mismatch", "subject line doesn't match contents",
     [["subject", "match"], ["subject line", "wrong"]]),
    ("cross_wired_subtitle", "subtitle cross-wired from another kid",
     [["cross-wired"], ["wrong subtitle"], ["subtitle", "different kid"]]),
    ("dup_event", "duplicate event/row",
     [["duplicate event"], ["same event twice"], ["appears twice"], ["duplicate", "row"],
      ["shown twice"], ["listed twice"]]),
    # --- recall / ingestion gaps ---
    ("forwarded_stripped", "forwarded school content stripped as a reply quote",
     [["forwarded", "stripped"], ["quoted", "removed"], ["forward", "lost"]]),
    ("camp_under_extracted", "long camp guide under-extracted (theme days/packing missing)",
     [["theme day", "missing"], ["packing list", "missing"], ["only one session"],
      ["guide", "missing"]]),
    ("multi_kid_camp", "only one of two registered kids extracted for a camp",
     [["both kids", "camp"], ["only one kid", "camp"], ["second kid", "camp"]]),
    ("reschedule_twin", "rescheduled event left a stale duplicate (old + new date)",
     [["both dates"], ["old date", "new date"], ["reschedul", "duplicate"],
      ["before and after"]]),
    ("recurring_class_dup", "recurring weekly class duplicated",
     [["recurring", "duplicate"], ["weekly class", "twice"], ["same class", "repeated"]]),
    ("bare_title", "bare/generic title with no context",
     [["generic title"], ["bare title"], ["no context", "title"], ["vague title"],
      ["just says"]]),
    ("kid_name_fragment", "kid's event dropped on a name mismatch",
     [["name mismatch"], ["nickname", "match"], ["last name", "title"],
      ["registered name"]]),
    ("grade_guard", "kid's own event hidden by the grade filter",
     [["grade", "hidden"], ["grade", "filter"], ["wrong grade"], ["grade mismatch"]]),
    ("timezone_deadline", "deadline dropped due to timezone",
     [["timezone"], ["time zone"], ["utc"], ["west coast", "deadline"]]),
    ("deadline_not_resurfaced", "open deadline to-do stopped reappearing",
     [["stopped showing"], ["no longer appears"], ["disappeared before", "due"],
      ["only showed once"]]),
    ("party_no_event", "party invite stored as a dateless to-do, not an event",
     [["party", "no event"], ["invite", "no date"], ["rsvp", "no event"],
      ["birthday", "dateless"]]),
    ("events_far_future", "events past the horizon dropped with no signpost",
     [["far future"], ["more than 30 days"], ["beyond the window"], ["no signpost"]]),
    ("subject_thread", "constant subject collapsed digests into one Gmail thread",
     [["same thread"], ["threaded together"], ["subject", "every day"]]),
    ("empty_digest", "digest is empty when it shouldn't be",
     [["empty digest"], ["nothing in the digest"], ["no items", "should"], ["blank digest"]]),
]


def classify_finding(message):
    """Tag an AI review finding 'known' (matches the catalogue) or 'novel'.

    Returns (bucket, issue_id). issue_id is the matched catalogue id, or None
    for novel. Deterministic — no LLM. Empty/whitespace -> novel.
    """
    text = (message or "").lower().strip()
    if not text:
        return ("novel", None)
    for issue_id, _label, groups in KNOWN_ISSUE_CATALOG:
        for group in groups:
            if all(token in text for token in group):
                return ("known", issue_id)
    return ("novel", None)


def known_issue_label(issue_id):
    """Human label for a catalogue id (for the '→ matches: ...' email line)."""
    for iid, label, _ in KNOWN_ISSUE_CATALOG:
        if iid == issue_id:
            return label
    return issue_id or ""


def count_kids_without_camp(children):
    """How many registered kids have no camp/summer program on file.

    Aggregate signal for the QA email's one-liner ("N kids have no camp on
    file") — replaces the per-kid spam that check_camp_coverage used to emit.
    """
    n = 0
    for c in (children or []):
        if not (c.get("name") or "").strip():
            continue
        if not str(c.get("camp") or "").strip():
            n += 1
    return n


# Words in a title/sender that mark an event as plausibly about a camp. Used to
# keep an UNRELATED event (e.g. "Central Park field trip") from falsely
# "covering" a camp it merely shares a word with.
CAMP_TITLE_HINTS = ("camp", "sleepaway", "counselor", "bunk", "theme day", "session")


def is_camp_candidate_event(event, camp_sender_domains=None):
    """Is this ingested event plausibly about a camp? True if its text carries a
    camp hint or it comes from a known camp sender domain. The coverage check
    only counts candidates, so a non-camp event can't mask a real gap."""
    e = event or {}
    blob = " ".join(str(e.get(k) or "") for k in
                    ("camp_label", "title", "task", "source_subject")).lower()
    if any(h in blob for h in CAMP_TITLE_HINTS):
        return True
    sender = str(e.get("source_sender") or "").lower()
    dom = sender.split("@")[-1].strip("> ") if "@" in sender else ""
    if dom and camp_sender_domains:
        doms = {d.lower().strip() for d in camp_sender_domains}
        if any(dom == d or dom.endswith("." + d) for d in doms):
            return True
    return False


def _camp_tokens(name):
    """Distinctive lowercase tokens of a camp/program name.

    Drops generic words (camp/day/summer/...) and 1-2 char tokens so matching
    keys on the proper noun ("ramapo", "packer", "vega", "jcc", "92y"), not
    boilerplate. Threshold is 3 so short real names (JCC, 92Y) still match.
    """
    raw = re.split(r"[^a-z0-9]+", (name or "").lower())
    return {t for t in raw if len(t) >= 3 and t not in _CAMP_STOPWORDS}


def _event_haystack_tokens(event):
    """All identity tokens an ingested camp-candidate event exposes."""
    blob = " ".join(str(event.get(k) or "") for k in
                    ("camp_label", "title", "task", "source_sender", "source_subject"))
    raw = re.split(r"[^a-z0-9]+", blob.lower())
    return {t for t in raw if len(t) >= 3 and t not in _CAMP_STOPWORDS}


def coverage_ack_key(user_email, kid_name, activity):
    """The one identity for "we already answered this coverage question".

    Shared by the check that suppresses a finding, the sweep that records the
    answer, and the DB accessor that stores it — a key derived independently in
    three places would drift and the suppression would silently stop matching.
    Lowercased, whitespace-collapsed, pipe-joined. Empty when any part is blank
    (an un-keyable finding is never suppressed).
    """
    parts = []
    for raw in (user_email, kid_name, activity):
        s = re.sub(r'\s+', ' ', str(raw or '')).strip().lower()
        if not s:
            return ''
        parts.append(s)
    return '|'.join(parts)


def activity_is_camp_shaped(activity):
    """Does this typed activity name read like a camp?

    The coverage check filters candidate events down to camp-SHAPED ones, which
    is right for "Camp Ramapo" and structurally wrong for "Milton Eagles
    Football": a football event carries no camp word, so no ingested row can
    ever match it and the gap can never close. This tells the two apart.
    """
    return bool(re.search(r'\bcamp(?:er)?s?\b', str(activity or ''), re.I))


def _captured_mail_tokens(captured_camp_mail):
    """Distinctive tokens present in the sender/subject of camp-tier CAPTURED
    mail. Used to tell 'no mail at all' from 'mail captured, nothing extracted'
    (the Horace Mann state) — a camp whose tokens appear in captured mail but not
    in any extracted event is an EXTRACTION gap, not a recognition gap."""
    toks = set()
    for m in (captured_camp_mail or []):
        blob = " ".join(str((m or {}).get(k) or "") for k in ("sender", "subject"))
        raw = re.split(r"[^a-z0-9]+", blob.lower())
        toks.update(t for t in raw if len(t) >= 3 and t not in _CAMP_STOPWORDS)
    return toks


def check_camp_coverage(children, ingested_events, user="", camp_sender_domains=None,
                        captured_camp_mail=None, acked=None,
                        activity_match_fix=False):
    """Coverage check: for every kid with a camp on file, did we ingest
    anything about that camp?

    Robust by itself: it filters `ingested_events` down to camp-candidate items
    internally (is_camp_candidate_event), so an unrelated event can't falsely
    "cover" a camp it merely shares a word with — even if the caller passes the
    household's whole event list. Matching keys on token overlap so word-order
    variants match ("Camp Ramapo" vs "Ramapo Country Day Camp").

    When a camp is UNCOVERED, the finding splits two distinct states so the
    dashboard stops conflating them (the Horace Mann gap):
      - camp_extraction_gap: mail from this camp WAS captured (its distinctive
        tokens appear in `captured_camp_mail`) but no dated event came out. The
        real problem is EXTRACTION, not recognition — the fix is the parser
        fallback, not "we're missing the camp's messages."
      - camp_coverage_missing: nothing about the camp was ingested AND no captured
        mail matches it — a genuine recognition/recall gap.
    When `captured_camp_mail` is not supplied, every uncovered camp defaults to
    camp_coverage_missing (byte-identical to the pre-split behavior).

    Kids with no camp on file are counted by count_kids_without_camp(), not
    flagged per-kid here. Bias: when unsure, flag missing — a false "covered"
    would defeat the point.

    `acked` — keys (coverage_ack_key) whose coverage question has already been
    answered "there is nothing in the inbox to find". A finding with no
    resolution path repeats until someone deletes the parent's data, which is
    why eight of these ran for a fortnight; an answered question is dropped
    here, at source, rather than filtered downstream.

    `activity_match_fix` — COVERAGE_ACTIVITY_MATCH_FIX. Two corrections, both
    scoped to a typed activity that is not camp-shaped:
      * candidates are the whole ingested list, not just camp-shaped rows.
        Filtering to camp shape is the guard that stops an unrelated event
        covering a camp it shares a word with, and for "Rockets Baseball" it
        instead guarantees no row can EVER match, so the gap cannot close by
        any amount of correct behaviour. Distinctive-token overlap is already
        the guard doing that work.
      * the message stops claiming no mail arrived. Nothing here reads the
        inbox — it reads extracted rows — so "no emails have come through" is
        an overclaim, and it is the sentence that made eight alerts unactionable.
    OFF, both arms are skipped and every message is byte-identical.
    """
    findings = []
    acked = acked or set()
    camp_events = [e for e in (ingested_events or [])
                   if is_camp_candidate_event(e, camp_sender_domains)]
    # Pre-compute each event's tokens + which kid it's attributed to.
    event_tokens = [(_event_haystack_tokens(e),
                     (e.get("kid_name") or e.get("child") or "").strip())
                    for e in camp_events]
    all_event_tokens = event_tokens
    if activity_match_fix:
        all_event_tokens = [(_event_haystack_tokens(e),
                             (e.get("kid_name") or e.get("child") or "").strip())
                            for e in (ingested_events or [])]
    captured_tokens = _captured_mail_tokens(captured_camp_mail)

    for c in (children or []):
        name = (c.get("name") or "").strip()
        if not name:
            continue
        camps = [s.strip() for s in str(c.get("camp") or "").split(",") if s.strip()]
        if not camps:
            # No camp on file -> we can't verify coverage, but emitting a
            # finding per such kid fleet-wide is pure noise (most parents never
            # fill this field). The email shows a single aggregate count instead
            # via count_kids_without_camp().
            continue

        for camp in camps:
            if coverage_ack_key(user, name, camp) in acked:
                continue
            wanted = _camp_tokens(camp)
            covered = False
            candidates = event_tokens
            non_camp_activity = (activity_match_fix
                                 and not activity_is_camp_shaped(camp))
            if non_camp_activity:
                candidates = all_event_tokens
            for toks, kid in candidates:
                kid_l = kid.lower()
                # An event claimed by a DIFFERENT registered kid doesn't cover
                # this one — that's the multi-kid camp bug (both kids on one
                # guide, only one extracted). Generic/Family events still count.
                if kid_l and kid_l not in _NON_KID_BUCKETS and kid_l != name.lower():
                    continue
                if wanted and (wanted & toks):
                    covered = True
                    break
                # Fallback for camps with no distinctive token: trust an event
                # explicitly attributed to this kid.
                if not wanted and kid_l == name.lower():
                    covered = True
                    break
            if not covered:
                # Split 'no mail' vs 'mail captured, nothing extracted'. If this
                # camp's distinctive tokens appear in captured mail, it's an
                # EXTRACTION gap (Horace Mann), not a recognition gap.
                if wanted and (wanted & captured_tokens):
                    findings.append(Finding(
                        check_id="camp_extraction_gap",
                        layer="coverage",
                        severity="high",
                        message=(f"{name}'s camp \"{camp}\" is sending emails and we're "
                                 "receiving them, but none of its dates made it into the "
                                 "digest — we're reading the mail but not pulling the dates "
                                 "out."),
                        user=user,
                        bucket="known",
                        can_pre_send=False,
                    ))
                elif non_camp_activity:
                    findings.append(Finding(
                        check_id="camp_coverage_missing",
                        layer="coverage",
                        severity="high",
                        message=(f"{name} does \"{camp}\", and nothing about it has "
                                 "reached a briefing yet — either we are missing that "
                                 "provider's mail, or there is none to find."),
                        user=user,
                        bucket="known",
                        can_pre_send=False,
                    ))
                else:
                    findings.append(Finding(
                        check_id="camp_coverage_missing",
                        layer="coverage",
                        severity="high",
                        message=(f"{name} is signed up for \"{camp}\", but no emails about "
                                 "it have come through — we may be missing that camp's "
                                 "messages."),
                        user=user,
                        bucket="known",
                        can_pre_send=False,
                    ))
    return findings


# ------------------------------------------------------------------ letter
# rows (repeats + orphaned context)
# Nightly QA, graded off the HTML a parent actually got. A repeat is the
# same happening twice; an orphan is an RSVP / form / shoes row sitting
# beside its event instead of under it. Founder 2026-09-21.

_ROW_RE = re.compile(
    r'<table class="dn-row"([^>]*)>(.*?)<div class="dn-row-title">(.*?)</div>',
    re.I | re.S)
_TAG_RE = re.compile(r'<[^>]+>')
_DATE_RE = re.compile(r'class="dn-row-date">(.*?)</div>', re.I | re.S)
_TIME_RE = re.compile(r'<span class="dn-row-time">(.*?)</span>', re.I | re.S)


def _clean_html_text(value):
    text = _TAG_RE.sub('', str(value or ''))
    text = (text.replace('&middot;', '·').replace('&nbsp;', ' ')
            .replace('&#39;', "'").replace('&#x27;', "'").replace('&amp;', '&'))
    return ' '.join(text.split())


def visible_letter_rows(html):
    """``(title, nested, date, clock)`` for every one-brain row in the HTML."""
    rows = []
    for match in _ROW_RE.finditer(html or ''):
        nested = 'data-dn-context-action' in (match.group(1) or '')
        prefix = match.group(2) or ''
        date_m = _DATE_RE.search(prefix)
        date = _clean_html_text(date_m.group(1)) if date_m else ''
        title_html = match.group(3) or ''
        time_m = _TIME_RE.search(title_html)
        clock_raw = _clean_html_text(time_m.group(1)) if time_m else ''
        title_html = _TIME_RE.sub('', title_html)
        title = _clean_html_text(title_html)
        if not title:
            continue
        try:
            import row_hygiene as _rh
            clock = _rh.row_clock({'time': clock_raw}) if clock_raw else ''
        except Exception:
            clock = clock_raw
        rows.append((title, nested, date, clock))
    return rows


def check_repeat_rows(html, user=""):
    """The same happening twice in one letter, however it was worded.

    Two days of one trip, or two schools closed for the same holiday, are
    not repeats. Graded off delivered Sunday HTML (Jordan's two pediatric
    rows; Meg's Homecoming with and without the year; Allison's Brearley
    vs Brownstone Yom Kippur).
    """
    try:
        import row_hygiene as _rh
    except Exception:
        return []
    findings = []
    seen = []
    for title, nested, date, clock in visible_letter_rows(html):
        if nested:
            continue
        key = _rh.same_fact_title(title)
        tokens = _rh.significant_tokens(title)
        for prev_title, prev_key, prev_tokens, prev_date, prev_clock in seen:
            if date != prev_date:
                continue
            if clock and prev_clock and clock != prev_clock:
                continue
            if _rh.org_prefixes_conflict(title, prev_title):
                continue
            same = bool(key and key == prev_key)
            same = same or bool(tokens and tokens == prev_tokens)
            same = same or (
                min(len(tokens), len(prev_tokens)) >= 3
                and _rh.token_overlap(tokens, prev_tokens) >= 0.75)
            if not same:
                continue
            findings.append(Finding(
                check_id="repeat_row",
                layer="gate",
                severity="medium",
                message=("This briefing said the same thing twice: "
                         f"“{prev_title}” and “{title}”."),
                user=user,
                bucket="known",
                can_pre_send=False,
            ))
            break
        seen.append((title, key, tokens, date, clock))
    return findings


def check_orphaned_context(html, user=""):
    """An RSVP / form / shoes row that belongs under an event in this letter."""
    try:
        import event_context as _ec
    except Exception:
        return []
    rows = visible_letter_rows(html)
    happening = []
    for title, nested, _date, _clock in rows:
        if nested or _ec.context_title(title):
            continue
        happening.append({
            'title': title,
            'date': '2099-01-01',
            'child': '',
        })
    findings = []
    for title, nested, _date, _clock in rows:
        if nested or not _ec.context_title(title):
            continue
        action = {'task': title, 'deadline': '', 'child': ''}
        target = _ec._named_event_target(action, happening)
        if target is None:
            continue
        findings.append(Finding(
            check_id="orphaned_context",
            layer="gate",
            severity="medium",
            message=("A to-do is sitting beside its event instead of under it: "
                     f"“{title}” belongs with “{target.get('title')}”."),
            user=user,
            bucket="known",
            can_pre_send=False,
        ))
    return findings
