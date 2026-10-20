"""JUDGE_RELEVANCE_RAILS_ENABLED — the root fix for the judge over-drop
incident (2026-08-02): three prompt rails correcting the over-firing drop
rules (week/session marker, JOIN/ACQUIRE vs the family's own program,
adult-or-personal vs parent-as-addressee).

HONESTY NOTE: a prompt change cannot be unit-tested offline — the model's
behavior under the rails is validated via /admin/judge/dry-run-live A/B
(flag off vs on, diff the drop sets) and the Haiku shadow machinery, not
here.

THE A/B GATE (reviewer-tightened, 2026-08-02 — the flag never flips
without all of these):
  1. Sample floor: ALL active users with items (&all=1), or at minimum the
     30 busiest via &sample=30 — never just the anchor titles.
  2. Hand-inspect the ENTIRE show->drop set (the only harmful direction).
     It must be EMPTY or every member individually justified.
  3. Pre-state a soft-marketing leak budget for newly-shown promos,
     measured over the whole sample — and include a cold
     "Fall X Registration Open!" specimen to measure the Rail 2 edge
     directly (a named activity in a marker title must NOT auto-show;
     Rail 1's cold-catalog test still governs it).
  Anchors that MUST flip to show: the 384-item class (Southampton Soccer,
  ODP Tryouts, Metro North pass for GCDS, required football equipment,
  Suzuki Wednesdays, Dance with Miss Rachel, Greatest Showman workshop,
  Storytime at the Pool) + the named casualties in the rails. Anchors that
  MUST remain drops: the mayoral fundraiser, "Raebo's Rooftop Bar & Grille
  Summerfest", news briefings ("AM: Budget vote..."), "Trauma and the
  Brain (Live CE)", "CBT Strategies for Suicide (Live CE)".
  OPERATIONAL: there is no per-request rails override — the ON arm means
  the global env var is on for the whole process. Run it in a quiet
  window, unset immediately after, and NEVER combine either arm with
  &execute=1.

What this file CAN pin is the plumbing:

  * OFF (default) = byte-identical system prompt, unchanged
    judge_prompt_version() -> pre-existing verdict-cache entries stay valid.
  * ON = rails present in the sent prompt, base constant untouched.
  * The cache hash changes when and ONLY when the rails are active: a
    rail-less cached verdict is never served under the rail prompt, and
    flipping back OFF restores the old hash so pre-rail entries are valid
    again.
  * The real call and the Haiku shadow send the IDENTICAL system prompt.
  * The rail text keeps its load-bearing clauses (the CE-webinar trap stays
    a drop; the cold-catalog drop survives; the named casualties are cited).
"""
import hashlib
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import judgment_layer as jl


class _Usage:
    input_tokens = 10
    output_tokens = 5


class _FakeResp:
    def __init__(self, text):
        self.content = [type("B", (), {"text": text})()]
        self.usage = _Usage()
        self.model = "m"


class _SeqClient:
    """Returns canned judge JSON per API call, in order. Captures kwargs."""
    def __init__(self, verdicts):
        self._texts = [json.dumps(v) for v in verdicts]
        self.calls = []

    class _M:
        def __init__(self, outer):
            self.o = outer

        def create(self, **kw):
            self.o.calls.append(kw)
            i = min(len(self.o.calls) - 1, len(self.o._texts) - 1)
            return _FakeResp(self.o._texts[i])

    @property
    def messages(self):
        return _SeqClient._M(self)


KIDS = [{"name": "Jack", "grade": "1", "school": "B", "camp": "Ramapo"}]
ENTITY = {"title": "Fall After School Classes Begin at ECFS",
          "date": "2026-09-08", "sender": "afterschool@ecfs.org",
          "subject": "Fall classes"}


def _v(rel="show", kids=("Jack",)):
    return {"relevance": rel, "relevance_confidence": 0.9, "audience": "kid",
            "kids": [{"name": k, "confidence": 0.95} for k in kids],
            "privacy_sensitive": False, "privacy_reason": "",
            "shared_label": "", "self_sufficient": True, "reasoning": "r"}


def _clear(monkeypatch):
    monkeypatch.delenv("JUDGE_RELEVANCE_RAILS_ENABLED", raising=False)
    monkeypatch.delenv("JUDGE_VERDICT_CACHE_ENABLED", raising=False)
    monkeypatch.delenv("JUDGE_HAIKU_SHADOW_ENABLED", raising=False)


# ---------------------------- prompt assembly ----------------------------

def test_off_active_prompt_is_byte_identical_to_base(monkeypatch):
    _clear(monkeypatch)
    assert jl.active_judge_prompt() == jl.JUDGE_SYSTEM_PROMPT
    assert "RELEVANCE RAILS" not in jl.active_judge_prompt()


def test_falsy_values_stay_off(monkeypatch):
    _clear(monkeypatch)
    for v in ("0", "false", "no", "off", "", "  "):
        monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", v)
        assert jl.active_judge_prompt() == jl.JUDGE_SYSTEM_PROMPT


def test_on_rails_present_and_base_constant_untouched(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    active = jl.active_judge_prompt()
    assert "RELEVANCE RAILS" in active
    assert jl.JUDGE_RELEVANCE_RAILS in active
    # The base constant itself is never mutated (flag off must stay pristine).
    assert "RELEVANCE RAILS" not in jl.JUDGE_SYSTEM_PROMPT
    # Rails ride BEFORE the final output instruction, which stays last.
    assert active.rstrip().endswith("Output the JSON object and nothing else.")
    assert active.index("RELEVANCE RAILS") \
        < active.index("Output the JSON object and nothing else.")


def test_on_keeps_every_base_rule(monkeypatch):
    # The rails ADD; they never remove or reorder existing prompt text.
    _clear(monkeypatch)
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    active = jl.active_judge_prompt()
    without_rails = active.replace(
        jl.JUDGE_RELEVANCE_RAILS + "\n\n", "", 1)
    assert without_rails == jl.JUDGE_SYSTEM_PROMPT


# ------------------------- cache-hash interaction -------------------------

def test_off_prompt_version_matches_pre_change_hash(monkeypatch):
    # Backward compatibility: with the flag off, the version is the hash of
    # the BASE prompt — exactly what pre-change builds stored — so existing
    # judge_verdict_cache rows stay valid across this deploy.
    _clear(monkeypatch)
    expected = hashlib.sha256(
        jl.JUDGE_SYSTEM_PROMPT.encode("utf-8")).hexdigest()[:16]
    assert jl.judge_prompt_version() == expected


def test_prompt_version_changes_iff_rails_active(monkeypatch):
    _clear(monkeypatch)
    v_off = jl.judge_prompt_version()
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    v_on = jl.judge_prompt_version()
    assert v_on != v_off
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "0")
    assert jl.judge_prompt_version() == v_off   # flip back restores exactly


def test_cache_never_serves_across_a_flag_flip(monkeypatch, tmp_path):
    """The subtle one: with the verdict cache ON, a verdict cached under the
    rail-less prompt must NOT be served while the rails are active (stale
    premise), and a rail verdict must not be served after rollback — but the
    ORIGINAL entry becomes valid again once the prompt bytes are back."""
    _clear(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "rails-cache.db"))
    monkeypatch.setenv("JUDGE_VERDICT_CACHE_ENABLED", "1")

    client = _SeqClient([_v("drop", ()), _v("show"), _v("show")])
    v1 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 1
    assert v1["relevance"] == "drop"            # the old prompt's verdict

    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    v2 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2               # MISS: rail-less entry not reused
    assert v2["relevance"] == "show"            # fresh rail-prompt verdict
    assert client.calls[1]["system"] != client.calls[0]["system"]

    # Same input under rails again: HIT on the rail-keyed entry.
    v3 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2
    assert v3["relevance"] == "show"

    # Rollback: the rail verdict is NOT served; the original entry is.
    monkeypatch.delenv("JUDGE_RELEVANCE_RAILS_ENABLED")
    v4 = jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    assert len(client.calls) == 2               # HIT on the pre-rail entry
    assert v4["relevance"] == "drop"


def test_cached_rows_store_the_active_prompt_version(monkeypatch, tmp_path):
    _clear(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "rails-pv.db"))
    monkeypatch.setenv("JUDGE_VERDICT_CACHE_ENABLED", "1")
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    client = _SeqClient([_v()])
    jl.judge_entity(ENTITY, KIDS, client, "m", user_id="family-a")
    from database import Database
    db = Database(db_path=str(tmp_path / "rails-pv.db"))
    with db._connection() as conn:
        rows = conn.execute(
            "SELECT prompt_version FROM judge_verdict_cache").fetchall()
    assert len(rows) == 1
    assert rows[0][0] == jl.judge_prompt_version()  # the rails-on version


# --------------------------- model-call plumbing ---------------------------

def test_off_model_receives_exact_base_prompt(monkeypatch):
    _clear(monkeypatch)
    client = _SeqClient([_v()])
    jl.judge_entity(ENTITY, KIDS, client, "m")
    assert client.calls[0]["system"] == jl.JUDGE_SYSTEM_PROMPT


def test_on_model_receives_rails(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    client = _SeqClient([_v()])
    jl.judge_entity(ENTITY, KIDS, client, "m")
    assert jl.JUDGE_RELEVANCE_RAILS in client.calls[0]["system"]


def test_shadow_gets_identical_system_prompt(monkeypatch, tmp_path):
    _clear(monkeypatch)
    monkeypatch.setenv("DATABASE_PATH", str(tmp_path / "rails-shadow.db"))
    monkeypatch.setenv("JUDGE_RELEVANCE_RAILS_ENABLED", "1")
    monkeypatch.setenv("JUDGE_HAIKU_SHADOW_ENABLED", "1")
    monkeypatch.setattr(jl, "_shadow_should_sample", lambda: True)
    client = _SeqClient([_v(), _v()])
    jl.judge_entity(ENTITY, KIDS, client, "m")
    assert len(client.calls) == 2               # real + shadow
    assert client.calls[0]["system"] == client.calls[1]["system"]
    assert jl.JUDGE_RELEVANCE_RAILS in client.calls[1]["system"]


def test_flag_helper_fail_opens_off(monkeypatch):
    _clear(monkeypatch)
    monkeypatch.setattr(jl.os.environ, "get",
                        lambda *a, **k: (_ for _ in ()).throw(RuntimeError()))
    assert jl.relevance_rails_enabled() is False


# ----------------------- rail text: load-bearing clauses -----------------------
# The model's obedience can't be asserted offline, but the text the reviewer
# signed off on can be — gut a clause and these fail.

def test_rails_override_clause_present():
    assert "THE RAIL WINS" in jl.JUDGE_RELEVANCE_RAILS


def test_rail1_family_cosignal_and_cold_catalog():
    r = jl.JUDGE_RELEVANCE_RAILS
    assert "family co-signal" in r
    assert "COLD CATALOG" in r or "cold catalog" in r
    # The specific premise being corrected is cited so the supersession is
    # unambiguous to the model.
    assert "register for the fall" in r
    assert "EVEN to your OWN" in r
    # The words-alone clause (the generator of the 384-item class).
    assert "never the reason to drop" in " ".join(r.split()).lower()


def test_rail2_whole_title_marker_and_casualties():
    r = jl.JUDGE_RELEVANCE_RAILS
    assert "ENTIRE TITLE" in r
    assert "Flag Football League Season Begins" in r
    assert "Cheers and Tears" in r
    assert "Explorers: Woodworking" in r


def test_rail3_addressee_vs_subject_and_ce_trap_stays_a_drop():
    r = jl.JUDGE_RELEVANCE_RAILS
    assert "ADDRESSEE" in r and "SUBJECT" in r
    # The CE-webinar trap (kid TOPIC, parent's profession) must remain a drop.
    assert "Live CE" in r
    assert "continuing education: drop" in r
    # Genuinely adult content examples stay named as drops.
    flat = " ".join(r.split()).lower()
    assert "political fundraiser" in flat
    assert "general-news briefing" in flat
