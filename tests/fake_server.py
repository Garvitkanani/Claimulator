"""A stand-in for `llama-server`, started as a process of its own. It needs only the standard library.

    python fake_server.py PORT MODE

The first word of a question names the fault that this one question runs into.
"""

import json
import os
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MODE = sys.argv[2]


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(503 if MODE == "never-ready" else 200)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        mode = MODE if MODE == "silent" else body["messages"][1]["content"].split()[0]
        if self.headers["Authorization"] != f"Bearer {os.environ['LLAMA_API_KEY']}":
            return self.reply(401)
        if mode == "http-500":
            return self.reply(500)
        self.send_response(200)
        self.send_header("Transfer-Encoding", "chunked")
        self.end_headers()
        self.event({"choices": [{"delta": {"content": None}}]})
        if mode == "silent":
            time.sleep(60)
        self.event({"choices": [{"delta": {"content": "Hel"}}]})
        if mode == "dies":
            os._exit(1)
        if mode == "not-json":
            self.chunk("data: <html>oops</html>\n\n")
        if mode == "error-event":
            self.event({"error": {"message": "out of memory"}})
        self.event({"choices": [{"delta": {"content": "lo"}, "finish_reason": "stop"}]})
        self.event({"choices": [], "usage": {"prompt_tokens": 7}, "timings": {"cache_n": 3}})
        self.chunk("data: [DONE]\n\n")
        self.wfile.write(b"0\r\n\r\n")

    def reply(self, status):
        self.send_response(status)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def event(self, data):
        self.chunk(f"data: {json.dumps(data)}\n\n")

    def chunk(self, text):
        self.wfile.write(f"{len(text):x}\r\n{text}\r\n".encode())
        self.wfile.flush()


if MODE == "exits":
    sys.exit(1)
ThreadingHTTPServer.allow_reuse_address = False
ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
