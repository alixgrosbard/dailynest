"""AI quality-check pass for the digest (the "does this make sense?" reviewer).

Runs AFTER the deterministic pipeline assembles the sections, BEFORE render.
One holistic Opus call reviews the assembled digest + family context and returns
per-item DECISIONS — keep / drop_vague / merge_into / re_attribute /
demote_to_hidden. The decisions are applied by `apply_qc_decisions`, which is a
PURE, TESTABLE function with a hard safety circuit-breaker.

Design (from the 2026-06-03 AI-quality-check design panel): holistic reasoning
(mirrors main.generate_holistic_briefing), reversible decisions only (NEVER a
hard delete — drop/demote move an item to a recoverable hidden list), grounded
(every decision cites a source), gated (env flag + a small allowlist), fail-open
(any error → no decisions → digest renders exactly as the deterministic pipeline
produced it).

Rollout: ships with QC_QUALITY_CHECK_ENABLED OFF. Flip it on in Render to
activate, gated to QC_ALLOWLIST. The deterministic pipeline is untouched when
the check is off OR returns nothing OR errors.
"""
import hashlib
import json
import os
import re
from typing import Any, Dict, List, Optional, Tuple

# Opus = best caliber, for holistic synthesis (per founder). briefing_generator
# uses Opus for the same class of task. Overridable via env for cost control.
QC_MODEL = os.environ.get('QC_MODEL', 'claude-opus-4-7')

# Known-bad accounts the quality check is gated to first. Extend as we widen.
# (Laura / Anne emails to be added once known.)
QC_ALLOWLIST = frozenset({
    'alixgrosbard@gmail.com',
    'samanthasrappaport@gmail.com',
    'meg.murphy07@gmail.com',
})

# A QC response that would remove MORE than this fraction of the rendered items
# AND at least QC_MIN_REMOVE_FOR_BREAKER of them is treated as a malfunction and
# DISCARDED wholesale (circuit breaker). A real review touches a handful; nuking
# half a big digest is a bad response. The absolute floor lets a small digest
# legitimately drop 1-3 vague items without tripping the breaker.
QC_MAX_REMOVE_FRACTION = 0.40
QC_MIN_REMOVE_FOR_BREAKER = 4

_VALID_DECISIONS = {
    'keep', 'drop_vague', 'merge_into', 're_attribute', 'demote_to_hidden', 'unhide',
}
# Decisions that REMOVE an item from its section. drop_vague/demote move it to a
# recoverable hidden list; merge_into drops a confirmed duplicate.
_REMOVE_DECISIONS = {'drop_vague', 'demote_to_hidden', 'merge_into'}
_GENERIC = {'family', 'unknown', 'both', ''}


def qc_enabled() -> bool:
    """Read at call time so a Render env flip takes effect on the next digest."""
    return (os.environ.get('QC_QUALITY_CHECK_ENABLED', '') or '').strip().lower() \
        in ('1', 'true', 'yes', 'on')


def qc_user_allowed(email: Optional[str]) -> bool:
    return (email or '').lower().strip() in QC_ALLOWLIST


def qc_item_id(item: Dict[str, Any]) -> str:
    """Stable id for matching a decision back to its item: hash of normalized
    title + date + kid. Used both when building the prompt and when applying."""
    title = (item.get('title') or item.get('task') or item.get('item')
             or item.get('change') or '').strip().lower()
    title = re.sub(r'\s+', ' ', re.sub(r'[^a-z0-9 ]', ' ', title)).strip()
    date = (item.get('date') or item.get('start_time') or item.get('deadline') or '')[:10]
    kid = (item.get('child') or item.get('child_name') or 'family').strip().lower()
    # Include the source email so two genuinely-different same-day items that
    # share a title for one kid (a cafeteria "Pizza Lunch" + a PTA "Pizza Lunch"
    # fundraiser) get DISTINCT ids — otherwise a single QC decision dropped BOTH
    # (audit #29).
    src = (item.get('source_email_id') or item.get('gmail_id') or '').strip()
    return hashlib.sha1(f"{title}|{date}|{kid}|{src}".encode('utf-8')).hexdigest()[:16]


def parse_decisions(text: str) -> List[Dict[str, Any]]:
    """Robustly parse the model's decision array. Tolerates ```json fences and
    leading/trailing prose. Returns [] on any failure (fail-open)."""
    if not text:
        return []
    s = text.strip()
    # Strip a ```json ... ``` fence if present.
    m = re.search(r'```(?:json)?\s*(.*?)```', s, re.DOTALL)
    if m:
        s = m.group(1).strip()
    # Otherwise grab the first [...] array.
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


def apply_qc_decisions(
    sections: Dict[str, List[Dict]],
    decisions: List[Dict[str, Any]],
) -> Tuple[Dict[str, List[Dict]], List[Dict], List[str]]:
    """Apply QC decisions to the section lists. PURE + safe.

    Returns (new_sections, hidden_items, audit_log).
      - keep / unknown id        -> item stays in place (DEFAULT — safe).
      - re_attribute             -> item['child'] (+ child_name) set to target; stays.
      - drop_vague / demote      -> item REMOVED from its section, appended to
                                    hidden_items with _filter_reason='qc_<decision>'
                                    (recoverable in the footer — never deleted).
      - merge_into               -> item removed (it's a confirmed duplicate of the
                                    survivor); logged.
    SAFETY CIRCUIT BREAKER: if the decisions would remove more than
    QC_MAX_REMOVE_FRACTION of all items, DISCARD everything and return the input
    unchanged — a runaway response can never gut the digest.
    """
    audit: List[str] = []
    hidden: List[Dict] = []
    if not decisions:
        return sections, hidden, audit

    by_id = {}
    for d in decisions:
        by_id.setdefault(d['item_id'], d)  # first decision per id wins

    total = sum(len(v) for v in sections.values())
    would_remove = 0
    for items in sections.values():
        for it in items:
            d = by_id.get(qc_item_id(it))
            if d and d['decision'] in _REMOVE_DECISIONS:
                would_remove += 1
    if (would_remove >= QC_MIN_REMOVE_FOR_BREAKER and total
            and (would_remove / total) > QC_MAX_REMOVE_FRACTION):
        audit.append(
            f"CIRCUIT BREAKER: QC tried to remove {would_remove}/{total} items "
            f"(> {int(QC_MAX_REMOVE_FRACTION*100)}%); discarding ALL QC decisions.")
        return sections, hidden, audit

    new_sections: Dict[str, List[Dict]] = {}
    for name, items in sections.items():
        kept: List[Dict] = []
        for it in items:
            d = by_id.get(qc_item_id(it))
            if not d or d['decision'] in ('keep', 'unhide'):
                kept.append(it)
                continue
            dec = d['decision']
            if dec == 're_attribute':
                tgt = (d.get('target_child') or '').strip()
                if tgt:
                    it = dict(it)
                    it['child'] = tgt
                    if 'child_name' in it:
                        it['child_name'] = tgt
                    audit.append(f"re_attribute: {qc_item_id(it)} -> {tgt} ({d.get('reason','')[:60]})")
                kept.append(it)
            elif dec in _REMOVE_DECISIONS:
                rec = dict(it)
                rec['_filter_reason'] = f'qc_{dec}'
                # ALWAYS route to the recoverable footer — even a merge. A wrong
                # merge of two distinct items must never vanish with no way back
                # (audit #28).
                hidden.append(rec)
                audit.append(f"{dec}: {qc_item_id(it)} ({d.get('reason','')[:60]})")
            else:
                kept.append(it)
        new_sections[name] = kept
    return new_sections, hidden, audit


def _fmt_family(family: Dict[str, Any]) -> str:
    kids = family.get('kids') or []
    if not kids:
        return "(no kids registered)"
    out = []
    for k in kids:
        acts = ', '.join(k.get('activities') or []) or '—'
        out.append(f"  - {k.get('name')} (grade {k.get('grade','?')}, {k.get('school','?')}; activities: {acts})")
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
            out.append(f"  id={qc_item_id(it)} | {t} | {dt} | {kid} | from={snd}")
    return '\n'.join(out) or "(no items)"


def _fmt_emails(emails: List[Dict[str, str]]) -> str:
    if not emails:
        return "(no source emails)"
    out = []
    for e in emails[:10]:
        out.append(
            f"FROM: {(e.get('from') or '?')[:60]}\n"
            f"SUBJECT: {(e.get('subject') or '?')[:90]}\n"
            f"BODY: {(e.get('body') or '')[:300]}\n---")
    return '\n'.join(out)


def build_prompt(now_str: str, timezone: str, family: Dict, sections: Dict,
                 source_emails: List[Dict], dismissed_titles: List[str]) -> str:
    dismissed = ', '.join((dismissed_titles or [])[:50]) or '(none)'
    return f"""You are the quality reviewer for a busy parent's daily school/activity digest.
The digest below was already assembled by deterministic rules. Your job: catch what those rules miss — DUPLICATES, VAGUE items, MIS-ATTRIBUTION, and items that are WRONGLY HIDDEN — and return a decision for each item. Be conservative: when unsure, KEEP.

LOCAL TIME NOW: {now_str} ({timezone})

FAMILY:
{_fmt_family(family)}

ALREADY-DISMISSED (never resurface these topics):
{dismissed}

SOURCE EMAILS (ground every decision in one of these):
{_fmt_emails(source_emails)}

DIGEST ITEMS (each has a stable id=):
{_fmt_sections(sections)}

RULES:
1. DEDUP (merge_into): two items are the SAME real thing when same kid (or both Family) + within ~1 day + share >=2 distinctive content words. Mark the redundant one merge_into the clearer one. ALSO merge a STALE pre-reschedule copy: if one item explicitly says it was rescheduled / moved to a new time and another item is the SAME activity at the OLD time, merge the stale old-time one into the rescheduled one -- even if their attribution differs (a reschedule often re-tags the kid). But do NOT merge two different children's same activity (Lucie's vs Jack's haircut), events that merely share a word, or separate events a single announcement just lists together.
2. VAGUE (drop_vague): a fragment with no concrete date, no specific actionable content, or a generic placeholder ("First week", "Term 2 starts", "Full season", "Cupcake pickup"). EXCEPTION: if a source email gives the concrete detail, KEEP it.
3. ATTRIBUTION (re_attribute): an ALL-SCHOOL / community event (principals coffee, all-school dinner, community talk) tagged to specific kids should be re_attribute to "Family". A division event (Middle/Upper School) belongs to the kid in that division. A grade event belongs to the kid in that grade.
4. WRONGLY HIDDEN: a school closure / no-classes / all-division logistics item is ALWAYS important — never vague, never drop.
5. NEVER drop a concrete, dated, kid-relevant item. When unsure, keep.

OUTPUT: ONLY a raw JSON array (no prose, no markdown fence). One object per item:
{{"item_id":"<id>","decision":"keep|drop_vague|merge_into|re_attribute|demote_to_hidden","reason":"<concise factual>","target_child":"<Family or kid, re_attribute only>","merge_into_index":null,"grounding":"<source email subject/from, or dismissed title>"}}"""


def ai_quality_review(now, timezone: str, family: Dict, sections: Dict,
                      source_emails: List[Dict], dismissed_titles: List[str]) -> List[Dict]:
    """One holistic Opus pass → list of decisions. Fail-open: [] on any error,
    no key, or when the feature flag is off."""
    if not qc_enabled():
        return []
    if not os.environ.get('ANTHROPIC_API_KEY'):
        return []
    try:
        import anthropic
        now_str = now.strftime('%A %Y-%m-%d %H:%M') if hasattr(now, 'strftime') else str(now)
        prompt = build_prompt(now_str, timezone, family, sections, source_emails, dismissed_titles or [])
        client = anthropic.Anthropic(timeout=60)   # bounded; daemon thread, won't 502
        resp = client.messages.create(
            model=QC_MODEL, max_tokens=2048, temperature=0,
            messages=[{'role': 'user', 'content': prompt}],
        )
        text = ''.join(getattr(b, 'text', '') for b in resp.content)
        decisions = parse_decisions(text)
        print(f"[QC] {len(decisions)} decisions for {timezone} digest "
              f"({sum(len(v) for v in sections.values())} items)")
        return decisions
    except Exception as e:
        print(f"[QC] review failed (no-op): {e}")
        return []
