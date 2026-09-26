"""Boot-lane resilience (2026-06-13): the diagnostic / preview-probe /
render-probe / extract-trial queues used to run ONLY in a fire-once boot
daemon thread. A slow boot or worker recycle kills that thread before it
finishes, so a queued probe never emails (the same silent-daemon-death class
as the midnight preview send).

Fix: a scheduler INTERVAL job processes any UNCLAIMED queue entries on the
next tick, so a queued probe runs even when the boot thread died. Exactly-once
is preserved by the existing durable 'diag:' claim on code_test_sends — a
claim a prior run (boot OR interval) took blocks the other.

These tests pin the contract at the processor level (where the claim lives):
  * an unclaimed render-probe entry IS processed (sends a founder report)
    when the interval runner calls the processor — independent of the boot
    thread;
  * the claim prevents a double-run across boot + interval (the second call
    skips);
  * the shared boot-lane runner runs all four queues + emits a greppable
    [boot-lane] start/complete log.
"""
import account_diagnostics as ad


def _founder_render_runner(db, user):
    """Deterministic no-network render runner: a pile that folds, so the
    probe composes a real report without touching Gmail/Anthropic/Resend."""
    src, day = "bl-pile-1", "2026-06-20"
    marker = __import__("digest_safety_gate")._fold_marker(src, day)
    coming_up = [{"title": f"Item {i}", "start_time": f"{day} 09:00",
                  "gmail_id": src} for i in range(8)]
    html = (f'<html><body><div data-dn-fold="{marker}">From School: News'
            f'</div>' + "".join(f"<div>{e['title']}</div>" for e in coming_up)
            + "</body></html>")
    return {"html": html, "subject": "Probe", "coming_up": coming_up,
            "actions": []}


def test_interval_processor_runs_unclaimed_render_probe(temp_db, monkeypatch):
    """An unclaimed render-probe entry is processed by a direct processor
    call (what the interval runner does) — no boot thread required."""
    sent = []
    monkeypatch.setattr(
        ad, "RENDER_PROBE_QUEUE",
        (("bl-render-probe-test", "alixgrosbard@gmail.com"),))
    summary = ad.process_queued_render_probes(
        db=temp_db,
        send=lambda subj, body: (sent.append(subj) or
                                 {'id': 'render-probe-receipt-1'}),
        render_runner=_founder_render_runner)
    assert summary["sent"] == 1, summary
    assert len(sent) == 1
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'render_probe',
        'render-probe:bl-render-probe-test')
    assert row['send_status'] == 'sent'
    assert row['provider_message_id'] == 'render-probe-receipt-1'


def test_claim_blocks_double_run_across_boot_and_interval(temp_db, monkeypatch):
    """The durable claim makes the FIRST run (boot OR interval) win; the
    SECOND run skips, so a probe never double-sends."""
    sent = []
    monkeypatch.setattr(
        ad, "RENDER_PROBE_QUEUE",
        (("bl-render-probe-dup", "alixgrosbard@gmail.com"),))
    s = lambda subj, body: (sent.append(subj) or
                            {'id': 'render-probe-receipt-dup'})  # noqa: E731
    first = ad.process_queued_render_probes(
        db=temp_db, send=s, render_runner=_founder_render_runner)
    second = ad.process_queued_render_probes(
        db=temp_db, send=s, render_runner=_founder_render_runner)
    assert first["sent"] == 1
    assert second["sent"] == 0 and second["skipped"] == 1
    assert len(sent) == 1, "claim must prevent a double-send"
    row = temp_db.get_lifecycle_send(
        'founder', 'founder_ops', 'render_probe',
        'render-probe:bl-render-probe-dup')
    assert row['send_status'] == 'sent'
    assert row['provider_message_id'] == 'render-probe-receipt-dup'


def test_boot_lane_runner_runs_all_queues_with_log(temp_db, monkeypatch, capsys):
    """web_server._run_boot_lane_queues runs both remaining queue processors
    (general diagnostics + render-probe; the radar preview-probe + extract-trial
    lanes were removed with the Radar demolition) and emits a greppable
    [boot-lane] start + complete log. Each processor is monkeypatched to a no-op
    so the test is hermetic."""
    import web_server as ws

    calls = []
    for name in ("process_queued_diagnostics",
                 "process_queued_render_probes"):
        monkeypatch.setattr(ad, name,
                            (lambda n: (lambda *a, **k: calls.append(n)))(name))
    # Force both lane kill switches OFF so both lanes run. (conftest sets
    # ACCOUNT_DIAG_DISABLED + RENDER_PROBES_DISABLED globally to keep the boot
    # daemon off during route tests; this test exercises the lanes directly.)
    monkeypatch.delenv("RENDER_PROBES_DISABLED", raising=False)
    monkeypatch.delenv("ACCOUNT_DIAG_DISABLED", raising=False)

    ws._run_boot_lane_queues(label="interval")
    assert set(calls) == {
        "process_queued_diagnostics", "process_queued_render_probes"}
    out = capsys.readouterr().out
    assert "[boot-lane]" in out
    assert "interval" in out
