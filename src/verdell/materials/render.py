"""A picture of active content (an HTML page, an SVG), made where it cannot do anything.

The one file is served from a throwaway local server that serves nothing else, under a Content-Security-Policy that
turns scripts, network access, frames, plugins and forms off (the browser engine enforces it). Headless Chromium runs
with a fresh profile, every host name mapped to nowhere, and a hard timeout, and takes a screenshot. Nothing opens on
screen. Scripts, or network access, are allowed only when Chris marked that material trusted.
"""

from __future__ import annotations

import http.server
import shutil
import subprocess
import tempfile
import threading
from pathlib import Path

RENDERABLE = ("text/html", "application/xhtml+xml", "image/svg+xml")
_BROWSERS = ("chromium", "chromium-browser", "google-chrome", "google-chrome-stable")


class RenderUnavailable(RuntimeError):
    pass


def policy(*, scripts: bool, network: bool) -> str:
    parts = ["sandbox" + (" allow-scripts" if scripts else ""), "default-src 'none'", "style-src 'unsafe-inline'",
             "img-src data:" + (" http: https:" if network else ""), "font-src data:",
             "script-src " + ("'unsafe-inline'" if scripts else "'none'"),
             "connect-src " + ("http: https:" if network else "'none'"), "frame-src 'none'", "object-src 'none'",
             "form-action 'none'", "base-uri 'none'"]
    return "; ".join(parts)


def render(data: bytes, media_type: str, out: Path, *, scripts: bool = False, network: bool = False,
           width: int = 1280, height: int = 800, timeout: int = 40) -> dict:
    browser = next((shutil.which(b) for b in _BROWSERS if shutil.which(b)), None)
    if browser is None:
        raise RenderUnavailable("no headless browser is installed to render it")
    csp = policy(scripts=scripts, network=network)

    class OneFile(http.server.BaseHTTPRequestHandler):
        def do_GET(self):  # noqa: N802
            if self.path.split("?")[0] != "/":
                self.send_error(404)
                return
            self.send_response(200)
            self.send_header("Content-Type", media_type)
            self.send_header("Content-Security-Policy", csp)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *args):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), OneFile)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    out.parent.mkdir(parents=True, exist_ok=True)
    try:
        with tempfile.TemporaryDirectory(prefix="verdell-render-") as profile:
            argv = [browser, "--headless=new", "--disable-gpu", "--no-first-run", "--no-default-browser-check",
                    f"--user-data-dir={profile}", "--disable-extensions", "--disable-sync",
                    "--disable-background-networking", "--disable-component-update", "--mute-audio",
                    f"--window-size={width},{height}", f"--screenshot={out}", "--hide-scrollbars",
                    "--virtual-time-budget=3000"]
            if not network:
                # Nothing resolves; the page's own server is reached by address. The policy above blocks the rest.
                argv.append("--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1")
            argv.append(f"http://127.0.0.1:{server.server_port}/")
            result = subprocess.run(argv, capture_output=True, text=True, timeout=timeout)
    finally:
        server.shutdown()
        server.server_close()
    if not out.is_file():
        raise RenderUnavailable(f"the renderer did not produce a picture ({(result.stderr or '').strip()[-200:]})")
    return {"scripts": scripts, "network": network, "policy": csp, "width": width, "height": height}
