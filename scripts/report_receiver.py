#!/usr/bin/env python3
"""A small receiver for scripts/report_upload.py: stores each zip under a new name, shows nothing back.

  python scripts/report_receiver.py [--dir reports] [--bind 127.0.0.1] [--port 8787] [--max-total-mb 2000]

It speaks plain HTTP and listens on this machine only by default: to take reports from the internet put it behind a
web server that does https (nginx, Caddy) and forwards to it. Limits: 50 MB a report, 20 reports an hour per sender
address, and a total size after which it refuses.
"""
import argparse
import secrets
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

MAX_BYTES = 50 * 1024 * 1024
PER_HOUR = 20


def make_server(folder, bind="127.0.0.1", port=8787, max_total=2000 * 1024 * 1024):
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    seen = {}

    class Handler(BaseHTTPRequestHandler):
        timeout = 60

        def _answer(self, code, text):
            body = text.encode()
            self.send_response(code)
            self.send_header("Content-Type", "text/plain")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            try:
                length = int(self.headers.get("Content-Length", ""))
            except ValueError:
                return self._answer(411, "length required")
            if not 0 < length <= MAX_BYTES:
                return self._answer(413, "too large")
            now = time.monotonic()
            sender = self.client_address[0]
            recent = [t for t in seen.get(sender, []) if now - t < 3600]
            if len(recent) >= PER_HOUR:
                return self._answer(429, "too many reports")
            if sum(p.stat().st_size for p in folder.glob("*.zip")) + length > max_total:
                return self._answer(507, "full")
            data = self.rfile.read(length)
            if len(data) != length or not data.startswith(b"PK"):
                return self._answer(400, "not a zip")
            seen[sender] = recent + [now]
            name = time.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(4)
            (folder / f"{name}.zip").write_bytes(data)
            return self._answer(200, name)

        def do_GET(self):
            return self._answer(404, "nothing here")

    return ThreadingHTTPServer((bind, port), Handler)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--dir", default="reports")
    ap.add_argument("--bind", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8787)
    ap.add_argument("--max-total-mb", type=int, default=2000)
    args = ap.parse_args(argv)
    server = make_server(args.dir, args.bind, args.port, args.max_total_mb * 1024 * 1024)
    print(f"reports go to {Path(args.dir).resolve()}; listening on {args.bind}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
