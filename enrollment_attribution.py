"""Program/venue/division/grade -> kid attribution from STORED enrollment.

THE CLASS (diagnosed 2026-07-29 from DELIVERED digest bytes, not the sim):
a row that names a specific PROGRAM, VENUE, DIVISION or GRADE renders 'Family'
or with NO pill, even though the household's stored enrollment says exactly
which kid is in that program. Real examples from the 2026-07-29 7am sends:

    (no pill)  Plymouth Performing Arts Center: Honk JR, Camp Performance
    Family     Wizard of Oz Young Performers Edition Performance
    (no pill)  Ramapo Camp Office: Superhero Day
    Family     Week 8 Theme Day: Ramapo Green Out
    Family     No stuffed animals or toys to Junior Camp
    Family     Review Kindergarten 2026 transition schedule ...

Note the SAME program getting DIFFERENT labels in one digest ('Ramapo': three
blank + one Family) -- today's outcome depends on which fallback branch of
digest_sender._v2_resolve_pill the row happens to reach, not on the program.

WHY THE EXISTING PASSES MISS IT (verified, file:line):
  * attribution_rules.apply_camp_routing (claude_parser.py:4990) matches a kid's
    `camp` by COMPRESSED SUBSTRING (_match_camp, attribution_rules.py:1029), so a
    registered 'Camp Ramapo' never matches the sender 'Ramapo Camp Office' --
    'ramapo' is a token of both, but 'campramapo' is a substring of neither.
  * attribution_rules.apply_shared_camp_fanout (the hardened token matcher,
    attribution_rules.py:1527) only acts when 2+ kids share the camp
    (`if len(attending) < 2: continue`, :1615). The exactly-one-kid case is
    left to the brittle router above.
  * The parser's grade re-route (claude_parser.py:8957) is explicitly
    `(not is_generic)` -- RE-route only. A Family/Unknown row whose title names
    a grade is never routed to the one kid in that grade.
  * Every one of those passes runs at EXTRACTION time, so rows already stored
    under the old rules keep their label until they age out.

WHAT THIS MODULE DOES: a pure, deterministic resolver the RENDER layer calls
when it is about to emit 'Family' or no pill. It reuses the existing house
matchers (attribution_rules.distinctive_tokens, org_canonical's sender-evidence
containment test, grade_utils' grade tokenizer + single-kid resolver) against
enrollment the user or the pipeline ALREADY stored. It never invents a name: a
returned name is always a roster first name.

DELIBERATELY NOT A SIGNAL HERE: `children.school` / `kid_profiles.current_school`.
In a same-school household the school name is the DEFAULT sender, so matching it
asserts nothing about which kid -- the founder's own audit lists
'Monitor your child for pertussis symptoms' (a school-wide notice) as CORRECTLY
blank. The one-kid-at-their-school case is already handled at extraction by
attribution_rules.apply_school_routing.

Pure: no env reads, no I/O, no DB. Never raises (every entry point is wrapped);
on any error the caller keeps today's behavior. The caller owns the flag.
"""

import re
from typing import Dict, List, Optional

from attribution_rules import (
    distinctive_tokens,
    is_all_school_title,
    _WHOLE_HOUSEHOLD_RE,
    _collective_phrase_present,
)
from org_canonical import (
    _sender_verify_tokens as sender_evidence_tokens,
    _tokens_verifiable as tokens_verifiable,
)
from grade_utils import title_explicit_grade, resolve_grade_to_single_kid

__all__ = ['resolve_enrolled_kids', 'GENERIC_LABELS']

# Labels this resolver is allowed to replace. A row already carrying a real kid
# name is NEVER touched (the named-kid floor).
GENERIC_LABELS = frozenset({'', 'family', 'unknown', 'both', 'none'})

# The item fields that carry the row's own headline. Mirrors the field selection
# in digest_sender's row renderers (events: title, actions: task, schedule
# changes: change, items to bring: item).
_HEADLINE_FIELDS = ('title', 'task', 'change', 'item')

# Plural-kid words. A row addressed to "children" / "siblings", or one using the
# possessive "kids'", is making a whole-household statement even without one of
# _WHOLE_HOUSEHOLD_RE's words, so it keeps today's label. This is the ONE pattern
# this module adds; it exists because the founder's audit lists
# "Register children to participate in ... High Holy Days" and
# "Watch for tickets ... Kids' Night on Broadway" as CORRECTLY 'Family', and
# neither trips _WHOLE_HOUSEHOLD_RE or _collective_phrase_present.
#
# Deliberately NOT a bare 'kids': the licensed junior editions of shows are
# literally named that way ('Jungle Book KIDS', 'Honk JR'), and
# 'Jungle Book Kids, Camp Performance' is ONE kid's performance. Bare-plural
# 'kids' as a veto silently re-broke that row.
_PLURAL_KIDS_RE = re.compile(r"\b(children|siblings)\b|\bkids['’]",
                             re.IGNORECASE)


def _first_name(full) -> str:
    """Roster first name. Emitting first names matches
    _shared_camp_attending_kids so a multi-kid value has ONE format across the
    codebase and renders as side-by-side pills."""
    parts = str(full or '').strip().split()
    return parts[0] if parts else ''


def _as_names(value) -> List[str]:
    """Normalize a stored enrollment field to a list of program-name strings.
    Handles: None, a comma-joined string ('Camp Ramapo, Chess Club'), a JSON-
    decoded list of strings, and a list of {'name': ..., 'type': ...} dicts
    (children.programs). Anything else is ignored."""
    out: List[str] = []
    if not value:
        return out
    if isinstance(value, str):
        out.extend(p.strip() for p in value.split(','))
    elif isinstance(value, (list, tuple)):
        for v in value:
            if isinstance(v, dict):
                out.append(str(v.get('name') or '').strip())
            elif isinstance(v, str):
                out.extend(p.strip() for p in v.split(','))
    return [o for o in out if o]


def _school_tokens_for(child: Dict, profile: Optional[Dict]) -> set:
    """Distinctive tokens of everything we store as this kid's SCHOOL
    (children.school + kid_profiles.current_school). Used only to DISQUALIFY
    program names, never to match — see _program_values."""
    toks = set()
    for name in (_as_names((child or {}).get('school'))
                 + _as_names((profile or {}).get('current_school'))):
        toks |= set(_enrollment_tokens(name))
    return toks


def _program_values(child: Dict, profile: Optional[Dict]) -> List[str]:
    """Every PROGRAM-LEVEL enrollment name stored for one kid that can actually
    distinguish a program from the household's school.

    Sources, all already written today:
      children.camp                    (Settings 'Camp' field / onboarding)
      children.programs[].name         (typed programs list, superset of camp)
      children.activities              (Settings 'Activities' field)
      children.class_identifier        (class / division / teacher field)
      kid_profiles.current_activities  (parser-learned, main.py:4012)
      kid_profiles.current_classroom   (parser-learned)

    NOT children.school / kid_profiles.current_school -- see the module
    docstring.

    SCHOOL-CONFUSABLE VALUES ARE DROPPED. A camp named after the same town as
    the school ('Spring Lake Day Camp' vs 'Spring Lake School') has distinctive
    tokens that are a SUBSET of the school's, so matching it proves nothing
    beyond "this is household mail" -- and school-wide mail is exactly what the
    founder's audit says must stay abstained ('Monitor your child for pertussis
    symptoms'). Such a value is dropped here; the kid can still be named off a
    division/activity value the school name does not explain ('Junior Camp',
    'Preschool') or off the grade source."""
    vals: List[str] = []
    for key in ('camp', 'programs', 'activities', 'class_identifier'):
        vals.extend(_as_names((child or {}).get(key)))
    for key in ('current_activities', 'current_classroom'):
        vals.extend(_as_names((profile or {}).get(key)))
    school_toks = _school_tokens_for(child, profile)
    # De-dupe case-insensitively, preserve order (determinism).
    seen = set()
    out = []
    for v in vals:
        k = v.lower()
        if k in seen:
            continue
        seen.add(k)
        vt = set(_enrollment_tokens(v))
        if vt and school_toks and vt <= school_toks:
            continue        # indistinguishable from the school -> not a signal
        out.append(v)
    return out


def _enrollment_tokens(name: str) -> List[str]:
    """The distinctive tokens a stored program name must prove. Same rule the
    hardened camp matcher uses (attribution_rules._shared_camp_attending_kids):
    non-generic, >= 4 chars. An all-generic name ('Summer Camp') yields none and
    can therefore never drive a match."""
    return [t for t in distinctive_tokens(name) if len(t) >= 4]


def _matches_sender(name: str, sender_tokens: set) -> bool:
    """True when every distinctive token of a stored program name is verifiable
    against THIS row's sender (display name, domain labels, local part).
    Containment-aware via org_canonical._tokens_verifiable, so a registered
    'Camp Ramapo' verifies against 'office@ramapocamp.com'."""
    toks = _enrollment_tokens(name)
    if not toks or not sender_tokens:
        return False
    return bool(tokens_verifiable(set(toks), sender_tokens))


def _matches_text(name: str, text_tokens: set) -> bool:
    """True when every distinctive token of a stored program name appears as a
    WHOLE WORD in the row's text. Word-boundary (not substring) is the rule the
    2026-06-28 adversarial review settled on, so 'pine' cannot match
    'pinewood'."""
    toks = _enrollment_tokens(name)
    if not toks or not text_tokens:
        return False
    return all(t in text_tokens for t in toks)


def _word_tokens(text: str) -> set:
    return set(re.findall(r'[a-z0-9]+', (text or '').lower()))


def _headline(item: Dict, override: Optional[str] = None) -> str:
    """The row's own headline. `override` is the FINAL rendered title the caller
    is about to emit (it may differ from item['title'] — the render layer's
    program-prefix pass rewrites it), and wins when supplied."""
    if override:
        return str(override).strip()
    return ' '.join(str((item or {}).get(f) or '') for f in _HEADLINE_FIELDS).strip()


def _whole_household_row(item: Dict, n_children: int, head: str) -> bool:
    """True when the row itself asserts the whole household, so no per-kid claim
    should be made. Reuses the three existing tests + the bare-plural pattern
    documented above."""
    text = f"{head} {(item or {}).get('description') or ''}"
    if is_all_school_title(head):
        return True
    if _WHOLE_HOUSEHOLD_RE.search(text):
        return True
    if _PLURAL_KIDS_RE.search(text):
        return True
    if _collective_phrase_present(text, n_children):
        return True
    return False


def _grade_map(children: List[Dict], profiles: Optional[Dict]) -> Dict[str, str]:
    """{kid name: raw grade}. current_grade, then the legacy INTEGER grade, then
    the parser-learned kid_profiles.current_grade. Same precedence the parser
    uses (claude_parser.py:8886-8893) plus the profile fallback."""
    out: Dict[str, str] = {}
    for c in (children or []):
        if not isinstance(c, dict):
            continue
        nm = str(c.get('name') or '').strip()
        if not nm:
            continue
        g = str(c.get('current_grade') or '').strip()
        if not g and c.get('grade') not in (None, ''):
            g = str(c.get('grade')).strip()
        if not g:
            g = str(((profiles or {}).get(nm) or {}).get('current_grade') or '').strip()
        if g:
            out[nm] = g
    return out


def resolve_enrolled_kids(item: Dict, children: List[Dict],
                          profiles: Optional[Dict] = None,
                          corrected_bindings: Optional[Dict] = None,
                          current_label: str = '',
                          headline: Optional[str] = None) -> Optional[Dict]:
    """The resolver. Returns None (caller keeps today's behavior) or

        {'label': 'Charles'          # or 'Charles,Luca' for a shared program
         'kids':  ['Charles'],
         'source': 'user_binding' | 'enrolled_program' | 'enrolled_grade',
         'matched': 'Camp Ramapo'}   # what in the stored enrollment matched

    Contract:
      * NEVER overrides a row already labelled with a real kid name
        (current_label outside GENERIC_LABELS -> None).
      * NEVER invents a name: every name comes from the `children` roster.
      * Exactly one enrolled kid -> that kid. 2+ -> the comma-joined set, in
        roster order (the render already turns that into side-by-side pills).
        Zero -> None.
      * DETERMINISTIC. The program/venue decision is derived from the SENDER
        (constant for every row of one program), so two rows from the same
        program cannot disagree. The row's own headline is used only to NARROW
        to a division ('Junior Camp') among the sender-matched kids, and as a
        fallback when the sender matches nothing.
      * A row that asserts the whole household keeps today's label.
    """
    try:
        try:
            from clue_attribution import door_kid_is_blank
            if door_kid_is_blank(item):
                return None
        except Exception:
            pass
        if (current_label or '').strip().lower() not in GENERIC_LABELS:
            return None
        kids = [c for c in (children or []) if isinstance(c, dict)
                and str(c.get('name') or '').strip()]
        if not kids:
            return None
        item = item or {}
        head = _headline(item, headline)
        if _whole_household_row(item, len(kids), head):
            return None

        profiles = profiles or {}
        sender = str(item.get('source_sender') or '')

        # -- Source 1: a USER CORRECTION on this sender's domain. The highest-
        # precision signal we hold (the parent flipped it by hand). Auto-inferred
        # bindings are excluded upstream by
        # database.get_user_corrected_bindings.
        if corrected_bindings:
            m = re.search(r'@([a-z0-9.\-]+)', sender.lower())
            domain = (m.group(1).strip('.>') if m else '')
            bound = {str(k).strip().lower()
                     for k in (corrected_bindings.get(domain) or set())}
            if bound:
                names = [_first_name(c.get('name')) for c in kids
                         if str(c.get('name') or '').strip().lower() in bound
                         or _first_name(c.get('name')).lower() in bound]
                names = [n for n in dict.fromkeys(names) if n]
                if names:
                    return {'label': ','.join(names), 'kids': names,
                            'source': 'user_binding', 'matched': domain}

        # -- Source 2: PROGRAM / VENUE / DIVISION enrollment.
        per_kid = [(c, _program_values(c, profiles.get(str(c.get('name') or '').strip())))
                   for c in kids]
        sender_tokens = sender_evidence_tokens(sender) if sender else set()
        head_tokens = _word_tokens(head)
        narrow_tokens = _word_tokens(f"{head} {item.get('description') or ''}")

        sender_hits = []   # (first_name, matched_program_name)
        for c, vals in per_kid:
            for v in vals:
                if _matches_sender(v, sender_tokens):
                    sender_hits.append((_first_name(c.get('name')), v))
                    break

        if sender_hits:
            matched_names = [h[0] for h in sender_hits]
            # DIVISION NARROWING: among the kids this program's sender matched,
            # keep only those whose stored enrollment names a DIVISION the row's
            # own text mentions ('Junior Camp', 'Preschool'). Only values the
            # SENDER does not already prove can narrow -- otherwise the shared
            # program name, which appears in the title of every row from that
            # program, would "narrow" to the whole set and nothing would ever
            # resolve to one kid. Narrowing can only shrink the sender set, so it
            # can never introduce an unrelated kid.
            narrowed = []
            for c, vals in per_kid:
                first = _first_name(c.get('name'))
                if first not in matched_names:
                    continue
                for v in vals:
                    if _matches_sender(v, sender_tokens):
                        continue
                    if _matches_text(v, narrow_tokens):
                        narrowed.append((first, v))
                        break
            if narrowed and len(narrowed) < len(sender_hits):
                hits = narrowed
            else:
                hits = sender_hits
            names = [n for n in dict.fromkeys(h[0] for h in hits) if n]
            if names:
                return {'label': ','.join(names), 'kids': names,
                        'source': 'enrolled_program',
                        'matched': hits[0][1]}

        # -- Source 2b: the sender proves nothing (bulk-mail relay, personal
        # forward), but the row's own HEADLINE names a stored program. Headline
        # only -- never the description -- so the decision stays a function of
        # the words the parent actually reads on that row.
        text_hits = []
        for c, vals in per_kid:
            for v in vals:
                if _matches_text(v, head_tokens):
                    text_hits.append((_first_name(c.get('name')), v))
                    break
        if text_hits:
            names = [n for n in dict.fromkeys(h[0] for h in text_hits) if n]
            if names:
                return {'label': ','.join(names), 'kids': names,
                        'source': 'enrolled_program',
                        'matched': text_hits[0][1]}

        # -- Source 3: an explicit GRADE in the row's headline that exactly one
        # registered kid is in. Reuses grade_utils' tokenizer + single-kid
        # resolver, i.e. the same two functions the parser's grade re-route uses
        # -- that pass only RE-routes an already-named kid
        # (claude_parser.py:8957 `(not is_generic)`), so a Family/Unknown row is
        # left behind today.
        tok = title_explicit_grade(head)
        if tok:
            grades = _grade_map(kids, profiles)
            target = resolve_grade_to_single_kid(tok, grades)
            if target:
                first = _first_name(target)
                if first:
                    return {'label': first, 'kids': [first],
                            'source': 'enrolled_grade', 'matched': tok}
        return None
    except Exception as e:      # pragma: no cover - fail-open by contract
        print(f"[enrollment-pill] resolve skipped (non-fatal): {e}")
        return None
