"""Run a WSGI app with waitress until a stop event is set."""

import threading

from waitress.server import create_server


def serve_until(app, host, port, stop_event=None, threads=4):
    """Serve ``app`` until ``stop_event`` is set (forever if it is None)."""
    server = create_server(app, host=host, port=port, threads=threads, ident=None)
    if stop_event is None:
        server.run()
        return
    thread = threading.Thread(target=server.run, name="waitress", daemon=True)
    thread.start()
    stop_event.wait()
    server.close()
    thread.join(timeout=5)
