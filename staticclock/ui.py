"""Local StaticClock UI. Bind 127.0.0.1 only.

Process-local append-only gear. Click, AZ-OS hook, verify.
Companion advise still returns five fields and also clicks the gear.
Self-contained CSS. No CDN. No rollback endpoint.
"""

from __future__ import annotations

import errno
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.resources import files
from urllib.parse import urlparse

from staticclock import __version__
from staticclock.anchors import TOP_30
from staticclock.azos import AzosHook
from staticclock.engine import OUTPUT_FIELDS, StaticClock
from staticclock.timeline import NoRollbackError, Timeline
from staticclock.zones import list_timezones

LOOPBACK = frozenset({"127.0.0.1", "localhost", "::1"})
WEB = files("staticclock") / "web"
MIME = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
}

_GEAR = Timeline()


def reset_gear() -> None:
    """Test hook. Production UI never rewinds; tests may start a fresh process gear."""
    global _GEAR
    _GEAR = Timeline()


class Handler(BaseHTTPRequestHandler):
    server_version = "StaticClock/0.2.0"

    def log_message(self, fmt: str, *args: object) -> None:
        return

    def _send(self, status: int, body: bytes, content_type: str) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _json(self, status: int, obj: object) -> None:
        body = json.dumps(obj, indent=2, ensure_ascii=False).encode("utf-8")
        self._send(status, body, "application/json; charset=utf-8")

    def _read_json(self) -> dict:
        length = int(self.headers.get("Content-Length") or "0")
        raw = self.rfile.read(length) if length else b"{}"
        payload = json.loads(raw.decode("utf-8") or "{}")
        if not isinstance(payload, dict):
            raise ValueError("JSON object required")
        return payload

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in {"/", "/index.html"}:
            if _wants_json(self.headers.get("Accept")):
                self._json(200, _timeline_payload())
                return
            self._send(200, _index_html(), MIME[".html"])
            return
        if path == "/style.css":
            self._send(200, _web_bytes("style.css"), MIME[".css"])
            return
        if path == "/app.js":
            self._send(200, _web_bytes("app.js"), MIME[".js"])
            return
        if path == "/api/anchors":
            self._json(200, list(TOP_30))
            return
        if path == "/api/zones":
            self._json(200, list_timezones())
            return
        if path == "/api/timeline":
            self._json(200, _timeline_payload())
            return
        if path == "/api/timeslate":
            slate = _GEAR.timeslate()
            if slate is None:
                self._json(200, {"empty": True, "timeslate": None})
                return
            self._json(200, slate)
            return
        if path == "/api/hook":
            self._json(200, AzosHook(_GEAR).status())
            return
        self._json(404, {"error": "not found"})

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path in {"/api/rollback", "/api/rewind"}:
            self._json(400, {"error": "the gear does not rewind", "rollbacks": False})
            return
        try:
            payload = self._read_json()
        except (json.JSONDecodeError, ValueError):
            self._json(400, {"error": "JSON body required"})
            return

        if path == "/api/click":
            action = str(payload.get("action") or "")
            source = str(payload.get("source") or "local")
            try:
                tick = _GEAR.click(action, source=source)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            except NoRollbackError as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(
                200,
                {
                    "click": tick.to_dict(),
                    "clicks": _GEAR.to_list(),
                    "verify": _GEAR.verify().to_dict(),
                    "timeslate": _GEAR.timeslate(),
                },
            )
            return

        if path == "/api/hook":
            action = str(payload.get("action") or "")
            session = str(payload.get("session") or "")
            principle = str(payload.get("principle") or "")
            hook = AzosHook(_GEAR)
            try:
                tick = hook.record(action, session=session, principle=principle)
            except ValueError as exc:
                self._json(400, {"error": str(exc)})
                return
            self._json(
                200,
                {
                    "click": tick.to_dict(),
                    "clicks": _GEAR.to_list(),
                    "verify": _GEAR.verify().to_dict(),
                    "timeslate": _GEAR.timeslate(),
                    "hook": hook.status(),
                },
            )
            return

        if path == "/api/verify":
            self._json(200, _GEAR.verify().to_dict())
            return

        if path == "/api/advise":
            geo = str(payload.get("geo") or payload.get("anchor") or "")
            clock = StaticClock(timeline=_GEAR)
            try:
                advisory = clock.advise(geo)
                data = advisory.to_dict()
            finally:
                clock.forget()
            self._json(200, {k: data[k] for k in OUTPUT_FIELDS})
            return

        self._json(404, {"error": "not found"})


def _web_bytes(name: str) -> bytes:
    return (WEB / name).read_bytes()


def _index_html() -> bytes:
    raw = _web_bytes("index.html").decode("utf-8")
    return raw.replace("__VERSION__", __version__).encode("utf-8")


def _timeline_payload() -> dict:
    return {
        "clicks": _GEAR.to_list(),
        "length": len(_GEAR),
        "verify": _GEAR.verify().to_dict(),
        "timeslate": _GEAR.timeslate(),
    }


def _media_q(accept: str, media: str) -> float:
    for part in accept.split(","):
        bits = [bit.strip() for bit in part.split(";") if bit.strip()]
        if not bits or bits[0].lower() != media:
            continue
        quality = 1.0
        for bit in bits[1:]:
            if bit.lower().startswith("q="):
                try:
                    quality = float(bit.split("=", 1)[1])
                except ValueError:
                    quality = 0.0
        return quality
    return -1.0


def _wants_json(accept: str | None) -> bool:
    """JSON only when the client asks for it ahead of HTML."""
    header = accept or ""
    json_q = _media_q(header, "application/json")
    if json_q < 0:
        return False
    html_q = _media_q(header, "text/html")
    return json_q > html_q


def _open_url(host: str, port: int) -> str:
    if ":" in host:
        return f"http://[{host}]:{port}/"
    return f"http://{host}:{port}/"


# --- Port fallback (ARCH-001 port collisions) ---------------------------------
# The documented default port stays the first try. When the caller did not pick a
# port and the default is taken (EADDRINUSE on bind), bind the next free port in
# default..default+PORT_FALLBACK_SPAN directly (no connect_ex probe). An explicit
# --port never moves: it fails with an accurate "already in use" message.
PORT_FALLBACK_SPAN = 20


def port_in_use(exc: OSError) -> bool:
    return exc.errno == errno.EADDRINUSE or getattr(exc, "winerror", None) == 10048


def bind_with_fallback(factory, host: str, port: int, fallback: bool):
    """Call factory(host, candidate) which binds; return (server, bound_port).

    factory must raise OSError (or the app's own bind error) when the port is taken.
    """
    inner = factory

    def factory(h, p):  # noqa: F811 - adapt StaticClock's ValueError-wrapped EADDRINUSE
        try:
            return inner(h, p)
        except PortInUseError as exc:
            raise OSError(errno.EADDRINUSE, str(exc)) from exc

    port = int(port)
    if not fallback or port <= 0:
        return factory(host, port), port
    last_exc: OSError | None = None
    for candidate in range(port, min(port + PORT_FALLBACK_SPAN, 65535) + 1):
        try:
            return factory(host, candidate), candidate
        except OSError as exc:
            if not port_in_use(exc):
                raise
            last_exc = exc
    raise OSError(
        errno.EADDRINUSE,
        f"no free port in {port}-{min(port + PORT_FALLBACK_SPAN, 65535)} ({last_exc})",
    )


def cli_port_choice(port, default_port: int, argv=None, env_names=()):
    """Return (port, fallback). fallback is False when --port (or a port env var) was given."""
    # argv=None means the process arguments; pass the argv that argparse parsed.
    args = list(sys.argv[1:] if argv is None else argv)
    if any(a == "--port" or a.startswith("--port=") for a in args):
        return (default_port if port is None else int(port)), False
    for name in env_names:
        raw = (os.environ.get(name) or "").strip()
        if raw:
            try:
                return int(raw), False
            except ValueError:
                raise ValueError(f"{name} must be an integer port (got {raw!r}).") from None
    return (default_port if port is None else int(port)), True
# --- end port fallback --------------------------------------------------------


class PortInUseError(ValueError):
    """Port busy. Subclass of ValueError so existing callers keep catching ValueError."""

    errno = errno.EADDRINUSE


def make_server(host: str = "127.0.0.1", port: int = 8765) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError("StaticClock UI binds loopback only (127.0.0.1). Try: staticclock ui")
    try:
        return ThreadingHTTPServer((host, port), Handler)
    except OSError as exc:
        if exc.errno == errno.EADDRINUSE:
            raise PortInUseError(
                f"Port {port} is already in use (by StaticClock or another local app). "
                "Try: staticclock ui --port <other port>"
            ) from exc
        raise


def serve(host: str = "127.0.0.1", port: int = 8765, *, fallback: bool = False) -> None:
    requested_port = port
    try:
        httpd, _bound = bind_with_fallback(make_server, host, port, fallback)
    except OSError as exc:
        if port_in_use(exc) and isinstance(exc.__cause__, PortInUseError):
            raise exc.__cause__
        raise
    if int(httpd.server_address[1]) != int(requested_port):
        print(
            f"Port {requested_port} is already in use (by StaticClock or another local app); "
            f"using port {int(httpd.server_address[1])} instead.",
            flush=True,
        )
    bound_host, bound_port = httpd.server_address[:2]
    print(f"Open {_open_url(str(bound_host), int(bound_port))}", flush=True)
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nstopped")
    finally:
        httpd.server_close()
