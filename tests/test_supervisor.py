"""Regression tests for AUDIT D2: a consumer restarted after Stop/Start or after a crash must still receive."""

import multiprocessing
import queue
import time

import pytest
import supervisor_helpers as helpers

from vinted_notifications import ProcessSpec, Supervisor


@pytest.fixture(autouse=True, scope="module")
def spawn():
    multiprocessing.set_start_method("spawn", force=True)


def make_supervisor(target=helpers.echo, writes=("results",), stop_timeout=10):
    sup = Supervisor(
        specs={
            "consumer": ProcessSpec(
                target, reads=["work"], writes=list(writes), plugin=True
            )
        },
        queue_maxsizes={"work": 0, "results": 0},
        stop_timeout=stop_timeout,
    )
    return sup


def roundtrip(sup, message):
    sup.queues["work"].put(message)
    return sup.queues["results"].get(timeout=15)


def test_stop_start_cycles_keep_delivering():
    sup = make_supervisor()
    try:
        for cycle in range(3):
            sup.check({"consumer": True})
            assert sup.is_alive("consumer")
            time.sleep(0.5)  # let the consumer block inside Queue.get()
            assert roundtrip(sup, f"msg-{cycle}") == f"msg-{cycle}"
            sup.check({"consumer": False})
            assert not sup.is_alive("consumer")
    finally:
        sup.stop_all()


def test_killed_consumer_is_recovered_with_fresh_queues():
    sup = make_supervisor()
    try:
        sup.check({"consumer": True})
        time.sleep(0.5)
        old_work = sup.queues["work"]
        process, _ = sup.processes["consumer"]
        process.kill()  # dies while holding the queue's read lock
        process.join()

        sup.check({"consumer": True})
        assert sup.is_alive("consumer")
        assert sup.queues["work"] is not old_work
        assert roundtrip(sup, "after-crash") == "after-crash"
    finally:
        sup.stop_all()


def test_unresponsive_process_is_killed_and_its_queue_replaced():
    sup = make_supervisor(target=helpers.ignore_stop, writes=(), stop_timeout=1)
    try:
        sup.check({"consumer": True})
        time.sleep(0.5)
        old_work = sup.queues["work"]
        sup.check({"consumer": False})
        assert not sup.is_alive("consumer")
        assert sup.queues["work"] is not old_work
    finally:
        sup.stop_all()


def test_stop_all_is_clean():
    sup = make_supervisor()
    sup.check({"consumer": True})
    process, _ = sup.processes["consumer"]
    sup.stop_all()
    assert process.exitcode == 0
    with pytest.raises(queue.Empty):
        sup.queues["results"].get(timeout=0.1)


def test_wait_next_cycle_wakes_up_on_scrape_request():
    import threading

    from vinted_notifications import wait_next_cycle

    stop, scrape_now = threading.Event(), threading.Event()
    threading.Timer(0.3, scrape_now.set).start()
    started = time.monotonic()
    wait_next_cycle(stop, scrape_now, 30)
    assert time.monotonic() - started < 3

    started = time.monotonic()
    wait_next_cycle(stop, threading.Event(), 0.5)  # no request: full delay
    assert 0.4 < time.monotonic() - started < 3
