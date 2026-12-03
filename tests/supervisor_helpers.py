"""Process targets for test_supervisor.py (module level so the spawn start method can import them)."""

import queue as queue_module


def echo(stop_event, work, results):
    """Copy every message from ``work`` to ``results`` until stopped, like the real consumers do."""
    while not stop_event.is_set():
        try:
            message = work.get(timeout=0.2)
        except queue_module.Empty:
            continue
        results.put(message)


def ignore_stop(stop_event, work):
    """Never honours the stop event: forces the supervisor to kill it."""
    while True:
        try:
            work.get(timeout=0.2)
        except queue_module.Empty:
            continue
