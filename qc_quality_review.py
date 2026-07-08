"""The Digest Editor — an AI copy-editor pass over the assembled digest.

Runs AFTER the deterministic pipeline assembles the sections, over the SAME
holistic surface the daily spot-check reviews, but as a WRITE pass instead of a
read-only review. One Sonnet call reviews the assembled digest + the family
ROSTER (identical context to the judge) + the composed surfaces (subject /
preheader / opener / hero) and returns STRUCTURED decisions:

  ROWS:      keep | hide(reason_class) | reattribute(target_child) |
             merge_into(id) | edit_description(stripped_text)
  SURFACES:  subject:  ok | rewrite_fallback
             opener:   ok | rewrite_fallback
             preheader: ok | replace('')

The model NEVER authors free text. That is enforced STRUCTURALLY, not by trust:
  * reattribute target must be a roster name, blank, or 'family';
  * edit_description's stripped_text must be a VERBATIM substring of the current
    description (rejected in apply otherwise);
  * surface rewrites map to a FIXED deterministic fallback enum — the model
    only picks the enum value, it never supplies replacement copy.

Lineage: this evolves the tested `qc_quality_review` "does this make sense?"
reviewer (2026-06-03 AI-quality-check design panel) into the digest editor
(architected 2026-07-07). It keeps that pass's guarantees — reversible-only
decisions (a hide is a recoverable footer hide, never a hard delete), grounded,
gated, fail-open, circuit-broken — and adds: the judge's roster context, the
spot-check's cross-row rubric lenses, the judge non-conflict rule, the named-kid
+ fulfill FLOORS before any hide, and surface editing.

GATE — DIGEST_EDITOR_MODE (read at call time; mirrors _assembly_contract_mode):
  off (default)  — byte-identical no-op. Nothing runs.
  shadow         — run the model + compute every would-decision, APPLY NOTHING,
                   log + persist each would-decision (joinable telemetry).
  founder-live   — apply, but only for the parked founder frozenset.
  fleet          — apply for everyone.

This flag ABSORBS the retired QC_QUALITY_CHECK_ENABLED + QC_ALLOWLIST gating.

The judge non-conflict rule (stated verbatim to the model): an item the judge
showed is presumed correct on relevance — the editor only flags duplicates,
sibling-inconsistent attribution, privacy leaks, or surface untruths; it never
re-litigates keep/drop. There is no unhide decision.
"""
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

# Sonnet: the editor is a bounded copy-edit over an already-reasoned digest, not
# a from-scratch synthesis, and it runs on the send path — Sonnet is fast enough
# to keep inside the 60s bound. (The judge, the deeper relevance reasoner, is the
# one that gets Opus-class effort upstream.) Overridable via env.
EDITOR_MODEL = os.environ.get('DIGEST_EDITOR_MODEL', 'claude-sonnet-4-6')

# Parked founder frozenset for founder-live mode. Do not grow — widen by
# flipping DIGEST_EDITOR_MODE to 'fleet', not by adding emails here.
EDITOR_FOUNDER_ALLOWLIST = frozenset({'alixgrosbard@gmail.com'})

# A response that would REMOVE/MUTATE more than this fraction of the rendered
# rows AND at least EDITOR_MIN_MUTATE_FOR_BREAKER of them is treated as a
# malfunction and DISCARDED wholesale (circuit breaker). "Remove/mutate" counts
# hides + reattributes + merges COMBINED — a runaway editor that re-tags or
# hides half the digest is as bad as one that drops it. A real edit touches a
# handful; the absolute floor lets a small digest legitimately fix 1-3 rows.
QC_MAX_REMOVE_FRACTION = 0.40
EDITOR_MAX_MUTATE_FRACTION = QC_MAX_REMOVE_FRACTION
QC_MIN_REMOVE_FOR_BREAKER = 4
EDITOR_MIN_MUTATE_FOR_BREAKER = QC_MIN_REMOVE_FOR_BREAKER

# ---- ROW decisions ----
# keep            — no change.
# hide            — recoverable DB hide (mark_*_hidden, reason 'editor:<class>'),
#                   footer-visible. Floored: a named-kid or fulfill floor
#                   downgrades it to keep.
# reattribute     — in-memory child_name/child mutation ONLY (no learning writes).
#                   target must be a roster name, blank, or 'family'.
# merge_into      — drop a confirmed duplicate into the survivor (recoverable).
# edit_description — replace the description with a VERBATIM substring of itself
#                   (a strip of trailing host-planning noise, a de-dup). Rejected
#                   in apply if not a substring.
_ROW_DECISIONS = {'keep', 'hide', 'reattribute', 'merge_into', 'edit_description'}
# Decisions that REMOVE a row from its section (both recoverable in the footer).
_REMOVE_DECISIONS = {'hide', 'merge_into'}
# Decisions that count toward the circuit breaker (hide + reattribute + merge).
_MUTATE_DECISIONS = {'hide', 'reattribute', 'merge_into'}
_GENERIC = {'family', 'unknown', 'both', ''}

# ---- SURFACE decisions ----
_SUBJECT_VERDICTS = {'ok', 'rewrite_fallback'}
_OPENER_VERDICTS = {'ok', 'rewrite_fallback'}
_PREHEADER_VERDICTS = {'ok', 'replace'}


# ---------------------------------------------------------------------------
# Backward-compatible surface (kept so existing callers/tests import cleanly).
# ---------------------------------------------------------------------------
# The legacy QC decision vocabulary. The row applier still accepts these so the
# older tests + any in-flight decision shapes keep working; they map onto the new
# vocabulary (drop_vague/demote_to_hidden -> hide, re_attribute -> reattribute).
_LEGACY_DECISION_MAP = {
    'drop_vague': 'hide',
    'demote_to_hidden': 'hide',
    're_attribute': 'reattribute',
}
_VALID_DECISIONS = _ROW_DECISIONS | set(_LEGACY_DECISION_MAP.keys())


def editor_mode(email: Optional[str] = '') -> str:
    """Read DIGEST_EDITOR_MODE at call time (mirrors _assembly_contract_mode).

    Returns the EFFECTIVE mode for THIS user:
      'off'          — unset / unknown value, OR founder-live for a non-founder.
      'shadow'       — run + log, apply nothing (fleet-wide when set).
      'founder-live' — apply, but only when `email` is in the founder frozenset;
                       'off' for everyone else.
      'fleet'        — apply for everyone.
    Fail-closed to 'off' on any error."""
    try:
        v = (os.environ.get('DIGEST_EDITOR_MODE') or '').strip().lower()
        if v == 'shadow':
            return 'shadow'
        if v == 'fleet':
            return 'fleet'
        if v == 'founder-live':
            return ('founder-live'
                    if (email or '').strip().lower() in EDITOR_FOUNDER_ALLOWLIST
                    else 'off')
        return 'off'
    except Exception:
        return 'off'


def editor_active(email: Optional[str] = '') -> bool:
    """True when the editor should run AT ALL (any non-off mode) for this user."""
    return editor_mode(email) != 'off'


def editor_should_apply(email: Optional[str] = '') -> bool:
    """True only when decisions should actually MUTATE the digest (founder-live
    for the founder, or fleet). Shadow returns False (run + log, apply nothing)."""
    return editor_mode(email) in ('founder-live', 'fleet')


# ---- Legacy shims: the old flag-name gate, now delegating to editor_mode so
# the retired QC_QUALITY_CHECK_ENABLED + QC_ALLOWLIST are fully absorbed. Any
# lingering caller of qc_enabled()/qc_user_allowed() now reads the new flag. ----
def qc_enabled() -> bool:
    """RETIRED name. Now = 'is the editor active in any mode, fleet-scoped'.
    Kept only so an in-flight import doesn't break; new code calls editor_mode."""
    m = (os.environ.get('DIGEST_EDITOR_MODE') or '').strip().lower()
    return m in ('shadow', 'founder-live', 'fleet')


def qc_user_allowed(email: Optional[str]) -> bool:
    """RETIRED name. Now delegates to the founder frozenset (the only parked
    allowlist the editor keeps). New code uses editor_mode()."""
    return (email or '').lower().strip() in EDITOR_FOUNDER_ALLOWLIST


def qc_item_id(item: Dict[str, Any]) -> str:
    """Stable id for matching a decision back to its item: hash of normalized
    title + date + kid + source email. Unchanged from the QC pass so decision
    ids stay stable across the promotion."""
    title = (item.get('title') or item.get('task') or item.get('item')
             or item.get('change') or '').strip().lower()
    title = re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]', ' ', title)).strip()
    date = (item.get('date') or item.get('start_time') or item.get('deadline') or '')[:10]
    kid = (item.get('child') or item.get('child_name') or 'family').strip().lower()
    # Include the source email so two genuinely-different same-day items that
    # share a title for one kid get DISTINCT ids (audit #29).
    src = (item.get('source_email_id') or item.get('gmail_id') or '').strip()
    return hashlib.sha1(f"{title}|{date}|{kid}|{src}".encode('utf-8')).hexdigest()[:16]


def _db_row_id(item: Dict[str, Any], is_action: bool) -> str:
    """The DB primary id used by mark_*_hidden. Fail-open to ''."""
    if is_action:
        return str(item.get('_action_id') or item.get('item_id') or '').strip()
    return str(item.get('event_id') or item.get('_event_id') or item.get('id') or '').strip()


def parse_decisions(text: str) -> List[Dict[str, Any]]:
    """Robustly parse the model's ROW decision array. Tolerates ```json fences
    and leading/trailing prose. Returns [] on any failure (fail-open)."""
    if not text:
        return []
    s = text.strip()
    m = re.search(r'```(?:json)?\s*(.*?)```', s, re.DOTALL)
    if m:
        s = m.group(1).strip()
    if not s.startswith('['):
        m = re.search(r'\[.*\]', s, re.DOTALL)
        if m:
            s = m.group(0)
    try:
        out = json.loads(s)
    except Exception:
        return []
    if not isinstance(out, list):
        return []
    clean = []
    for d in out:
        if isinstance(d, dict) and d.get('item_id') and d.get('decision') in _VALID_DECISIONS:
            clean.append(d)
    return clean


def parse_editor_response(text: str) -> Tuple[List[Dict[str, Any]], Dict[str, str]]:
    """Parse the FULL editor response: a JSON object with 'rows' (array) and
    'surfaces' (object of surface->verdict). Tolerates a bare rows-array (legacy
    shape) — then surfaces is {}. Fail-open: ([], {}) on any failure.

    Returns (row_decisions, surface_verdicts). Surface verdicts are validated
    against the fixed enum here (an unknown verdict is dropped)."""
    if not text:
        return [], {}
    s = text.strip()
    m = re.search(r'```(?:json)?\s*(.*?)```', s, re.DOTALL)
    if m:
        s = m.group(1).strip()
    obj = None
    try:
        obj = json.loads(s)
    except Exception:
        # Fall back to the first {...} object, else the first [...] rows-array.
        mo = re.search(r'\{.*\}', s, re.DOTALL)
        if mo:
            try:
                obj = json.loads(mo.group(0))
            except Exception:
                obj = None
    if isinstance(obj, dict):
        rows = obj.get('rows') if isinstance(obj.get('rows'), list) else []
        clean_rows = []
        for d in rows:
            if isinstance(d, dict) and d.get('item_id') and d.get('decision') in _VALID_DECISIONS:
                clean_rows.append(d)
        surfaces = {}
        raw_s = obj.get('surfaces') if isinstance(obj.get('surfaces'), dict) else {}
        for name, verdict in raw_s.items():
            v = str(verdict or '').strip().lower()
            if name == 'subject' and v in _SUBJECT_VERDICTS:
                surfaces['subject'] = v
            elif name == 'opener' and v in _OPENER_VERDICTS:
                surfaces['opener'] = v
            elif name == 'preheader' and v in _PREHEADER_VERDICTS:
                surfaces['preheader'] = v
        return clean_rows, surfaces
    # Bare array (legacy) — rows only.
    return parse_decisions(text), {}


# ---------------------------------------------------------------------------
# FLOORS — run BEFORE any editor hide. A floor-blocked hide downgrades to keep.
# ---------------------------------------------------------------------------
def _named_kid_floor_blocks(item: Dict[str, Any], children) -> bool:
    """True iff the row's title/task names EXACTLY ONE registered kid — the same
    named-kid floor the DB layer applies to judge/grade/dup hides. Reuses the
    DB helper so the two stay identical. Fail-open: any error -> not blocked."""
    try:
        from database import _names_exactly_one_registered_kid
        title = (item.get('title') or item.get('task') or item.get('item')
                 or item.get('change') or '')
        return bool(title) and _names_exactly_one_registered_kid(title, children)
    except Exception:
        return False


def _fulfill_floor_blocks(item: Dict[str, Any], kid_names) -> bool:
    """True iff the row carries an unambiguous fulfill signal (a form due, a
    closure, a spirit-day costume, packing/bus logistics, a performance/trip, an
    RSVP) — the same signal the judge's fulfill floor protects. Fail-open."""
    try:
        from judge_consumer import _has_fulfill_signal
        title = (item.get('title') or item.get('task') or item.get('item')
                 or item.get('change') or '')
        desc = (item.get('description') or item.get('source_body') or '')
        sender = (item.get('source_sender') or '')
        return _has_fulfill_signal(title, description=desc, sender=sender,
                                   kid_names=kid_names)
    except Exception:
        return False


def _valid_reattribute_target(target: str, roster_first_names) -> Optional[str]:
    """A reattribute target is only allowed to be a roster name, blank, or
    'family' (never model-authored free text). Returns the canonical target to
    write ('' for blank, 'Family', or the matched roster name), or None to
    REJECT the decision. Fail-open to None (reject -> keep)."""
    t = (target or '').strip()
    tl = t.lower()
    if tl in ('', 'blank', 'none', 'null'):
        return ''
    if tl in ('family', 'both'):
        return 'Family'
    for n in (roster_first_names or []):
        if n and (tl == n.strip().lower() or tl == (n.strip().lower().split()[0] if n.strip() else '')):
            return n
    return None


def apply_qc_decisions(
    sections: Dict[str, List[Dict]],
    decisions: List[Dict[str, Any]],
    db=None,
    user_id: str = None,
    children=None,
    roster_first_names=None,
    kid_names=None,
    apply_mode: bool = True,
) -> Tuple[Dict[str, List[Dict]], List[Dict], List[str]]:
    """Apply editor ROW decisions to the section lists. Circuit-broken + safe.

    Returns (new_sections, hidden_items, audit_log).

      keep / unknown id / rejected -> row stays in place (DEFAULT — safe).
      reattribute (valid target)   -> in-memory child/child_name set; row stays.
      hide                         -> mark_*_hidden(reason 'editor:<class>')
                                      (recoverable footer) AND removed from the
                                      section. Floored: a named-kid or fulfill
                                      floor DOWNGRADES the hide to keep.
      merge_into                   -> removed (confirmed duplicate) + routed to
                                      the recoverable footer.
      edit_description             -> description replaced with the model's
                                      stripped_text, ONLY if it's a verbatim
                                      substring of the current description.

    apply_mode=False (SHADOW): compute + audit every would-decision but MUTATE
    NOTHING (no DB writes, no in-memory changes, sections returned unchanged).

    CIRCUIT BREAKER: if hides + reattributes + merges COMBINED would touch more
    than EDITOR_MAX_MUTATE_FRACTION of all rows AND at least the absolute floor,
    DISCARD everything and return the input unchanged.
    """
    audit: List[str] = []
    hidden: List[Dict] = []
    if not decisions:
        return sections, hidden, audit

    by_id: Dict[str, Dict] = {}
    for d in decisions:
        by_id.setdefault(d['item_id'], d)  # first decision per id wins

    def _canon(dec: str) -> str:
        return _LEGACY_DECISION_MAP.get(dec, dec)

    # ---- CIRCUIT BREAKER (counts hide + reattribute + merge combined) ----
    total = sum(len(v) for v in sections.values())
    would_mutate = 0
    for items in sections.values():
        for it in items:
            d = by_id.get(qc_item_id(it))
            if d and _canon(d['decision']) in _MUTATE_DECISIONS:
                would_mutate += 1
    if (would_mutate >= EDITOR_MIN_MUTATE_FOR_BREAKER and total
            and (would_mutate / total) > EDITOR_MAX_MUTATE_FRACTION):
        audit.append(
            f"CIRCUIT BREAKER: editor tried to mutate {would_mutate}/{total} rows "
            f"(> {int(EDITOR_MAX_MUTATE_FRACTION*100)}%); discarding ALL decisions.")
        return sections, hidden, audit

    new_sections: Dict[str, List[Dict]] = {}
    for name, items in sections.items():
        kept: List[Dict] = []
        for it in items:
            d = by_id.get(qc_item_id(it))
            if not d:
                kept.append(it)
                continue
            dec = _canon(d['decision'])
            is_action = 'task' in it or bool(it.get('_action_id')) or bool(it.get('deadline'))

            if dec == 'keep':
                kept.append(it)
                continue

            if dec == 'reattribute':
                tgt = _valid_reattribute_target(
                    d.get('target_child') or '', roster_first_names)
                if tgt is None:
                    audit.append(f"reattribute REJECTED (non-roster target "
                                 f"{d.get('target_child')!r}) id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if apply_mode:
                    it = dict(it)
                    # Blank target -> clear attribution; else set the kid/Family.
                    it['child'] = tgt
                    if 'child_name' in it or tgt:
                        it['child_name'] = tgt
                audit.append(f"reattribute: {qc_item_id(it)} -> "
                             f"{tgt or '(blank)'} ({(d.get('reason') or '')[:50]})")
                kept.append(it)
                continue

            if dec == 'edit_description':
                stripped = d.get('stripped_text')
                cur = it.get('description') or ''
                if not isinstance(stripped, str) or not stripped.strip() \
                        or stripped not in cur:
                    audit.append(f"edit_description REJECTED (not a verbatim "
                                 f"substring) id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if apply_mode:
                    it = dict(it)
                    it['description'] = stripped
                audit.append(f"edit_description: {qc_item_id(it)} "
                             f"({len(cur)}->{len(stripped)} chars)")
                kept.append(it)
                continue

            if dec == 'hide':
                reason_class = re.sub(r'[^a-z0-9_]+', '_',
                                      (d.get('reason_class') or 'quality').strip().lower()
                                      )[:40] or 'quality'
                # ---- FLOORS: both run BEFORE the hide (unconditional here). ----
                if _named_kid_floor_blocks(it, children):
                    audit.append(f"hide FLOOR-BLOCKED (named kid) -> keep "
                                 f"id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if _fulfill_floor_blocks(it, kid_names):
                    audit.append(f"hide FLOOR-BLOCKED (fulfill) -> keep "
                                 f"id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if not apply_mode:
                    audit.append(f"hide (shadow): {qc_item_id(it)} "
                                 f"[editor:{reason_class}]")
                    kept.append(it)   # shadow keeps everything
                    continue
                # APPLY: recoverable DB hide. mark_*_hidden's own SQL refuses a
                # row the user already un-hid (user_unhidden_at IS NOT NULL) — so
                # the prior-un-hide veto is enforced at the source.
                pid = _db_row_id(it, is_action)
                did_hide = False
                if db is not None and user_id and pid:
                    try:
                        did_hide = bool(
                            db.mark_action_hidden(user_id, pid, f'editor:{reason_class}')
                            if is_action else
                            db.mark_event_hidden(user_id, pid, f'editor:{reason_class}'))
                    except Exception as _mh:
                        audit.append(f"hide DB-failed -> keep id={qc_item_id(it)}: {_mh}")
                        kept.append(it)
                        continue
                if did_hide:
                    rec = dict(it)
                    rec['_filter_reason'] = f'editor:{reason_class}'
                    hidden.append(rec)
                    audit.append(f"hide: {qc_item_id(it)} [editor:{reason_class}] "
                                 f"({(d.get('reason') or '')[:50]})")
                else:
                    # No id, no DB, or the user already recovered it -> keep.
                    audit.append(f"hide skipped (no-id / user-recovered) -> keep "
                                 f"id={qc_item_id(it)}")
                    kept.append(it)
                continue

            if dec == 'merge_into':
                # A confirmed duplicate. Floors still apply (a merge is a hide of
                # the redundant copy — never silently drop a named-kid/fulfill
                # row even as a "duplicate").
                if _named_kid_floor_blocks(it, children):
                    audit.append(f"merge_into FLOOR-BLOCKED (named kid) -> keep "
                                 f"id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if _fulfill_floor_blocks(it, kid_names):
                    audit.append(f"merge_into FLOOR-BLOCKED (fulfill) -> keep "
                                 f"id={qc_item_id(it)}")
                    kept.append(it)
                    continue
                if not apply_mode:
                    audit.append(f"merge_into (shadow): {qc_item_id(it)}")
                    kept.append(it)
                    continue
                pid = _db_row_id(it, is_action)
                did_hide = False
                if db is not None and user_id and pid:
                    try:
                        did_hide = bool(
                            db.mark_action_hidden(user_id, pid, 'editor:duplicate')
                            if is_action else
                            db.mark_event_hidden(user_id, pid, 'editor:duplicate'))
                    except Exception as _mh:
                        audit.append(f"merge_into DB-failed -> keep id={qc_item_id(it)}: {_mh}")
                        kept.append(it)
                        continue
                if did_hide:
                    rec = dict(it)
                    rec['_filter_reason'] = 'editor:duplicate'
                    hidden.append(rec)
                    audit.append(f"merge_into: {qc_item_id(it)} "
                                 f"({(d.get('reason') or '')[:50]})")
                else:
                    audit.append(f"merge_into skipped (no-id / user-recovered) "
                                 f"-> keep id={qc_item_id(it)}")
                    kept.append(it)
                continue

            kept.append(it)
        new_sections[name] = kept
    return new_sections, hidden, audit


# ---------------------------------------------------------------------------
# Prompt building.
# ---------------------------------------------------------------------------
def _fmt_roster(kids: List[Dict[str, Any]]) -> str:
    """Format the judge's roster context (name/grade/school/camp)."""
    if not kids:
        return "(no kids registered)"
    out = []
    for k in kids:
        camp = (k.get('camp') or '').strip()
        camp_s = f"; camp: {camp}" if camp else ''
        out.append(f"  - {k.get('name')} (grade {k.get('grade') or '?'}, "
                   f"{k.get('school') or '?'}{camp_s})")
    return '\n'.join(out)


def _fmt_sections(sections: Dict[str, List[Dict]]) -> str:
    out = []
    for name, items in sections.items():
        if not items:
            continue
        out.append(f"\n{name.upper()}:")
        for it in items[:30]:
            t = (it.get('title') or it.get('task') or '(untitled)')[:90]
            dt = (it.get('date') or it.get('start_time') or it.get('deadline') or '(no date)')[:10]
            kid = it.get('child') or it.get('child_name') or 'Family'
            snd = (it.get('source_sender') or '')[:40]
            desc = (it.get('description') or '')[:160]
            out.append(f"  id={qc_item_id(it)} | {t} | {dt} | {kid} | from={snd}"
                       + (f"\n      desc: {desc}" if desc else ''))
    return '\n'.join(out) or "(no items)"


def _fmt_surfaces(surfaces: Dict[str, str]) -> str:
    if not surfaces:
        return "(surfaces not composed yet)"
    out = []
    for name in ('subject', 'preheader', 'opener', 'hero'):
        v = (surfaces.get(name) or '').strip()
        if v:
            out.append(f"  {name}: {v[:200]}")
    return '\n'.join(out) or "(no surfaces)"


def build_prompt(now_str: str, timezone: str, kids: List[Dict],
                 sections: Dict, surfaces: Dict[str, str],
                 dismissed_titles: List[str]) -> str:
    """The digest-editor prompt. Roster = the judge's identical kids context.
    Rubric lenses = the daily spot-check's cross-row checks, restated for a
    write pass. Includes the judge non-conflict rule VERBATIM."""
    dismissed = ', '.join((dismissed_titles or [])[:50]) or '(none)'
    return f"""You are the copy-editor for a busy parent's daily school/activity digest.
The digest below was ALREADY assembled by deterministic rules and ALREADY passed
a relevance judge. Your job is a final cross-row edit — catch the few things the
rules and the judge structurally can't — and return STRUCTURED decisions. Be
conservative: when unsure, keep.

JUDGE NON-CONFLICT RULE (read this literally): an item the judge showed is
presumed correct on relevance. Only flag duplicates, sibling-inconsistent
attribution, privacy leaks, or surface untruths; never re-litigate keep/drop.

LOCAL TIME NOW: {now_str} ({timezone})

FAMILY ROSTER (attribution must use one of these names, or "family", or blank):
{_fmt_roster(kids)}

ALREADY-DISMISSED (never resurface these topics):
{dismissed}

COMPOSED SURFACES (the subject/preheader/opener/hero the reader will see):
{_fmt_surfaces(surfaces)}

DIGEST ROWS (each has a stable id=):
{_fmt_sections(sections)}

CROSS-ROW LENSES (what to look for):
1. SIBLING-ATTRIBUTION CONSISTENCY: the same event tagged to different kids
   across rows, or a clearly one-kid item labelled "Family" (or vice-versa). Use
   reattribute with a roster name / "family" / blank. NEVER invent a name.
2. ADULT / STAFF CONTENT: a row that is really for adults/staff (a faculty
   meeting, a parent-only gala with no child hook, an alumni event) surfaced as
   a kid item -> hide (reason_class "adult_content").
3. PRIVACY LEAKS: a private individual's personal email, phone number, or Venmo
   handle shown in a row -> hide (reason_class "privacy_leak"). (School/office
   contact lines are fine; this is about a private person's details.)
4. DUPLICATE ROWS across bins: the SAME real thing appearing twice (same kid or
   both Family, within ~1 day, sharing >=2 distinctive words). merge_into the
   clearer row's id. Do NOT merge two different kids' same activity, or separate
   events an announcement merely lists together.
5. SURFACE-vs-BODY TRUTH: a surface (subject/preheader/opener/hero) that says
   something the body does not support — a temporal word ("this week", "today",
   "tomorrow") that no shown row backs, a named item that isn't in the body, or a
   count that doesn't match. Flag the surface (see SURFACE DECISIONS).
6. TASTE — host-planning noise: a row description carrying party-HOST planning
   detail a GUEST doesn't need (expected guest counts, catering headcounts,
   "we're expecting ~20 kids", RSVP tallies). Use edit_description to strip ONLY
   that clause — your stripped_text MUST be an exact substring of the current
   description (you are DELETING text, never rewriting).

ROW DECISIONS (one per row id):
  keep
  hide            reason_class: adult_content | privacy_leak | duplicate | quality
  reattribute     target_child: a roster first name, or "family", or "" (blank)
  merge_into      merge_into_id: the id of the surviving row
  edit_description stripped_text: the FULL new description, which MUST be a
                  verbatim substring of the current one (deletion only)

SURFACE DECISIONS (only if a surface violates lens 5):
  subject:   "ok" or "rewrite_fallback"   (fallback = a safe generic subject)
  opener:    "ok" or "rewrite_fallback"   (fallback = a safe generic greeting)
  preheader: "ok" or "replace"            (replace = removed entirely)
  You do NOT write replacement copy for any surface — you only choose the verdict.

OUTPUT: ONLY a raw JSON object (no prose, no markdown fence):
{{"rows":[{{"item_id":"<id>","decision":"keep|hide|reattribute|merge_into|edit_description","reason":"<concise factual>","reason_class":"<hide only>","target_child":"<reattribute only>","merge_into_id":"<merge_into only>","stripped_text":"<edit_description only>","grounding":"<source>"}}],"surfaces":{{"subject":"ok|rewrite_fallback","opener":"ok|rewrite_fallback","preheader":"ok|replace"}}}}"""


def ai_editor_review(now, timezone: str, kids: List[Dict], sections: Dict,
                     surfaces: Dict[str, str],
                     dismissed_titles: List[str]) -> Tuple[List[Dict], Dict[str, str]]:
    """One Sonnet pass -> (row_decisions, surface_verdicts). Fail-open: ([], {})
    on any error or missing key. Caller decides shadow vs apply."""
    if not os.environ.get('ANTHROPIC_API_KEY'):
        return [], {}
    try:
        import anthropic
        now_str = now.strftime('%A %Y-%m-%d %H:%M') if hasattr(now, 'strftime') else str(now)
        prompt = build_prompt(now_str, timezone, kids, sections, surfaces,
                              dismissed_titles or [])
        client = anthropic.Anthropic(timeout=60)   # bounded; daemon thread
        resp = client.messages.create(
            model=EDITOR_MODEL, max_tokens=2048, temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = ''.join(getattr(b, 'text', '') for b in resp.content)
        rows, surface_verdicts = parse_editor_response(text)
        print(f"[editor] {len(rows)} row decisions, "
              f"{len(surface_verdicts)} surface verdicts for {timezone} digest "
              f"({sum(len(v) for v in sections.values())} rows)")
        return rows, surface_verdicts
    except Exception as e:
        print(f"[editor] review failed (no-op): {e}")
        return [], {}


# ---- Legacy entry point (kept for any in-flight caller/test). Delegates to the
# new review but returns ONLY the row decisions in the old shape. ----
def ai_quality_review(now, timezone: str, family: Dict, sections: Dict,
                      source_emails: List[Dict], dismissed_titles: List[str]) -> List[Dict]:
    """DEPRECATED shim. The editor's real entry is ai_editor_review. This returns
    row decisions only, and only runs when the editor is active in any mode."""
    if not editor_active():
        return []
    kids = (family or {}).get('kids') or []
    rows, _surfaces = ai_editor_review(now, timezone, kids, sections, {},
                                       dismissed_titles or [])
    return rows
