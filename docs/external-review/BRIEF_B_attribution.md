# External review — Brief B: attribution (which kid does this email belong to?)

*Paste this whole file into the model. Source excerpts are curated from the real
`attribution_rules.py`, `grade_utils.py`, and `claude_parser.py` as of commit
`6718462` (2026-07-18). Line numbers cite that commit. Examples use placeholder
families — no real names.*

---

## 1. Product context (read first)

DailyNest is a daily email digest for parents of school-age kids (pre-K through
grade 8). After an email is extracted into events / action items / schedule
changes, the system decides **which kid each item belongs to**. The digest shows
each item under a colored "pill" with the kid's name. Correct attribution is what
makes the product feel personal ("Kid 1's field trip", "Kid 2's picture day")
instead of a generic pile.

~46 families use it. Attribution has two failure modes that matter:

1. **Wrong kid.** An item shown under the wrong sibling's name. The worst version
   is when a wrong-kid attribution *also causes a hide*: an item gets attributed
   to Kid 1, then a grade guard sees the item names Kid 2's grade, decides it
   doesn't match Kid 1, and hides it. The item vanishes under the wrong pill.
   (This exact bug — a pre-K phase-in schedule attributed to a 1st-grade sibling
   and then hidden as a grade mismatch — is the pre-K-hidden-under-sibling incident that motivated
   this review.)
2. **Blank when we should know / named when we shouldn't guess.** When we can't
   identify the kid, we render *no* pill rather than guessing "Family". But a
   blank pill on something that clearly belongs to one kid feels broken.

**Why September is the stress test:** on the deploy around Aug 18, **every kid's
grade advances one year** (rising 2nd → 2nd, etc.), and many families get a **new
school** for a kid who aged into it (pre-K → K at a new building; 5th → 6th at a
middle school). So in early September the attribution code runs against: grades
that just changed, schools that just appeared (and may not be registered yet),
and a burst of first-contact senders. This is exactly when the school-token
match, the grade guard, and the sibling rescue are most likely to be operating on
stale or missing data.

Your job: find where attribution breaks first when grades change and new schools
appear.

---

## 2. Your mandate (adversarial)

You are a hostile reviewer. Assume attribution is wrong until proven right.

- Enumerate the **family shapes** most fragile under September's grade-advance +
  new-school churn: twins / same-grade siblings, cross-school siblings (one at
  elementary, one at middle), an unknown-grade kid, a kid whose new school isn't
  registered yet, a pre-K / K entry kid, a single-child household, an
  empty-roster (just-signed-up) account.
- For **every** finding, give a **reproduction**: the family setup (kids + grades
  + schools) AND the email (sender, subject, body sketch) that triggers the
  wrong-kid, wrong-hide, or blank.
- Rank by severity (§6).

Find defects and prove them. Do not propose rewrites.

---

## 3. How attribution is structured (the map)

The parser first extracts items with a `child` / `child_name` field the LLM
guessed. Then an **ordered post-extraction pipeline**
(`claude_parser.py:3878–4110`) corrects attribution. The order is load-bearing —
later steps set `_routing_source` so a high-confidence match isn't clobbered:

```
1.  _enforce_school_routing        (school-token match; DEMOTES wrong -> Family)
1a. _enforce_title_name_routing    (title literally names one registered kid -> promote)
1b. _enforce_school_promotion      (Family/Unknown + kid's school in text -> that kid)
1c. _enforce_sender_history_routing(past entities from this sender point to one kid)
2.  _enforce_activity_routing      (activity priors)
3.  _enforce_user_name_guard       (parent's name is never a child value)
...
6b. apply_grade_mismatch_guard     (title names a grade -> hide if it matches no
                                    registered kid; sibling-rescue reattributes)
6c. apply_school_routing + all-school + marketing suppression
```

Below are the four load-bearing pieces: school-token matching, the grade guard +
sibling rescue, blank-attribution policy, and the household model (which controls
*which* kids are even candidates).

---

## 4. School-token matching (`_match_school`, `attribution_rules.py:2755–2785`)

An item is routed to a kid when the item's text distinctively names that kid's
school. "Distinctive" = all of the kid's school tokens appear, and at least one is
a real name token (len ≥ 4):

```python
def _match_school(children, sender='', subject='', body=''):
    """Return (kid_or_comma_kids, matched_name) when an item distinctively names
    a kid's school. A kid matches only when ALL their distinctive school tokens
    appear in the text AND at least one is a real name token (len >= 4) — so a
    sibling at a different division doesn't match, and a stray short/common token
    can't false-match."""
    blob_tokens = set(re.findall(r'[a-z0-9]+', f"{sender} {subject} {body}".lower()))
    if not blob_tokens:
        return (None, None)
    hits = []
    for c in (children or []):
        kt = _school_tokens(c.get('school') or '')
        if not kt or not any(len(t) >= 4 for t in kt):
            continue
        if all(t in blob_tokens for t in kt):
            name = (c.get('name') or '').strip()
            if name:
                hits.append(name)
    kids = list(dict.fromkeys(hits))
    if len(kids) == 1:
        return (kids[0], kids[0])
    if len(kids) > 1:
        return (','.join(kids), ','.join(kids))   # shared school -> comma-joined
    return (None, None)
```

`apply_school_routing` (`attribution_rules.py:~2790`) uses this: it skips
all-school titles (those stay Family), routes Family/Unknown items to the matched
kid, and for a **shared school** (2+ siblings both named) it re-labels
consistently. It never clobbers a specific-kid attribution unless a shared-school
correction applies.

**Fragility to probe:** the `len ≥ 4` "real name token" gate and how it behaves
for short school names ("PS 9", "PS 87"); two siblings at the *same* school
(does an item for one sibling get routed to *both* via the comma-join?); a kid
whose **new** September school isn't registered yet (no token → no match → stays
Family/blank).

---

## 5. The grade guard + sibling rescue (`grade_utils.py:672–896`)

This is the piece that both *hides* items and (via the rescue) *reattributes*
them. It is the highest-risk code in September because it runs against
just-advanced grades. Full curated body:

```python
def apply_grade_mismatch_guard(items, registered_grades, item_kind='event',
                               kid_grades=None, kid_schools=None):
    # registered_grades empty -> no-op (returns items, [])
    # normalized_registered = the household's set of grade tokens
    # kid_grades maps name -> grade for SCHOOL-AWARE per-kid matching
    # rescue_kid_tokens = every kid's name -> rescue token (parses pre-K/-1/-2 too)
    for it in items:
        title = it.get(title_field)          # 'title' | 'task' | 'change'
        if _ALL_SCHOOL_KEEP.search(title):   # closure / all-division -> keep
            kept.append(it); continue

        # Resolve the grades this item is judged against. Default: household union.
        # Narrow to the ATTRIBUTED kid alone when we know that kid's grade — so a
        # sibling at a different school can't rescue an out-of-grade item.
        eff_grades = normalized_registered
        if known_kid_names:
            attributed = (it.get('child_name') or it.get('child') or '').lower()
            is_named = attributed and attributed not in ('family','both','unknown')
            if is_named and attributed in norm_kid_grades:
                eff_grades = {norm_kid_grades[attributed]}          # that kid only
            elif is_named and named_failopen and attributed in known_kid_names:
                kept.append(it); continue    # named kid, grade unparseable -> KEEP
            elif is_named and named_failopen and ',' in attributed:
                # multi-kid ('kid1,kid2'): if any named part is registered w/
                # unparseable grade -> fail open (keep)
                ...

        grades_named = _all_grades_in_title(title)
        if not grades_named:
            level = title_school_level(title)          # HS-only: Prom, Varsity...
            if level and eff_levels and level not in eff_levels:
                it['_filter_reason'] = 'grade_mismatch'; filtered.append(it); continue
            kept.append(it); continue
        if any(g in eff_grades for g in grades_named):
            kept.append(it); continue                  # a named grade matches -> keep
        if _rising_grade_exception(title, it.get('description'), eff_grades, grades_named):
            kept.append(it); continue                  # "rising 3rd" end-of-year keep

        # SIBLING-GRADE RESCUE (2026-07-18, pre-K-hide incident): the named grade
        # misses the ATTRIBUTED kid but IS a registered sibling's grade -> the
        # ATTRIBUTION was wrong, not the event. Reattribute + keep.
        if rescue_kid_tokens and _sibling_rescue_enabled():
            attributed_disp = (it.get('child_name') or it.get('child'))
            attributed_school = norm_kid_schools.get(attributed_disp.lower(), '')
            def _rescuable(disp, tok):
                if tok not in grades_named: return False
                if tok in _ENTRY_LEVEL_TOKENS: return True   # pre-k/K/nursery: no school proof needed
                sib_school = norm_kid_schools.get(disp.lower(), '')
                return bool(sib_school and attributed_school and sib_school == attributed_school)
            matches = sorted({disp for disp, tok in rescue_kid_tokens if _rescuable(disp, tok)})
            if matches and matches != [attributed_disp]:
                it['child_name'] = ','.join(matches)
                it['_routing_source'] = 'grade_sibling_rescue'
                kept.append(it); continue

        it['_filter_reason'] = 'grade_mismatch'; filtered.append(it)   # HIDE (recoverable)
```

Supporting facts:

- **Entry-level tokens rescue without same-school proof** (`grade_utils.py:200`):
  `_ENTRY_LEVEL_TOKENS = {'pre-k', 'kindergarten', 'nursery'}`. A digit-grade
  rescue requires the sibling to be at the **same school** as the attributed kid
  (the "Samantha R. anchor": a Dalton "1st Grade" notice must not hop to an ECFS
  1st-grader).
- **The rescue normalizer** parses legacy `-1` (pre-k) / `-2` (nursery) integer
  grades (`:211–232`) — but only for *matching a sibling*, never for *activating*
  the guard. The main normalizer returns `None` for pre-K, which keeps the hide
  guard from firing for pre-school-only families.
- **Named-kid fail-open** (`_named_failopen_enabled`, `:662`): when an item names
  a registered kid whose *own* grade can't be parsed, the item is KEPT rather than
  judged against a sibling's grade.
- The guard is **school-aware only if `kid_schools` is populated**. Call site
  (`claude_parser.py:3998–4046`): `kid_grades` and `kid_schools` are built from
  `self.known_children` (`{name: grade}`, `{name: school}`). A kid with a blank
  `grade` or blank `school` in the roster contributes nothing to those maps.
- Two flags: `GRADE_SIBLING_RESCUE_ENABLED` (default ON, kill switch) and
  `GRADE_AGE_VETO_ENABLED` (default OFF — when on, an "Ages 3-7" band is not
  expanded into grades).

**Fragility to probe (this is the heart of the brief):**
- After grade-advance, a kid's *registered* grade is N but the September mail may
  still reference the grade the school is onboarding them *into* or *out of*. Does
  the rising-grade exception cover the reverse (a "welcome to 6th grade" for a kid
  the system still has at 5th because the advance hasn't fired)?
- Twins / same-grade siblings: the digit-grade rescue requires same-school. Two
  siblings in the **same grade at the same school** — does an item naming that
  grade rescue to *both*, splitting or duplicating?
- Cross-school siblings: the whole point of `kid_schools` is to stop a
  cross-school hop. What if a sibling's school is **blank** (new school not
  registered)? `norm_kid_schools.get(...) == ''` → the same-school check
  `sib_school and attributed_school` is False → no rescue → the item is **hidden**
  as a grade mismatch. Is that the pre-K-hide class re-opening for cross-school
  families with an unregistered new school?
- Unknown-grade kid: fail-open keeps *named* items, but an item that names a
  *grade* (not the kid) and is attributed to the unknown-grade kid — is it judged
  against the household union and wrongly hidden?

---

## 6. Blank attribution + the household model

**Blank policy** (`_enforce_user_name_guard` and the Family fallback,
`claude_parser.py:7530–7548`): when a sender or content looks school-wide and the
item doesn't mention the kid's own school, the child is set to `'Family'`. The
renderer shows **no pill** (blank) when the kid is unknown — the product rule is
"blank, not Family, when we don't know", and a name pill is only shown when the
program/kid is actually identified.

**Household model** (from `CLAUDE.md`, load-bearing for candidate kids): every
customer belongs to a **household**. A 1-person household is the default. A
**paired** household has 2 members (two parents) who share one `households` row
and **all kid-state**: events, action items, kids, dismissals, calendar adds. So
attribution candidates = every kid in the household, regardless of which parent's
inbox the email arrived in. A paired household with 3 kids across 2 schools, fed
by 2 Gmail inboxes, is the maximal-ambiguity case: the same school newsletter can
arrive in both inboxes, and both parents' scans feed the same shared kid-state.

**Fragility to probe:**
- Duplicate ingestion in a paired household (same newsletter, both inboxes) —
  does attribution resolve identically both times, or can the two copies land on
  different kids and both survive dedup?
- A single-child household: does any rule that assumes ≥2 kids (shared-school
  comma-join, sibling rescue) misbehave with exactly one kid?
- An empty-roster / just-signed-up account (September is peak signup): with zero
  registered kids, `registered_grades` is empty → grade guard is a no-op → does
  everything render as blank/Family, and is that acceptable, or does some routing
  step assume at least one kid?

---

## 7. Severity rubric (rank every finding by this)

- **CRITICAL** — a September school email is shown under the **wrong kid**, OR is
  **hidden** because a wrong-kid attribution triggered the grade guard (the pre-K-hide
  class), for a common family shape.
- **MAJOR** — wrong-kid or wrong-hide bounded to one family shape (twins,
  cross-school, unregistered-new-school, unknown-grade); or a blank pill on an
  item that clearly belongs to one kid.
- **MINOR** — attribution degrades quality but the item is still visible and
  recoverable.
- **NIT** — cosmetic.

---

## 8. The specific questions

Answer each with a concrete family + email reproduction.

1. **Where does attribution break FIRST** as grades advance and new schools
   appear? Walk the ordered pipeline (§3) and name the earliest step that
   produces a wrong result on September data.
2. **Which family shapes are most fragile?** Rank: twins / same-grade siblings,
   cross-school siblings, a kid with an unregistered new school, an unknown-grade
   kid, single-child, empty-roster. For each, give the specific rule that fails.
3. **The wrong-hide class (pre-K hidden under a sibling).** The sibling rescue reattributes-then-keeps
   *only* when the named grade matches a registered sibling AND (for digit grades)
   the sibling is at the same school. Enumerate every September case where the
   named grade matches no rescuable sibling and the item is therefore **hidden** —
   especially where a sibling's new school is blank/unregistered so the same-school
   check fails.
4. **School-token gaps.** For short school names ("PS 9", "PS 87") and new
   September schools not yet registered, does `_match_school` route correctly, or
   leave items blank? Can a shared-school comma-join over-attribute an item that
   really belongs to one sibling?
5. **Household duplication.** In a paired household with 2 inboxes, can the same
   school email attribute to different kids on the two scans, defeating dedup or
   double-showing under two pills?
6. **Flag dependence.** What breaks if `GRADE_SIBLING_RESCUE_ENABLED` is off
   during September? What breaks if `kid_schools` is empty for a family (schools
   blank in the roster)?

---

## 9. Required output format

Return **one ranked table**, most severe first:

| # | Severity | Family shape | Rule / location | Email (reproduction) | Failure (wrong kid / wrong hide / blank) | Fix direction |
|---|----------|--------------|-----------------|----------------------|------------------------------------------|---------------|

Then below the table:

- **Reproduction appendix** — for the top 5 findings, the full family setup (kids
  with grades + schools) and the fake email (From, Subject, Date, body sketch).
  Use placeholders only: e.g. "Family A: Kid 1 (rising 3rd, The Anderson School),
  Kid 2 (rising pre-K, PS 9)".
- **One-paragraph "what I'd fix first before the Aug 18 grade advance."**

Keep it reproducible. No architecture essays.
