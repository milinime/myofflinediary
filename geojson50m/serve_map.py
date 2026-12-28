#!/usr/bin/env python3
import sys
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

HOST = "0.0.0.0"
PORT = int(sys.argv[1]) if len(sys.argv) > 1 else 8000
WEB_DIR = Path(__file__).resolve().parent


def main():
    handler = partial(SimpleHTTPRequestHandler, directory=str(WEB_DIR))
    with ThreadingHTTPServer((HOST, PORT), handler) as server:
        print(f"Serving {WEB_DIR} on http://{HOST}:{PORT}/map.html")
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            print("\nServer stopped.")


if __name__ == "__main__":
    main()
