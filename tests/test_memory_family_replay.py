import re
import shutil
import tempfile
import uuid
from html import unescape
from pathlib import Path

from current_engine_memory_replay import run_offline_replay
from oneshot_source_binding import _ref


def _root():
    return Path(tempfile.gettempdir()) / f"dailynest-family-{uuid.uuid4().hex}"


def _cleanup(root):
    for suffix in ("-baseline", "-memory"):
        shutil.rmtree(root.with_name(root.name + suffix), ignore_errors=True)
    shutil.rmtree(root, ignore_errors=True)


def test_family_event_memory_replay_preserves_range_and_avoids_duplicate():
    source = {
        "gmail_id": "synthetic-family-mail",
        "source_mailbox_user_id": "synthetic-mailbox",
        "source_timestamp": "2026-10-01 08:00:00",
        "subject": "Family schedule",
        "body": "Our whole family is invited to dinner on October 4 from 6:00 PM to 8:00 PM.",
    }
    fixture = {
        "user": {
            "email": "family-replay@example.com",
            "google_id": "family-replay-google",
            "display_name": "Synthetic Family",
            "timezone": "America/New_York",
        },
        "children": [
            {"name": "Maya", "school": "Synthetic School"},
            {"name": "Owen", "school": "Synthetic School"},
        ],
        "days": [
            {"as_of": "2026-10-01", "sources": [source]},
            {"as_of": "2026-10-02", "sources": []},
        ],
    }
    source_ref = _ref(
        fixture["user"]["email"], source["gmail_id"], "gmail", 0,
        source["body"],
    )

    def provider_factory(**request):
        prompt = "\n".join(
            str(message.get("content") or "")
            for message in request["call"].get("messages") or []
            if isinstance(message, dict)
        )
        if request["day"] == "2026-10-02":
            if request["arm"] == "baseline":
                return {
                    "summary": "No new source-backed items.", "events": [],
                    "action_items": [], "schedule_changes": [],
                    "items_to_bring": [], "coming_up": [],
                }
            fact = next((candidate for candidate in re.findall(
                r'\{[^{}]*"kind"\s*:\s*"event"[^{}]*\}', prompt, re.S)
                if 'memory_ref' in candidate), '')
            ref = re.search(r'"memory_ref"\s*:\s*"(mem_[^"]+)"', fact)
            item = re.search(r'"item_id"\s*:\s*"([^"]+)"', fact)
            revision = re.search(r'"revision"\s*:\s*(\d+)', fact)
            assert ref and item and revision, "day-two prompt omitted event identity"
            return {
                "summary": "The family event remains scheduled.",
                    "events": [{
                        "title": "Family dinner",
                        "child": "Family",
                        "source_kind": "memory",
                        "item_id": item.group(1),
                            "memory_ref": ref.group(1),
                            "memory_revision": int(revision.group(1)),
                }],
                "action_items": [], "schedule_changes": [],
                "items_to_bring": [], "coming_up": [],
                    "memory_decisions": {"reviewed_refs": [ref.group(1)], "mutations": []},
            }
        if request["arm"] == "baseline":
            return {
                "summary": "Family dinner scheduled.", "events": [],
                "action_items": [], "schedule_changes": [],
                "items_to_bring": [], "coming_up": [],
                "source_groups": [{"source_ref": source_ref,
                    "events": [{
                            "title": "Family dinner", "date": "2026-10-04",
                        "time": "6:00 PM", "end_time": "2026-10-04T20:00:00",
                        "child": "Family",
                        "source_evidence": {
                            "identity": "Our whole family is invited",
                            "date": "October 4", "time": "6:00 PM to 8:00 PM",
                        },
                    }], "action_items": []}],
            }
        return {
            "summary": "Family dinner scheduled.", "events": [],
            "action_items": [], "schedule_changes": [],
            "items_to_bring": [], "coming_up": [],
            "source_groups": [{"source_ref": source_ref,
                "events": [{
                    "title": "Family dinner", "date": "2026-10-04",
                    "time": "6:00 PM", "end_time": "2026-10-04T20:00:00",
                    "child": "Family",
                    "source_evidence": {
                        "identity": "Our whole family is invited",
                        "date": "October 4", "time": "6:00 PM to 8:00 PM",
                    },
                }], "action_items": []}],
        }

    root = _root()
    try:
        result = run_offline_replay(
            fixture, task_root=root, provider_factory=provider_factory,
            _portable_root=True,
        )
        memory = result["arms"]["memory"]
        day1 = memory["days"]["2026-10-01"]
        day2 = memory["days"]["2026-10-02"]
        assert day1["persistence"]["after"]["counts"]["pending_events"] == 1
        assert day1["evidence"]["source_coverage"]["status"] == "complete"
        assert day2["persistence"]["completed"] is True
        assert not day2["persistence"].get("error")
        assert day2["evidence"]["source_coverage"]["status"] == "complete"
        row = day2["parsed"]["events"][0]
        assert row["child"] == "Family"
        assert row["end_time"] == "2026-10-04T20:00:00"
        assert day2["persistence"]["after"]["counts"]["pending_events"] == 1
        rendered_html = (
            Path(memory["task_root"]) / "artifacts" /
            "2026-10-02-letter.html"
        ).read_text()
        visible = unescape(re.sub(r"<[^>]+>", " ", rendered_html))
        assert "6:00 PM" in visible
        assert "8:00 PM" in visible
    finally:
        _cleanup(root)
