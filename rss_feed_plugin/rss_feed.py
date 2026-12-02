"""RSS feed server. Keeps the last ``rss_max_items`` notifications in memory and serves them on ``rss_port``."""

import datetime
import queue as queue_module
import threading
from collections import deque

from feedgen.feed import FeedGenerator
from flask import Flask, Response
from waitress import serve

import db
from logger import get_logger

logger = get_logger(__name__)

DEFAULT_MAX_ITEMS = 100


def _int_param(key, default, minimum, maximum):
    try:
        value = int(db.get_parameter(key) or default)
    except (TypeError, ValueError):
        value = default
    return min(maximum, max(minimum, value))


class RSSFeed:
    def __init__(self, queue, max_items=None):
        self.queue = queue
        self.max_items = max_items or _int_param(
            "rss_max_items", DEFAULT_MAX_ITEMS, 1, 10000
        )
        self.items = deque(maxlen=self.max_items)
        self.lock = threading.Lock()
        self.app = Flask(__name__)
        self.app.add_url_rule("/", "rss", self.serve_rss)

    def consume_forever(self):
        while True:
            try:
                notification = self.queue.get(timeout=1)
            except queue_module.Empty:
                continue
            except Exception as e:
                logger.error(f"Error reading RSS queue: {e!r}")
                continue
            self.add_item(notification)

    def add_item(self, notification):
        with self.lock:
            self.items.append((notification, datetime.datetime.now(datetime.UTC)))

    def build_feed(self):
        fg = FeedGenerator()
        fg.title("Vinted Notifications")
        fg.description("Latest items from Vinted matching your search queries")
        fg.link(href="https://www.vinted.com/")
        fg.language("en")
        with self.lock:
            entries = list(self.items)
        # feedgen prepends entries, so add oldest first to list newest first.
        for notification, published in entries:
            fe = fg.add_entry()
            fe.id(notification["url"])
            fe.guid(notification["url"], permalink=True)
            fe.title(notification.get("title") or "New Vinted item")
            fe.link(href=notification["url"])
            # feedgen escapes text content; no manual escaping needed.
            fe.description(notification.get("message") or "")
            if notification.get("photo_url"):
                fe.enclosure(notification["photo_url"], 0, "image/jpeg")
            fe.published(published)
        return fg.rss_str(pretty=False)

    def serve_rss(self):
        return Response(self.build_feed(), mimetype="application/rss+xml")

    def run(self, host="0.0.0.0"):
        port = _int_param("rss_port", 8080, 1, 65535)
        threading.Thread(target=self.consume_forever, daemon=True).start()
        logger.info(f"Starting RSS feed server on port {port}")
        serve(self.app, host=host, port=port, threads=2, ident=None)


def rss_feed_process(queue, host="0.0.0.0"):
    logger.info("RSS feed process started")
    try:
        RSSFeed(queue).run(host=host)
    except (KeyboardInterrupt, SystemExit):
        logger.info("RSS feed process stopped")
    except Exception:
        logger.exception("Error in RSS feed process")
