"""The web process must become reachable before scheduler catch-up work.

Production incident, 2026-08-30: Render started gunicorn, but importing
``web_server`` synchronously ran the multi-user scheduler's full household
reload and catch-up scan.  The process therefore never finished importing
the WSGI app before Render's health-check deadline, leaving the service on
502 even when rolling back to a known-good release.
"""

import threading

import web_server as ws


def test_scheduler_boot_returns_while_initial_reload_is_still_running(monkeypatch):
    """A slow scheduler reload cannot hold the WSGI import path open."""
    entered = threading.Event()
    release = threading.Event()
    caller_done = threading.Event()
    launched = []

    def slow_scheduler_start():
        entered.set()
        release.wait(timeout=2)

    monkeypatch.setattr(ws, '_start_scheduler', slow_scheduler_start)

    def call_launcher():
        launched.append(ws._launch_scheduler_background())
        caller_done.set()

    caller = threading.Thread(target=call_launcher)
    caller.start()
    try:
        assert entered.wait(timeout=1), "the scheduler start must be dispatched"
        assert caller_done.wait(timeout=0.25), (
            "scheduler boot blocked the WSGI import path")
        assert launched[0].daemon is True
        assert launched[0].name == 'dailynest-scheduler-boot'
    finally:
        release.set()
        caller.join(timeout=1)
        for thread in launched:
            thread.join(timeout=1)
