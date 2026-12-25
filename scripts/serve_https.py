#!/usr/bin/env python3
"""Tiny HTTPS file server that a Xiaomi cuco.plug.v3 will actually finish downloading from.

Two details mattered on real hardware:
  * HTTP/1.1 + `Connection: close` + an nginx-looking Server header.
  * THROTTLE: with default 16 KiB writes the plug reset the connection after the server
    had only pushed 81920 bytes (5 x 16384), and reported TLS/TCP Read Error -0x7100.
    Writing 4 KiB every 4 ms with TCP_NODELAY made a full 1.5 MB transfer finish.
    Slow device, big sender buffer: do not blast.

Usage (port 443 needs Administrator / root, or pick a high port for a dry run):
    python serve_https.py --root serve --cert ota-cert.pem --key ota-key.pem
Files are served relative to --root. The certificate must be self-signed with CN and SAN
iot-ota-cdn.io.mi.com (see make-cert.sh).
"""
from __future__ import annotations

import argparse
import http.server
import socket
import ssl
import time


class Handler(http.server.SimpleHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "nginx/1.24.0"
    sys_version = ""
    chunk_size = 4096
    chunk_delay = 0.004

    def setup(self):
        super().setup()
        try:
            self.connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        except OSError:
            pass

    def end_headers(self):
        self.send_header("Connection", "close")
        super().end_headers()

    def copyfile(self, source, outputfile):
        while True:
            buf = source.read(self.chunk_size)
            if not buf:
                break
            outputfile.write(buf)
            time.sleep(self.chunk_delay)

    def log_message(self, fmt, *args):
        # Client IP is deliberately omitted: request logs are safer to share that way.
        print(time.strftime("%H:%M:%S"), fmt % args, flush=True)

    def address_string(self):
        return self.client_address[0]


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default="serve", help="directory to serve")
    ap.add_argument("--port", type=int, default=443)
    ap.add_argument("--bind", default="0.0.0.0")
    ap.add_argument("--cert", default="ota-cert.pem")
    ap.add_argument("--key", default="ota-key.pem")
    ap.add_argument("--chunk", type=int, default=4096)
    ap.add_argument("--delay", type=float, default=0.004, help="seconds to sleep between chunks")
    args = ap.parse_args()

    Handler.chunk_size = args.chunk
    Handler.chunk_delay = args.delay

    import functools

    handler = functools.partial(Handler, directory=args.root)
    httpd = http.server.ThreadingHTTPServer((args.bind, args.port), handler)
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ctx.load_cert_chain(args.cert, args.key)
    httpd.socket = ctx.wrap_socket(httpd.socket, server_side=True)
    print(f"serving {args.root!r} over HTTPS on {args.bind}:{args.port} (chunk={args.chunk}, delay={args.delay}s)", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
