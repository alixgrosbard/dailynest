#!/usr/bin/env python3
"""Serve only the onboarding prototype and the approved brand asset directory."""

from __future__ import annotations

import argparse
import mimetypes
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlsplit


DESIGN_ROOT = Path(__file__).resolve().parent
BRAND_ROOT = DESIGN_ROOT.parents[1] / "static" / "brand"


class PrototypeHandler(BaseHTTPRequestHandler):
    server_version = "DailyNestPrototype/1.0"

    def do_GET(self) -> None:  # noqa: N802
        request_path = unquote(urlsplit(self.path).path)
        if request_path == "/":
            target = DESIGN_ROOT / "index.html"
        elif request_path.startswith("/static/brand/"):
            target = self._safe_child(BRAND_ROOT, request_path.removeprefix("/static/brand/"))
        else:
            target = self._safe_child(DESIGN_ROOT, request_path.lstrip("/"))

        if target is None or not target.is_file():
            self.send_error(HTTPStatus.NOT_FOUND, "Prototype file not found")
            return

        payload = target.read_bytes()
        mime, _ = mimetypes.guess_type(target.name)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", f"{mime or 'application/octet-stream'}; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'self' 'unsafe-inline' https://fonts.googleapis.com; font-src 'self' https://fonts.gstatic.com; img-src 'self' data:; script-src 'self'; connect-src 'none'; frame-src 'none'; object-src 'none'; base-uri 'none'; form-action 'none'")
        self.end_headers()
        self.wfile.write(payload)

    @staticmethod
    def _safe_child(root: Path, relative: str) -> Path | None:
        target = (root / relative).resolve()
        try:
            target.relative_to(root.resolve())
        except ValueError:
            return None
        return target

    def log_message(self, fmt: str, *args: object) -> None:
        print(f"{self.address_string()} - {fmt % args}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Serve the private DailyNest design prototype.")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args()
    server = ThreadingHTTPServer(("127.0.0.1", args.port), PrototypeHandler)
    print(f"DailyNest design preview: http://localhost:{args.port}/")
    print("Serving design/onboarding-boost and static/brand only. Press Ctrl+C to stop.")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
