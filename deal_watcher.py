"""Entry point: prepares the database, starts the worker processes and supervises them.

Processes are stopped cooperatively with a ``multiprocessing.Event``. Killing a process that is inside
``Queue.get``/``Queue.put`` leaves the queue's internal lock held forever, so the replacement process would block
silently. When a process does end abnormally (crash, kill, stop timeout), every queue it touched is replaced and
every other process attached to those queues is restarted.
"""

import multiprocessing
import os
import queue as queue_module
import secrets
import signal
import sys
import time

from logger import get_logger

logger = get_logger(__name__)

# Bind address for the web UI. The Docker image sets 0.0.0.0; keep loopback elsewhere.
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
WEB_UI_PORT = int(os.environ.get("WEB_UI_PORT", "8000"))
MONITOR_INTERVAL_SECONDS = 5
PLUGIN_QUEUE_MAXSIZE = 1000
PLUGIN_STATUS_TTL_SECONDS = 2
STOP_TIMEOUT_SECONDS = 30


# ---------------------------------------------------------------------------
# Process targets (module level so they can be pickled by the "spawn" start method).
# Each one returns when ``stop_event`` is set and never exits while blocked on a queue.
# ---------------------------------------------------------------------------


def wait_next_cycle(stop_event, scrape_now, seconds):
    """Sleep until the next scrape: ``seconds`` elapsed, a scrape was requested, or the process is stopping."""
    deadline = time.monotonic() + seconds
    while not stop_event.is_set():
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return
        if scrape_now is not None and scrape_now.wait(min(1.0, remaining)):
            return
        if scrape_now is None:
            stop_event.wait(min(1.0, remaining))


def scraper_process(stop_event, scrape_now, items):
    """Scrape all queries, then wait for the next cycle or an immediate scrape request from the web UI.

    Re-reads the refresh delay every cycle.
    """
    import core
    import db

    logger.info("Scrape process started")
    while not stop_event.is_set():
        started = time.monotonic()
        if scrape_now.is_set():
            scrape_now.clear()
            logger.info("Immediate scrape requested")
        try:
            core.process_items(items, stop_event)
        except Exception:
            logger.exception("Error during scrape cycle")
        try:
            delay = max(10, int(db.get_parameter("query_refresh_delay") or 60))
        except Exception as e:
            logger.error(f"Could not read refresh delay, using 60s: {e!r}")
            delay = 60
        wait_next_cycle(stop_event, scrape_now, delay - (time.monotonic() - started))
    logger.info("Scrape process stopped")


def item_extractor(stop_event, items, new_items):
    import core

    logger.info("Item extractor process started")
    while not stop_event.is_set():
        try:
            core.clear_item_queue(items, new_items)
        except Exception:
            logger.exception("Error in item extractor")
            stop_event.wait(1)
    logger.info("Item extractor process stopped")


def dispatcher_function(stop_event, new_items, ntfy):
    """Copy each notification to the queues of the plugins that are currently running.

    Plugin queues are bounded: if a plugin cannot keep up, the notification is dropped and logged.
    """
    import db

    logger.info("Dispatcher process started")
    targets = {"ntfy": ntfy}
    status, status_read_at = dict.fromkeys(targets, False), 0.0
    while not stop_event.is_set():
        try:
            notification = new_items.get(timeout=1)
        except queue_module.Empty:
            continue
        try:
            if time.monotonic() - status_read_at > PLUGIN_STATUS_TTL_SECONDS:
                params = db.get_all_parameters()
                status = {
                    name: params.get(f"{name}_process_running") == "True"
                    for name in targets
                }
                status_read_at = time.monotonic()
        except Exception as e:
            logger.error(f"Dispatcher could not read plugin status: {e!r}")
        for name, target in targets.items():
            if not status[name]:
                continue
            try:
                target.put_nowait(notification)
            except queue_module.Full:
                logger.error(f"{name} queue full, notification dropped")
    logger.info("Dispatcher process stopped")


def web_ui_target(stop_event, host, port, scrape_now):
    from web_ui_plugin.web_ui import web_ui_process

    web_ui_process(host, port, stop_event, scrape_now)


def ntfy_target(stop_event, ntfy):
    from ntfy_plugin.ntfy import ntfy_process

    ntfy_process(ntfy, stop_event)


# ---------------------------------------------------------------------------
# Supervision
# ---------------------------------------------------------------------------


class ProcessSpec:
    """How to run one process: its target, the queues it reads/writes, extra positional args."""

    def __init__(self, target, reads=(), writes=(), extra_args=(), plugin=False):
        self.target = target
        self.reads = tuple(reads)
        self.writes = tuple(writes)
        self.extra_args = tuple(extra_args)
        self.plugin = plugin

    @property
    def queues(self):
        return self.reads + self.writes


class _Launcher:
    """Picklable callable running ``target(stop_event, *extra_args, **queues)`` in the child."""

    def __init__(self, target, extra_args):
        self.target = target
        self.extra_args = extra_args

    def __call__(self, stop_event, **queues):
        return self.target(stop_event, *self.extra_args, **queues)


def default_specs(scrape_now):
    """``scrape_now`` is a shared Event: the web UI sets it to make the scraper run immediately."""
    return {
        "scraper": ProcessSpec(
            scraper_process, writes=["items"], extra_args=(scrape_now,)
        ),
        "item_extractor": ProcessSpec(
            item_extractor, reads=["items"], writes=["new_items"]
        ),
        "dispatcher": ProcessSpec(
            dispatcher_function, reads=["new_items"], writes=["ntfy"]
        ),
        "web_ui": ProcessSpec(
            web_ui_target, extra_args=(BIND_HOST, WEB_UI_PORT, scrape_now)
        ),
        "ntfy": ProcessSpec(ntfy_target, reads=["ntfy"], plugin=True),
    }


QUEUE_MAXSIZES = {
    "items": 0,
    "new_items": 0,
    "ntfy": PLUGIN_QUEUE_MAXSIZE,
}


class Supervisor:
    """Keeps core processes alive and starts/stops plugins according to the database flags."""

    def __init__(
        self, specs=None, queue_maxsizes=None, stop_timeout=STOP_TIMEOUT_SECONDS
    ):
        self.scrape_now = multiprocessing.Event()
        self.specs = specs or default_specs(self.scrape_now)
        self.queue_maxsizes = queue_maxsizes or QUEUE_MAXSIZES
        self.stop_timeout = stop_timeout
        self.queues = {name: self._new_queue(name) for name in self.queue_maxsizes}
        self.processes = {}  # name -> (Process, Event)

    def _new_queue(self, name):
        return multiprocessing.Queue(maxsize=self.queue_maxsizes.get(name, 0))

    # -- single process ----------------------------------------------------

    def start(self, name):
        spec = self.specs[name]
        stop_event = multiprocessing.Event()
        process = multiprocessing.Process(
            target=_Launcher(spec.target, spec.extra_args),
            args=(stop_event,),
            kwargs={q: self.queues[q] for q in spec.queues},
            name=name,
            daemon=True,
        )
        process.start()
        self.processes[name] = (process, stop_event)

    def is_alive(self, name):
        entry = self.processes.get(name)
        return entry is not None and entry[0].is_alive()

    def stop(self, name):
        """Stop a process cooperatively. Returns True if it exited cleanly, i.e. its queues are intact."""
        entry = self.processes.pop(name, None)
        if entry is None:
            return True
        process, stop_event = entry
        stop_event.set()
        process.join(timeout=self.stop_timeout)
        if process.is_alive():
            logger.error(
                f"Process {name} did not stop within {self.stop_timeout}s, killing it"
            )
            process.kill()
            process.join(timeout=5)
        return process.exitcode == 0

    # -- queue recovery --------------------------------------------------

    def _recover(self, tainted):
        """Replace tainted queues and stop every running process attached to them. Returns the stopped names."""
        affected = set()
        pending = set(tainted)
        while pending:
            queue_name = pending.pop()
            for name, spec in self.specs.items():
                if queue_name in spec.queues and name in self.processes:
                    affected.add(name)
                    if not self.stop(name):
                        new = set(spec.queues) - tainted
                        tainted |= new
                        pending |= new
        for queue_name in tainted:
            logger.warning(f"Replacing queue '{queue_name}'; items in transit are lost")
            self.queues[queue_name] = self._new_queue(queue_name)
        return affected

    # -- periodic check --------------------------------------------------

    def start_core(self):
        for name, spec in self.specs.items():
            if not spec.plugin:
                self.start(name)

    def _plugins_wanted_from_db(self):
        import db

        params = db.get_all_parameters()
        return {
            name: params.get(f"{name}_process_running") == "True"
            for name, spec in self.specs.items()
            if spec.plugin
        }

    def check(self, plugin_wanted=None):
        """Restart dead processes and apply plugin start/stop requests."""
        if plugin_wanted is None:
            plugin_wanted = self._plugins_wanted_from_db()

        def wanted(name):
            return plugin_wanted.get(name, False) if self.specs[name].plugin else True

        tainted = set()
        for name, spec in self.specs.items():
            entry = self.processes.get(name)
            if entry is not None and not entry[0].is_alive():
                process, _ = self.processes.pop(name)
                level = logger.error if process.exitcode != 0 else logger.warning
                level(f"Process {name} exited (code {process.exitcode})")
                if process.exitcode != 0:
                    tainted |= set(spec.queues)
            if not wanted(name) and self.is_alive(name):
                logger.info(f"Stopping {name} process")
                if not self.stop(name):
                    tainted |= set(spec.queues)

        if tainted:
            self._recover(tainted)

        for name in self.specs:
            if wanted(name) and not self.is_alive(name):
                logger.info(f"Starting {name} process")
                self.start(name)

    def stop_all(self):
        entries = list(self.processes.items())
        for _, (_, stop_event) in entries:
            stop_event.set()
        deadline = time.monotonic() + self.stop_timeout
        for name, (process, _) in entries:
            process.join(timeout=max(0.1, deadline - time.monotonic()))
            if process.is_alive():
                logger.error(f"Process {name} did not stop in time, killing it")
                process.kill()
        self.processes.clear()


def bootstrap_admin_account():
    """On first start, give the first admin account the WEB_UI_USERNAME / WEB_UI_PASSWORD credentials.

    Later starts change nothing: passwords are managed in the web UI (and ``scripts/reset_password.py``). Without
    WEB_UI_PASSWORD, a password is generated and printed to stdout only (never to the log file).
    """
    import accounts
    import db

    username = os.environ.get("WEB_UI_USERNAME", "admin")
    password = os.environ.get("WEB_UI_PASSWORD") or ""
    generated = not password
    if generated:
        password = secrets.token_urlsafe(18)
    result = db.bootstrap_admin(username, accounts.hash_password(password))
    if result is None:
        return
    logger.info(f"Admin account {username!r} {result}")
    if generated:
        print(
            "\n"
            "WEB_UI_PASSWORD is not set. Generated a password for the admin account:\n"
            f"    user: {username}\n"
            f"    password: {password}\n"
            "Change it in My settings after logging in.\n",
            flush=True,
        )


def main():
    import db

    multiprocessing.set_start_method("spawn", force=True)
    # docker stop sends SIGTERM: turn it into a clean shutdown.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    db.wait_for_db()
    db.run_migrations()
    bootstrap_admin_account()

    # Plugins start according to their "auto start" setting.
    params = db.get_all_parameters()
    db.set_parameters(
        {
            "ntfy_process_running": params.get("ntfy_enabled", "False"),
        }
    )
    db.close_pool()

    supervisor = Supervisor()
    supervisor.start_core()
    logger.info(f"Web UI listening on http://{BIND_HOST}:{WEB_UI_PORT}")
    try:
        while True:
            try:
                supervisor.check()
            except Exception:
                logger.exception("Supervisor error")
            time.sleep(MONITOR_INTERVAL_SECONDS)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Shutting down")
    finally:
        supervisor.stop_all()
        logger.info("All processes terminated")


if __name__ == "__main__":
    main()
