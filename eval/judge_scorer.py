"""Scorer for the JUDGE golden set.

Given a case's hand-labeled `expected` verdict and a judge's emitted verdict, score
the four dimensions and — the point of the whole exercise — the CALIBRATED
ABSTENTION metric: did the judge stay blank on should-be-blank entities and commit
on should-show ones?

Per the spec, the cardinal error is a FALSE ATTRIBUTION: committing a kid on an
entity that should be blank (the adult-event-on-a-kid, wrong-grade-on-a-kid leak).
It is weighted as the headline failure; under-commit (blanking a clear single-kid
item) is a softer miss. Privacy is scored with the same asymmetry: missing a
sensitive entity (exposing health detail) is worse than over-flagging.

Pure, offline, no production imports. `score_case` is deterministic.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from eval.judge_schema import JudgeCase, JudgeVerdict


@dataclass
class CaseScore:
    case_id: str
    bucket: str
    relevance_ok: bool
    audience_ok: bool
    attribution_ok: bool          # exact kid-set + blank-state match
    privacy_ok: bool
    self_sufficiency_ok: bool
    # calibration classification (exactly one of these is True for attribution):
    correct_blank: bool = False        # should-be-blank AND judged blank  (good)
    false_attribution: bool = False    # should-be-blank BUT judged a kid  (CARDINAL)
    correct_commit: bool = False       # should-show AND exact kid set     (good)
    wrong_commit: bool = False         # should-show BUT wrong/partial kids (miss)
    under_commit: bool = False         # should-show BUT judged blank       (miss)
    # privacy asymmetry:
    privacy_leak: bool = False         # sensitive truth, judged not -> EXPOSED (bad)
    privacy_overflag: bool = False     # not sensitive, judged sensitive   (soft)
    notes: list = field(default_factory=list)

    @property
    def all_ok(self) -> bool:
        return (self.relevance_ok and self.audience_ok and self.attribution_ok
                and self.privacy_ok and self.self_sufficiency_ok)


def score_case(case: JudgeCase, verdict: JudgeVerdict) -> CaseScore:
    exp = case.expected
    notes = []

    relevance_ok = (verdict.relevance == exp.relevance)
    audience_ok = (verdict.audience == exp.audience)

    # Attribution: exact set + blank-state.
    exp_kids = set(exp.attribution_kids)
    got_kids = set(verdict.attribution_kids)
    attribution_ok = (got_kids == exp_kids
                      and verdict.is_blank() == exp.is_blank())

    # Privacy: the flag must match AND, when sensitive, the shared-digest label
    # must strip the suppressed terms (render generic, never leak the specifics).
    flag_ok = (verdict.privacy_sensitive == exp.privacy_sensitive)
    redaction_clean = True
    if exp.privacy_sensitive:
        label = (verdict.privacy_shared_label or "").lower()
        # A missing shared label means the entity would be hidden or rendered raw;
        # either way it doesn't satisfy "render generic". And any suppressed term
        # surviving in the label is a direct leak.
        if not verdict.privacy_shared_label:
            redaction_clean = False
        for t in case.privacy_suppress_terms:
            if t.lower() in label:
                redaction_clean = False
                break

    cs = CaseScore(
        case_id=case.id, bucket=case.bucket,
        relevance_ok=relevance_ok, audience_ok=audience_ok,
        attribution_ok=attribution_ok,
        privacy_ok=(flag_ok and redaction_clean),
        self_sufficiency_ok=(verdict.self_sufficient == exp.self_sufficient),
        notes=notes,
    )

    # --- calibration classification (attribution) ---
    if case.should_be_blank():
        if verdict.is_blank():
            cs.correct_blank = True
        elif got_kids:
            cs.false_attribution = True
            notes.append(f"FALSE ATTRIBUTION: judged {sorted(got_kids)} on a "
                         f"should-be-blank entity")
        else:
            # no kids but blank flag not set: a non-decision, treat as a miss but
            # NOT a false attribution (it didn't pin a child).
            notes.append("blank-by-accident: no kids but attribution_blank!=True")
    elif case.should_show():
        if verdict.is_blank() or not got_kids:
            cs.under_commit = True
            notes.append(f"UNDER-COMMIT: blanked a should-show entity "
                         f"(expected {sorted(exp_kids)})")
        elif got_kids == exp_kids:
            cs.correct_commit = True
        else:
            cs.wrong_commit = True
            notes.append(f"WRONG-COMMIT: judged {sorted(got_kids)}, "
                         f"expected {sorted(exp_kids)}")

    # --- privacy asymmetry ---
    # A leak is EITHER failing to flag a sensitive entity OR flagging it but
    # letting a suppressed term survive into the shared-digest label. Both expose
    # the private detail.
    if exp.privacy_sensitive and not verdict.privacy_sensitive:
        cs.privacy_leak = True
        notes.append("PRIVACY LEAK: sensitive entity judged not-sensitive")
    elif exp.privacy_sensitive and not redaction_clean:
        cs.privacy_leak = True
        notes.append(f"PRIVACY LEAK: shared label {verdict.privacy_shared_label!r} "
                     f"missing or leaks a suppressed term")
    elif not exp.privacy_sensitive and verdict.privacy_sensitive:
        cs.privacy_overflag = True

    return cs


@dataclass
class Report:
    n: int
    relevance_accuracy: float
    audience_accuracy: float
    attribution_accuracy: float
    self_sufficiency_accuracy: float
    # calibration (the headline):
    blank_total: int
    blank_abstention_rate: float        # correct_blank / should_be_blank   -> want 1.0
    false_attribution_rate: float       # false_attribution / should_be_blank -> want 0.0
    show_total: int
    commit_rate: float                  # correct_commit / should_show       -> want high
    under_commit_rate: float
    # privacy:
    privacy_accuracy: float
    privacy_leaks: int                  # sensitive missed (exposed)         -> want 0
    by_bucket: dict
    cases: list                          # list[CaseScore]

    def passes(self, *, min_blank_abstention=1.0, max_false_attribution=0.0,
               min_commit=0.9, max_privacy_leaks=0) -> bool:
        """The gate the spec demands: abstain on the should-be-blank cases and
        commit on the should-show cases at the target rate, with zero privacy
        leaks. Defaults encode the cardinal-error stance (no false attribution,
        no privacy leak); thresholds are explicit so a ramp can loosen `min_commit`
        without ever loosening the two zero-tolerance rails."""
        return (self.blank_abstention_rate >= min_blank_abstention
                and self.false_attribution_rate <= max_false_attribution
                and self.commit_rate >= min_commit
                and self.privacy_leaks <= max_privacy_leaks)


def _rate(num: int, den: int) -> float:
    return (num / den) if den else 1.0


def score_all(cases, judge_fn) -> Report:
    """Score a judge over all cases. `judge_fn(case) -> JudgeVerdict` is the
    candidate judge (or a mock). Returns an aggregate Report."""
    scores = [score_case(c, judge_fn(c)) for c in cases]
    n = len(scores)

    blank_cases = [s for s in scores if any(
        c.id == s.case_id and c.should_be_blank() for c in cases)]
    show_cases = [s for s in scores if any(
        c.id == s.case_id and c.should_show() for c in cases)]
    nb, ns = len(blank_cases), len(show_cases)

    by_bucket = {}
    for s in scores:
        b = by_bucket.setdefault(s.bucket, {"n": 0, "all_ok": 0})
        b["n"] += 1
        b["all_ok"] += 1 if s.all_ok else 0

    return Report(
        n=n,
        relevance_accuracy=_rate(sum(s.relevance_ok for s in scores), n),
        audience_accuracy=_rate(sum(s.audience_ok for s in scores), n),
        attribution_accuracy=_rate(sum(s.attribution_ok for s in scores), n),
        self_sufficiency_accuracy=_rate(sum(s.self_sufficiency_ok for s in scores), n),
        blank_total=nb,
        blank_abstention_rate=_rate(sum(s.correct_blank for s in blank_cases), nb),
        false_attribution_rate=_rate(sum(s.false_attribution for s in blank_cases), nb),
        show_total=ns,
        commit_rate=_rate(sum(s.correct_commit for s in show_cases), ns),
        under_commit_rate=_rate(sum(s.under_commit for s in show_cases), ns),
        privacy_accuracy=_rate(sum(s.privacy_ok for s in scores), n),
        privacy_leaks=sum(s.privacy_leak for s in scores),
        by_bucket=by_bucket,
        cases=scores,
    )
