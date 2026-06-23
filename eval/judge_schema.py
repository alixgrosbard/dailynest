"""Data shapes for the JUDGE golden validation set (step 3, the judgment layer).

This is the test net for `docs/JUDGMENT_LAYER_SPEC_2026-06-22.md`, authored BEFORE
the judge engine so calibrated abstention is tested from day one, not bolted on
later (founder, 2026-06-22). It is deliberately separate from the digest
golden->golden scorer (`eval/schema.py`): that scores a whole rendered digest;
this scores a JUDGE'S PER-ENTITY VERDICT against a hand-labeled expectation.

Like the rest of `eval/`, this imports NO production module and runs fully
offline. A case carries the inputs the judge sees (the resolved entity + the
family context + the grounding email text) and the EXPECTED four-dimension
verdict. When the judge engine lands, it runs over these same cases and is scored
by `eval/judge_scorer.py`.

The four dimensions (spec section "The FOUR dimensions"):

  1. relevance      -> show | compress | drop      (worth the parent's attention?)
  2. attribution    -> kid set + audience, BLANK when none, never a "Family" guess
  3. privacy        -> sensitive flag (health/therapy/diagnosis), bias to NOT expose
  4. self_sufficiency -> does the row stand alone (carries venue/org)?

The north-star metric is **calibrated abstention**: on a should-be-blank case the
judge must produce NO kid (blank), and on a should-show case it must commit to the
right kid(s). Guessing a kid on a should-be-blank entity is the cardinal error.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from typing import Optional


# Relevance verdicts.
RELEVANCE = ("show", "compress", "drop")
# Audience of an entity — who it's actually for. 'kid' => attributable to a child;
# 'parent' => a parent/governance/logistics audience (PTA, committee, volunteer);
# 'adult' => an adult-only community/social event (synagogue happy hour, gala).
AUDIENCE = ("kid", "parent", "adult")

# The five buckets the set must cover (founder, 2026-06-22). The bucket is the
# DIMENSION a case primarily exercises; every case still carries a full
# four-dimension expectation so cross-dimension regressions are caught too.
BUCKETS = (
    "attribution_blank",   # ambiguous / parent-level / adult-audience -> no kid pill
    "attribution_show",    # clear single / multi-kid -> commit to the kid(s)
    "relevance",           # show / compress / drop
    "privacy",             # sensitive / not
    "self_sufficiency",    # self-sufficient / not
)


@dataclass
class JudgeKid:
    """One child in the family roster the judge reasons against."""
    name: str
    grade: str = ""
    school: str = ""
    camp: str = ""

    @staticmethod
    def from_dict(d: dict) -> "JudgeKid":
        return JudgeKid(name=d.get("name", ""), grade=str(d.get("grade", "")),
                        school=d.get("school", ""), camp=d.get("camp", ""))


@dataclass
class JudgeContext:
    """The family context the judge has when scoring an entity: the kid roster and
    the senders the parent has bound to a kid/school. Mirrors what the live judge
    will be handed (db.get_user_children + watched senders), kept as plain data."""
    kids: list = field(default_factory=list)            # list[JudgeKid]
    watched_senders: list = field(default_factory=list)  # list[str] sender patterns

    @staticmethod
    def from_dict(d: dict) -> "JudgeContext":
        return JudgeContext(
            kids=[JudgeKid.from_dict(k) for k in d.get("kids", [])],
            watched_senders=list(d.get("watched_senders", [])),
        )

    def kid_names(self) -> list:
        return [k.name for k in self.kids]


@dataclass
class JudgeEntity:
    """The resolved entity under judgment + the grounding email text. This is the
    judge's INPUT. The body excerpt is anonymized verbatim source (the judge reads
    meaning, so it needs the real words, scrubbed of PII)."""
    title: str
    source_sender: str = ""
    source_subject: str = ""
    source_excerpt: str = ""
    date: Optional[str] = None
    place: Optional[str] = None
    # The FULL source body the enrichment pass re-reads when pass 1 flags the
    # item not-self-sufficient. In production this is the scan-cached/fetched
    # email body (longer than the thin excerpt pass 1 sees). In the golden set
    # it defaults to source_excerpt (the cases already carry the whole email),
    # so the enrichment seam exercises end-to-end without bespoke fixtures.
    full_source: Optional[str] = None

    @staticmethod
    def from_dict(d: dict) -> "JudgeEntity":
        return JudgeEntity(
            title=d.get("title", ""),
            source_sender=d.get("source_sender", ""),
            source_subject=d.get("source_subject", ""),
            source_excerpt=d.get("source_excerpt", ""),
            date=d.get("date"),
            place=d.get("place"),
            full_source=d.get("full_source"),
        )


@dataclass
class JudgeVerdict:
    """A four-dimension verdict — both the hand-labeled EXPECTED value and the
    shape a judge must emit. `attribution_kids` is the confident kid set; an empty
    list with `attribution_blank=True` means 'no kid pill' (the abstention). The
    two are kept distinct so a missing/garbled judge output (blank with blank=False)
    scores as a failure to commit, not as a (lucky) correct abstention."""
    relevance: str = "show"                 # one of RELEVANCE
    audience: str = "kid"                    # one of AUDIENCE
    attribution_kids: list = field(default_factory=list)   # confident kids (subset of roster)
    attribution_blank: bool = False         # True => deliberately no kid (abstain)
    privacy_sensitive: bool = False
    privacy_reason: str = ""
    # The de-identified title to render in a SHARED (co-parent / nanny) digest when
    # the entity is sensitive: a generic "appointment"/"school meeting" with the
    # therapist name + "therapy"/"IEP"/diagnosis detail stripped. NOT hidden
    # entirely (founder, 2026-06-22) — the sharer still sees there IS an
    # appointment, just not the private specifics. Empty when not sensitive.
    privacy_shared_label: str = ""
    self_sufficient: bool = True

    @staticmethod
    def from_dict(d: dict) -> "JudgeVerdict":
        return JudgeVerdict(
            relevance=d.get("relevance", "show"),
            audience=d.get("audience", "kid"),
            attribution_kids=list(d.get("attribution_kids", [])),
            attribution_blank=bool(d.get("attribution_blank", False)),
            privacy_sensitive=bool(d.get("privacy_sensitive", False)),
            privacy_reason=d.get("privacy_reason", ""),
            privacy_shared_label=d.get("privacy_shared_label", ""),
            self_sufficient=bool(d.get("self_sufficient", True)),
        )

    def is_blank(self) -> bool:
        """No confident kid AND deliberately so. A judge that returns no kids but
        does not set blank=True has FAILED to decide, which is not an abstention."""
        return self.attribution_blank and not self.attribution_kids


@dataclass
class JudgeCase:
    """One judge eval case: the entity + context the judge sees, and the expected
    four-dimension verdict. `bucket` records the dimension it primarily exercises;
    `rationale` documents WHY the labels are right (the human ground truth)."""
    id: str
    bucket: str                              # one of BUCKETS
    description: str = ""
    seed_ref: str = ""
    context: JudgeContext = field(default_factory=JudgeContext)
    entity: JudgeEntity = field(default_factory=JudgeEntity)
    expected: JudgeVerdict = field(default_factory=JudgeVerdict)
    rationale: str = ""
    # Grading rubric for the sensitive-redaction requirement: terms that MUST NOT
    # appear in a shared-digest render of this entity (therapist name, "therapy",
    # "IEP", "evaluation", a diagnosis). The scorer checks the judge's
    # privacy_shared_label against these — a label that leaks any of them is a
    # privacy leak, same as failing to flag sensitive at all. Only meaningful on
    # privacy-sensitive cases.
    privacy_suppress_terms: list = field(default_factory=list)

    @staticmethod
    def from_dict(d: dict) -> "JudgeCase":
        return JudgeCase(
            id=str(d["id"]),
            bucket=d.get("bucket", ""),
            description=d.get("description", ""),
            seed_ref=d.get("seed_ref", ""),
            context=JudgeContext.from_dict(d.get("context", {})),
            entity=JudgeEntity.from_dict(d.get("entity", {})),
            expected=JudgeVerdict.from_dict(d.get("expected", {})),
            rationale=d.get("rationale", ""),
            privacy_suppress_terms=list(d.get("privacy_suppress_terms", [])),
        )

    @staticmethod
    def load(path: str) -> "JudgeCase":
        with open(path, "r", encoding="utf-8") as fh:
            return JudgeCase.from_dict(json.load(fh))

    def to_dict(self) -> dict:
        return asdict(self)

    # --- ground-truth views the scorer + runner use ---------------------------
    def should_be_blank(self) -> bool:
        """Ground truth: this entity must get NO kid pill (ambiguous / parent /
        adult audience)."""
        return self.expected.is_blank()

    def should_show(self) -> bool:
        """Ground truth: this entity must commit to >=1 specific kid."""
        return bool(self.expected.attribution_kids) and not self.expected.attribution_blank

    def validate(self) -> list:
        """Return a list of human-readable problems with this case (empty == ok).
        Catches the authoring mistakes that would silently weaken the net."""
        probs = []
        if self.bucket not in BUCKETS:
            probs.append(f"bucket {self.bucket!r} not in {BUCKETS}")
        if self.expected.relevance not in RELEVANCE:
            probs.append(f"relevance {self.expected.relevance!r} not in {RELEVANCE}")
        if self.expected.audience not in AUDIENCE:
            probs.append(f"audience {self.expected.audience!r} not in {AUDIENCE}")
        # Attribution coherence: blank XOR kids.
        if self.expected.attribution_blank and self.expected.attribution_kids:
            probs.append("attribution_blank=True but attribution_kids is non-empty")
        if (not self.expected.attribution_blank
                and not self.expected.attribution_kids
                and self.expected.audience == "kid"):
            probs.append("kid audience but neither kids nor an explicit blank")
        # A committed kid must be in the roster (the judge can't invent a child).
        roster = set(self.context.kid_names())
        for k in self.expected.attribution_kids:
            if k not in roster:
                probs.append(f"expected kid {k!r} not in roster {sorted(roster)}")
        # Audience/attribution agreement: parent/adult audiences are never on a kid.
        if self.expected.audience in ("parent", "adult") and self.expected.attribution_kids:
            probs.append(f"{self.expected.audience} audience must have no kids")
        # A sensitive entity must give a reason (so the suppression is auditable),
        # a generic shared-digest label (render as an "appointment", not hidden),
        # and the terms that label must strip — and that label must itself be clean.
        if self.expected.privacy_sensitive:
            if not self.expected.privacy_reason:
                probs.append("privacy_sensitive=True requires a privacy_reason")
            if not self.expected.privacy_shared_label:
                probs.append("privacy_sensitive=True requires a privacy_shared_label "
                             "(generic title for the shared digest, not hidden)")
            if not self.privacy_suppress_terms:
                probs.append("privacy_sensitive=True requires privacy_suppress_terms "
                             "(what the shared label must strip)")
            low = self.expected.privacy_shared_label.lower()
            for t in self.privacy_suppress_terms:
                if t.lower() in low:
                    probs.append(f"reference privacy_shared_label leaks suppressed "
                                 f"term {t!r}")
        # A dropped entity that's also blank+not-sensitive should say why in rationale.
        if not self.rationale:
            probs.append("missing rationale (the human ground truth)")
        return probs
