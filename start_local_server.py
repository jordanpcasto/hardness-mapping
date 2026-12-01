"""
Test the web version on your own computer.

Open this file in IDLE and press F5 (or double-click it). It serves this
folder as a small local website and opens it in your browser. Keep the
window open while you use the page; close it (or press Ctrl+C) to stop.

Why: browsers only run the page's background engine when it is served like
a website, not when index.html is double-clicked.
"""
import http.server
import os
import socket
import socketserver
import threading
import webbrowser

FOLDER = os.path.dirname(os.path.abspath(__file__))


def free_port(start=8000):
    for port in range(start, start + 50):
        with socket.socket() as s:
            if s.connect_ex(("127.0.0.1", port)) != 0:
                return port
    raise RuntimeError("No free port found")


class Handler(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k):
        super().__init__(*a, directory=FOLDER, **k)

    def end_headers(self):
        self.send_header("Cache-Control", "no-store")     # always load the latest files
        super().end_headers()

    def log_message(self, *a):
        pass


Handler.extensions_map.update({".js": "application/javascript", ".py": "text/plain",
                               ".json": "application/json"})
port = free_port()
url = f"http://localhost:{port}/index.html"
with socketserver.ThreadingTCPServer(("127.0.0.1", port), Handler) as httpd:
    print(f"Serving the web version at {url}")
    print("Leave this window open while you use the page. Close it to stop.")
    threading.Timer(1.0, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
