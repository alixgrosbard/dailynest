"""Last writer of a kid pill: unique breadcrumbs, unlabeled if unknown.

Most school mail never says the child's name. It says a grade, a division,
or a program we already know is theirs. This module is the ONE persist-time
door for that puzzle:

  1. The item's own headline names 2+ registered kids
     -> those kids. A sibling who is NOT in the headline is replaced,
     never kept. (Meg: "Register Charlie and/or Louie" labelled Eddie.)
  2. The item + subject name a grade band that fits exactly one registered
     kid -> that kid. Several grades that still point at one child (the
     Google picnic: "Pre-K and Kindergarten families") count. Two kids in
     the band -> leave unlabeled.
  3. Otherwise do not guess from THIS email. Shared school domain is
     not a unique clue.
  4. Teacher memory (below this-email clues): a prior QUOTE from this
     same full sender address — salutation / class / grade only, never
     a kid_name vote. One clean email is enough. Two kids ever quoted
     by this address → blank. Expires August 1 of last year, or when
     the roster grade no longer matches the quote.
  5. Two kids fit, or none do → blank. A promoter-guessed sibling is
     replaced with unlabeled. A parser-asserted genuine Family stays.

Not a new scanner tier. Reuses attribution_rules name + grade helpers.
Does not read sender domain. Does not call the sender-binding aggregator.

Flag CLUE_ATTRIBUTION_ENABLED, default OFF, read at call time.
OFF = this module is never invoked (byte-identical).
Sunset: retire once ON two clean weeks on Meg + Becky with no rise in
unlabeled real-kid rows, then this is the only persist-time kid writer
and TITLE_ROSTER_CONTRADICTION can fold into it.
"""
from __future__ import annotations

from user_config import env_flag


def enabled() -> bool:
    return env_flag('CLUE_ATTRIBUTION_ENABLED', default_on=False)


def _field(it: dict) -> str:
    if 'child' in it and 'child_name' not in it:
        return 'child'
    return 'child_name'


def _headline(it: dict) -> str:
    return str(it.get('title') or it.get('task') or it.get('change')
               or it.get('item') or '')


def _clue_blob(it: dict) -> str:
    return ' '.join([
        _headline(it),
        str(it.get('description') or ''),
        str(it.get('source_subject') or ''),
    ])


def door_kid_is_blank(item) -> bool:
    """True when the door stamped this row as unlabeled.

    Shared by persist, render, enrollment fill, and SMS so a later writer
    cannot treat a door-blank as Family or fill a guessed sibling.
    """
    if not isinstance(item, dict):
        return False
    src = (item.get('door_kid_source') or '').strip().lower()
    if src == 'blank':
        return True
    return (item.get('_routing_source') or '') == 'clue_blank'


def _set_kid(it: dict, new_label: str, source: str) -> None:
    it['child'] = new_label
    it['child_name'] = new_label
    it['_routing_source'] = source
    # Digest-row provenance. Do NOT write kid_resolution_source — that
    # name belongs to kid_profiles.last_resolution_source.
    it['door_kid_source'] = 'blank' if source in ('blank', 'clue_blank') else source


def _blank_kid(it: dict) -> None:
    _set_kid(it, '', 'blank')


def _genuine_family(it: dict, cur_l: str) -> bool:
    """Parser-asserted whole-household Family/Both. Do not clobber.

    Catch-all Family (model said Unknown or a kid, then a later writer
    wrote Family) is not genuine and gets blanked. Missing provenance
    fail-opens to keep Family so we do not erase a real household claim.
    """
    if cur_l not in ('family', 'both'):
        return False
    raw = (it.get('_child_model_raw') or '').strip().lower()
    if raw in ('family', 'both'):
        return True
    if raw == '':
        return True
    return False


def _roster_join(names, first_names) -> str:
    wanted = {n.lower().split()[0] for n in names}
    ordered = [disp for low, disp in first_names if low in wanted]
    return ','.join(ordered)


def unique_kid_from_grade_band(blob: str, children) -> str | None:
    """One registered kid whose stored grade sits in the grades the text names.

    Several named grades still resolve if they only cover one child
    (Pre-K + Kindergarten -> Lucie, not Jack in 1st). Two kids in the
    band -> None. Pure; never raises."""
    try:
        from attribution_rules import _email_grade_ranks
        from grade_utils import kid_grade_rank
    except Exception:
        return None
    ranks = _email_grade_ranks(blob)
    if not ranks:
        return None
    matches = []
    for c in children or []:
        if not isinstance(c, dict):
            continue
        n = (c.get('name') or '').strip()
        if not n:
            continue
        raw = c.get('current_grade')
        if raw in (None, ''):
            raw = c.get('grade')
        r = kid_grade_rank(raw)
        if not isinstance(r, int):
            continue
        # Current stored grade must sit in the named band. Do not also
        # match "next grade" (a 3rd grader is not a 4th-grade email).
        if r in ranks:
            matches.append(n)
    matches = list(dict.fromkeys(matches))
    if len(matches) == 1:
        return matches[0]
    return None


_SENDER_QUOTE_KINDS = frozenset({'salutation', 'grade', 'class_id'})


def _as_date(val):
    if val is None or val == '':
        return None
    try:
        from datetime import date, datetime
        if isinstance(val, datetime):
            return val.date()
        if isinstance(val, date):
            return val
        s = str(val).strip()[:10]
        return date.fromisoformat(s)
    except Exception:
        return None


def _quote_still_fits(quote: dict, children) -> bool:
    """A stored quote dies when the roster grade moved off it."""
    kind = (quote.get('kind') or quote.get('signal_kind') or '').strip()
    value = (quote.get('value') or quote.get('signal_value') or '').strip()
    kid = (quote.get('kid_match') or '').strip()
    if not kid or not value:
        return False
    kid_l = kid.lower().split()[0]
    on_roster = False
    for c in children or []:
        if not isinstance(c, dict):
            continue
        n = (c.get('name') or '').strip()
        if n and n.lower().split()[0] == kid_l:
            on_roster = True
            if kind == 'class_id':
                cid = str(c.get('class_identifier') or '').strip().lower()
                return bool(cid) and cid == value.lower()
            break
    if not on_roster:
        return False
    if kind in ('salutation', 'grade'):
        resolved = unique_kid_from_grade_band(value, children)
        if not resolved:
            return False
        return resolved.lower().split()[0] == kid_l
    return kind == 'class_id'


def unique_kid_from_sender_quotes(quotes, children, today=None) -> str | None:
    """One roster kid from prior QUOTES of this exact sender address.

    Votes (kid_name) do not count. Two kids quoted → None. Expired or
    grade-drifted quotes are skipped. Pure; never raises."""
    try:
        from attribution_signals import sender_memory_cutoff
        cutoff = sender_memory_cutoff(today)
    except Exception:
        return None
    hits = []
    for q in quotes or []:
        if not isinstance(q, dict):
            continue
        kind = (q.get('kind') or q.get('signal_kind') or '').strip()
        if kind not in _SENDER_QUOTE_KINDS:
            continue
        created = _as_date(q.get('created_at'))
        if created is not None and created < cutoff:
            continue
        kid = (q.get('kid_match') or '').strip()
        if not kid:
            continue
        kid_l = kid.lower().split()[0]
        on_roster = any(
            isinstance(c, dict)
            and (c.get('name') or '').strip().lower().split()[:1] == [kid_l]
            for c in (children or [])
        )
        if not on_roster:
            continue
        hits.append((kid, q))
    names = list(dict.fromkeys(k for k, _ in hits))
    if len(names) != 1:
        return None
    try:
        if not any(_quote_still_fits(q, children) for _, q in hits):
            return None
    except Exception:
        return None
    return names[0]


def apply_to_item(it: dict, children, first_names=None,
                  sender_quotes=None) -> str | None:
    """Mutate one item: unique clue wins, else blank (not Family).

    Returns the routing source on a change, else None. Never manufactures
    a name from a shared school domain. Fail-open."""
    if not isinstance(it, dict):
        return None
    if it.get('_recovered_from') == 'party_invite':
        return None
    try:
        from attribution_rules import (
            _registered_first_names, _registered_names_in_text,
        )
    except Exception:
        return None
    if first_names is None:
        first_names = _registered_first_names(children)
    if not first_names:
        return None
    registered = {low for low, _ in first_names}
    headline = _headline(it)
    if not headline.strip():
        return None
    named = _registered_names_in_text(headline, first_names)
    field = _field(it)
    cur = (it.get(field) or it.get('child') or it.get('child_name') or '').strip()
    cur_l = cur.lower()

    if len(named) >= 2:
        new_label = _roster_join(named, first_names)
        if not new_label or new_label == cur:
            return None
        named_lows = {n.lower().split()[0] for n in named}
        cur_first = cur_l.split(',')[0].split()[0] if cur_l else ''
        # Generic / blank: the headline IS the clue, fill.
        # Wrong sibling (not in the named set): replace, never keep.
        # Subset (Lyla on "Bodie and Lyla"): expand to the named set.
        if cur_l in ('', 'family', 'unknown', 'both', 'none'):
            _set_kid(it, new_label, 'clue_title_names')
            return 'clue_title_names'
        if cur_first in registered and cur_first not in named_lows:
            _set_kid(it, new_label, 'clue_title_contradiction')
            return 'clue_title_contradiction'
        if cur_first in named_lows and new_label != cur:
            _set_kid(it, new_label, 'clue_title_names')
            return 'clue_title_names'
        return None

    if named:
        # One registered name in the headline belongs to title-kid
        # override. Grade-band must not steal "Charlie's soccer" onto
        # a Kindergarten sibling because the body said "K families".
        return None

    # No headline names. Unique grade band in this item + subject.
    kid = unique_kid_from_grade_band(_clue_blob(it), children)
    source = 'clue_grade'
    if not kid:
        kid = unique_kid_from_sender_quotes(sender_quotes, children)
        source = 'clue_sender_memory'
    if not kid:
        # No unique clue. Blank a stuck sibling / Unknown / catch-all
        # Family. Keep a parser-asserted genuine Family.
        if _genuine_family(it, cur_l):
            return None
        already = (
            (it.get('door_kid_source') or '').strip().lower() == 'blank'
            and not (it.get('child') or it.get('child_name') or '').strip()
        )
        if already:
            return None
        _blank_kid(it)
        return 'blank'
    if cur_l in ('', 'family', 'unknown', 'both', 'none'):
        _set_kid(it, kid, source)
        return source
    if cur_l.split(',')[0].split()[0] in registered and cur_l != kid.lower():
        _set_kid(it, kid, source)
        return source
    return None


def apply_to_parsed(parsed_data, children, quotes_by_address=None) -> int:
    """Run the last-writer over events + actions + schedule + bring-items."""
    try:
        from attribution_rules import _registered_first_names
        from attribution_signals import extract_sender_address
        first_names = _registered_first_names(children)
        changed = 0
        if not isinstance(parsed_data, dict):
            return 0
        by_addr = quotes_by_address or {}
        for key in ('events', 'action_items', 'schedule_changes', 'items_to_bring'):
            for it in (parsed_data.get(key) or []):
                if not isinstance(it, dict):
                    continue
                addr = extract_sender_address(
                    it.get('source_sender') or it.get('sender') or '')
                quotes = by_addr.get(addr) if addr else None
                if apply_to_item(it, children, first_names=first_names,
                                 sender_quotes=quotes):
                    changed += 1
        return changed
    except Exception as e:  # noqa: BLE001 — fail-open
        print(f"[clue-attribution] apply skipped (non-fatal): {e}")
        return 0


# --- retro catalog hide (Meg / Becky drawers only; not a fleet filter) -----

_CLEANUP_EMAILS = frozenset({
    'meg.murphy07@gmail.com',
    'beckykatzdavis@gmail.com',
})


def catalog_hide_reason(email: str, title: str, child_name: str = '') -> str | None:
    """If this stored row should be Hidden recoverably, return the reason.

    Tight strings from the 2026-08-13 Resend read. Not a scanner tier."""
    addr = (email or '').strip().lower()
    t = (title or '')
    tl = t.lower()
    kid = (child_name or '').strip().lower()
    if addr == 'meg.murphy07@gmail.com':
        if 'nory' in tl:
            return 'family_noise'
        if 'explorers' in tl and ('week' in tl or 'inventors' in tl or 'masters' in tl):
            return 'family_noise'
        if 'inventors week' in tl:
            return 'family_noise'
        if 'summer at ecfs' in tl and 'survey' in tl:
            return 'family_noise'
        if 'raebo' in tl:
            return 'family_noise'
        if 'skerritt' in tl:
            return 'adult_civic'
        if 'park side' in tl:
            return 'family_noise'
        if 'washington post' in tl:
            return 'family_noise'
    if addr == 'beckykatzdavis@gmail.com':
        if 'morgan stanley' in tl and 'webinar' in tl:
            return 'family_noise'
        if 'atp camp' in tl and ('6/24' in tl or 'session 1' in tl or 'select atp' in tl):
            return 'family_noise'
        if "yael" in tl and '40th' in tl:
            return 'family_noise'
        if 'gyfl' in tl and kid.split(',')[0].strip().startswith('millie'):
            return 'unlabel'  # real sport, wrong pill; not a hide
    return None
