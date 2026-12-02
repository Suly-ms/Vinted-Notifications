"""Entry point: prepares the database, starts the worker processes and supervises them."""

import multiprocessing
import os
import queue as queue_module
import secrets
import signal
import sys
import time

from logger import get_logger

logger = get_logger(__name__)

# Bind address for the web UI and the RSS server. The Docker image sets 0.0.0.0; keep loopback elsewhere.
BIND_HOST = os.environ.get("BIND_HOST", "127.0.0.1")
WEB_UI_PORT = int(os.environ.get("WEB_UI_PORT", "8000"))
MONITOR_INTERVAL_SECONDS = 5
PLUGIN_QUEUE_MAXSIZE = 1000
PLUGIN_STATUS_TTL_SECONDS = 5


# ---------------------------------------------------------------------------
# Process targets (module level so they can be pickled by the "spawn" start method)
# ---------------------------------------------------------------------------


def scraper_process(items_queue):
    """Scrape all queries, then sleep until the next cycle. Re-reads the refresh delay every cycle."""
    import core
    import db

    logger.info("Scrape process started")
    try:
        while True:
            started = time.monotonic()
            try:
                core.process_items(items_queue)
            except Exception:
                logger.exception("Error during scrape cycle")
            try:
                delay = max(10, int(db.get_parameter("query_refresh_delay") or 60))
            except Exception as e:
                logger.error(f"Could not read refresh delay, using 60s: {e!r}")
                delay = 60
            time.sleep(max(0.0, delay - (time.monotonic() - started)))
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scrape process stopped")


def item_extractor(items_queue, new_items_queue):
    import core

    logger.info("Item extractor process started")
    try:
        while True:
            try:
                core.clear_item_queue(items_queue, new_items_queue)
            except Exception:
                logger.exception("Error in item extractor")
                time.sleep(1)
    except (KeyboardInterrupt, SystemExit):
        logger.info("Item extractor process stopped")


def dispatcher_function(input_queue, rss_queue, ntfy_queue):
    """Copy each notification to the queues of the plugins that are currently running.

    Plugin queues are bounded: if a plugin cannot keep up, the newest notification is dropped and logged.
    """
    import db

    logger.info("Dispatcher process started")
    status, status_read_at = {"rss": False, "ntfy": False}, 0.0
    try:
        while True:
            try:
                notification = input_queue.get(timeout=1)
            except queue_module.Empty:
                continue
            try:
                if time.monotonic() - status_read_at > PLUGIN_STATUS_TTL_SECONDS:
                    params = db.get_all_parameters()
                    status = {
                        "rss": params.get("rss_process_running") == "True",
                        "ntfy": params.get("ntfy_process_running") == "True",
                    }
                    status_read_at = time.monotonic()
            except Exception as e:
                logger.error(f"Dispatcher could not read plugin status: {e!r}")
            for name, target in (("rss", rss_queue), ("ntfy", ntfy_queue)):
                if not status[name]:
                    continue
                try:
                    target.put_nowait(notification)
                except queue_module.Full:
                    logger.warning(f"{name} queue full, notification dropped")
    except (KeyboardInterrupt, SystemExit):
        logger.info("Dispatcher process stopped")


def web_ui_target(host, port):
    from web_ui_plugin.web_ui import web_ui_process

    web_ui_process(host, port)


def ntfy_target(queue):
    from ntfy_plugin.ntfy import ntfy_process

    ntfy_process(queue)


def rss_target(queue, host):
    from rss_feed_plugin.rss_feed import rss_feed_process

    rss_feed_process(queue, host)


# ---------------------------------------------------------------------------
# Supervision
# ---------------------------------------------------------------------------


class Supervisor:
    """Keeps core processes alive and starts/stops plugins according to the database flags."""

    def __init__(self):
        self.items_queue = multiprocessing.Queue()
        self.new_items_queue = multiprocessing.Queue()
        self.rss_queue = multiprocessing.Queue(maxsize=PLUGIN_QUEUE_MAXSIZE)
        self.ntfy_queue = multiprocessing.Queue(maxsize=PLUGIN_QUEUE_MAXSIZE)
        self.core_specs = {
            "scraper": (scraper_process, (self.items_queue,)),
            "item_extractor": (
                item_extractor,
                (self.items_queue, self.new_items_queue),
            ),
            "dispatcher": (
                dispatcher_function,
                (self.new_items_queue, self.rss_queue, self.ntfy_queue),
            ),
            "web_ui": (web_ui_target, (BIND_HOST, WEB_UI_PORT)),
        }
        self.plugin_specs = {
            "ntfy": (ntfy_target, (self.ntfy_queue,)),
            "rss": (rss_target, (self.rss_queue, BIND_HOST)),
        }
        self.processes = {}

    def _start(self, name, target, args):
        process = multiprocessing.Process(
            target=target, args=args, name=name, daemon=True
        )
        process.start()
        self.processes[name] = process

    def _stop(self, name):
        process = self.processes.pop(name, None)
        if process is not None and process.is_alive():
            process.terminate()
            process.join(timeout=10)
            if process.is_alive():
                process.kill()

    def _is_alive(self, name):
        process = self.processes.get(name)
        return process is not None and process.is_alive()

    def start_core(self):
        for name, (target, args) in self.core_specs.items():
            self._start(name, target, args)

    def check(self):
        import db

        for name, (target, args) in self.core_specs.items():
            if not self._is_alive(name):
                exitcode = (
                    self.processes[name].exitcode if name in self.processes else None
                )
                logger.error(f"Process {name} died (exit code {exitcode}), restarting")
                self._start(name, target, args)

        params = db.get_all_parameters()
        for name, (target, args) in self.plugin_specs.items():
            should_run = params.get(f"{name}_process_running") == "True"
            running = self._is_alive(name)
            if should_run and not running:
                if name in self.processes:
                    logger.error(f"Plugin {name} died, restarting")
                logger.info(f"Starting {name} process")
                self._start(name, target, args)
            elif not should_run and running:
                logger.info(f"Stopping {name} process")
                self._stop(name)
            elif not should_run:
                self.processes.pop(name, None)

    def stop_all(self):
        for name in list(self.processes):
            self._stop(name)


def ensure_web_ui_password():
    """Generate a one-off password when none is configured, and print it to stdout only (never to the log file)."""
    if os.environ.get("WEB_UI_PASSWORD"):
        return
    password = secrets.token_urlsafe(18)
    os.environ["WEB_UI_PASSWORD"] = password
    print(
        "\n"
        "WEB_UI_PASSWORD is not set. Generated a temporary password for this run:\n"
        f"    user: {os.environ.get('WEB_UI_USERNAME', 'admin')}\n"
        f"    password: {password}\n"
        "Set WEB_UI_PASSWORD to choose a permanent one.\n",
        flush=True,
    )


def main():
    import db

    multiprocessing.set_start_method("spawn", force=True)
    # docker stop sends SIGTERM: turn it into a clean shutdown.
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(0))

    ensure_web_ui_password()
    db.wait_for_db()
    db.run_migrations()

    # Plugins start according to their "auto start" setting.
    params = db.get_all_parameters()
    db.set_parameters(
        {
            "ntfy_process_running": params.get("ntfy_enabled", "False"),
            "rss_process_running": params.get("rss_enabled", "False"),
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
