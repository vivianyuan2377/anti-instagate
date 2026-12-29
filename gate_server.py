#!/usr/bin/env python3
"""Instagram Gate local daemon: Web/PAC server (127.0.0.1:8765) + HTTPS/HTTP Proxy (127.0.0.1:8766).

- Works system-wide across Chrome, Chrome Incognito, Safari, Safari Private, Arc, Brave, Edge, Firefox.
- When LOCKED:
  - Intercepts instagram.com / *.instagram.com / ig.me and redirects top-level navigations straight
    to the 100-word typing gate (seamlessly in-tab when local name-constrained leaf cert is present,
    or via automatic gate popup in --no-ca mode).
  - Blocks all Instagram API/CDN subresources immediately.
- When UNLOCKED (3 minutes):
  - Transparent raw TCP pass-through to Instagram — ZERO TLS decryption or traffic inspection.
  - Tracks all active Instagram TCP tunnels and immediately aborts every socket the instant the
    3-minute timer expires (or when Lock Now is clicked).
- All non-Instagram websites go DIRECT via PAC and never touch this proxy.
"""

from __future__ import annotations

import argparse
import asyncio
import html
import json
import logging
import os
import signal
import ssl
import subprocess
import sys
import time
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote, urlparse

from gate_core import (
    GateState,
    clean_host,
    is_gated_host,
    is_instagram_navigable_host,
    is_instagram_primary_web_host,
    sanitize_next_url,
)
from quiz_client import QuestionAlreadyAnsweredError, QuizClientError

LOGGER = logging.getLogger("instagram-gate")

DEFAULT_WEB_PORT = int(os.environ.get("IG_GATE_WEB_PORT", "8765"))
DEFAULT_PROXY_PORT = int(os.environ.get("IG_GATE_PROXY_PORT", "8766"))
MAX_HEADER_BYTES = 32 * 1024
MAX_BODY_BYTES = 64 * 1024
READ_TIMEOUT = 10.0

MIME_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".js": "application/javascript; charset=utf-8",
    ".svg": "image/svg+xml",
    ".png": "image/png",
    ".ico": "image/x-icon",
    ".json": "application/json; charset=utf-8",
}


def build_pac_script(proxy_port: int) -> str:
    """Return classic ES5 PAC script (compatible with Safari CFNetwork, Chrome, Firefox)."""
    return (
        "function FindProxyForURL(url, host) {\n"
        "  var h = (host || '').toLowerCase();\n"
        "  if (h.charAt(h.length - 1) === '.') {\n"
        "    h = h.slice(0, -1);\n"
        "  }\n"
        "  if (h === 'instagram.com' || dnsDomainIs(h, '.instagram.com') ||\n"
        "      h === 'cdninstagram.com' || dnsDomainIs(h, '.cdninstagram.com') ||\n"
        "      h === 'ig.me' || dnsDomainIs(h, '.ig.me') ||\n"
        "      shExpMatch(h, 'instagram.*.fbcdn.net')) {\n"
        f"    return 'PROXY 127.0.0.1:{proxy_port}';\n"
        "  }\n"
        "  return 'DIRECT';\n"
        "}\n"
    )


def build_redirect_bridge_html(gate_url: str) -> bytes:
    """Self-contained instant redirect page (works cleanly even with Instagram's Service Worker)."""
    escaped_attr = html.escape(gate_url, quote=True)
    js_url = json.dumps(gate_url)
    page = f"""<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="refresh" content="0;url={escaped_attr}">
  <title>Instagram Gate — Locked</title>
  <style>
    body {{
      margin: 0; min-height: 100vh; display: grid; place-items: center;
      background: #0b0d12; color: #e6e9f0;
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
    }}
    .card {{
      text-align: center; padding: 28px 32px; border-radius: 14px;
      background: #141822; border: 1px solid #262d3d; max-width: 420px;
    }}
    a {{ color: #7dd3fc; text-decoration: none; font-weight: 600; }}
  </style>
  <script>window.location.replace({js_url});</script>
</head>
<body>
  <div class="card">
    <p>Instagram is locked. Redirecting to your 100-word typing gate&hellip;</p>
    <p><a href="{escaped_attr}">Continue to Instagram Gate</a></p>
  </div>
</body>
</html>
"""
    return page.encode("utf-8")


async def read_http_head(
    reader: asyncio.StreamReader, timeout: float = READ_TIMEOUT
) -> tuple[str, dict[str, str], bytes] | None:
    """Read HTTP/1.x request line and headers. Returns (request_line, headers_lower, raw_head)."""
    try:
        raw = await asyncio.wait_for(reader.readuntil(b"\r\n\r\n"), timeout=timeout)
    except (
        asyncio.IncompleteReadError,
        asyncio.LimitOverrunError,
        asyncio.TimeoutError,
        ConnectionError,
        ssl.SSLError,
        OSError,
    ):
        return None

    if len(raw) > MAX_HEADER_BYTES:
        return None

    text = raw.decode("latin-1", errors="replace")
    lines = text.split("\r\n")
    if not lines or not lines[0]:
        return None

    request_line = lines[0]
    headers: dict[str, str] = {}
    for line in lines[1:]:
        if not line:
            break
        if ":" in line:
            k, v = line.split(":", 1)
            key = k.strip().lower()
            val = v.strip()
            if key in headers:
                headers[key] = f"{headers[key]}, {val}"
            else:
                headers[key] = val
    return request_line, headers, raw


async def upgrade_server_stream_to_tls(
    writer: asyncio.StreamWriter, ssl_ctx: ssl.SSLContext, timeout: float = 5.0
) -> None:
    """Upgrade an already-accepted client StreamWriter to server-side TLS."""
    if hasattr(writer, "start_tls"):
        await asyncio.wait_for(
            writer.start_tls(ssl_ctx, ssl_handshake_timeout=timeout),
            timeout=timeout + 1.0,
        )
        return

    # Fallback for Python < 3.11
    loop = asyncio.get_running_loop()
    protocol = writer._protocol  # type: ignore[attr-defined]
    await writer.drain()
    new_transport = await asyncio.wait_for(
        loop.start_tls(
            writer.transport,
            protocol,
            ssl_ctx,
            server_side=True,
            ssl_handshake_timeout=timeout,
        ),
        timeout=timeout + 1.0,
    )
    writer._transport = new_transport  # type: ignore[attr-defined]
    protocol._replace_transport(new_transport)


def is_top_level_html_navigation(method: str, path: str, headers: dict[str, str]) -> bool:
    """Heuristic to distinguish user page navigation from background XHR/API/media requests."""
    if method.upper() not in ("GET", "HEAD"):
        return False

    sec_dest = headers.get("sec-fetch-dest", "").lower().strip()
    if sec_dest:
        return sec_dest == "document"

    sec_mode = headers.get("sec-fetch-mode", "").lower().strip()
    if sec_mode and sec_mode != "navigate":
        return False

    lower_path = path.lower()
    api_prefixes = ("/api/", "/graphql", "/ajax/", "/logging/", "/static/", "/qp/", "/push/")
    if lower_path.startswith(api_prefixes):
        return False

    accept = headers.get("accept", "").lower()
    return "text/html" in accept or "*/*" in accept or not accept


class InstagramGateDaemon:
    """Runs both the local Gate Web/PAC server and the local Instagram Proxy server."""

    def __init__(
        self,
        state: GateState,
        static_dir: Path,
        web_port: int = DEFAULT_WEB_PORT,
        proxy_port: int = DEFAULT_PROXY_PORT,
        cert_file: Path | None = None,
        key_file: Path | None = None,
        enable_notifications: bool = True,
        enable_auto_open_fallback: bool = True,
    ) -> None:
        self.state = state
        self.static_dir = static_dir.resolve()
        self.web_port = web_port
        self.proxy_port = proxy_port
        self.enable_notifications = enable_notifications
        self.enable_auto_open_fallback = enable_auto_open_fallback

        self.ssl_ctx: ssl.SSLContext | None = self._load_tls_context(cert_file, key_file)
        self.active_tunnels: set[asyncio.BaseTransport] = set()
        self._state_changed = asyncio.Event()
        self._last_popup_mono: float = 0.0
        self._web_server: asyncio.AbstractServer | None = None
        self._proxy_server: asyncio.AbstractServer | None = None
        self._watcher_task: asyncio.Task[None] | None = None
        self._stopping = False

    def _load_tls_context(
        self, cert_file: Path | None, key_file: Path | None
    ) -> ssl.SSLContext | None:
        if cert_file is None or key_file is None:
            certs_dir = self.state.config_dir / "certs"
            cert_file = certs_dir / "leaf.crt"
            key_file = certs_dir / "leaf.key"
        if not cert_file.exists() or not key_file.exists():
            LOGGER.info("Local TLS cert not present (%s); running in fallback popup mode.", cert_file)
            return None
        try:
            ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            ctx.load_cert_chain(certfile=str(cert_file), keyfile=str(key_file))
            ctx.set_alpn_protocols(["http/1.1"])
            LOGGER.info("Loaded local Instagram-only TLS certificate: %s", cert_file)
            return ctx
        except Exception as exc:
            LOGGER.warning("Could not load TLS certificate (%s); using fallback popup mode.", exc)
            return None

    @property
    def ca_enabled(self) -> bool:
        return self.ssl_ctx is not None

    def _notify_macos(self, title: str, message: str) -> None:
        if not self.enable_notifications or sys.platform != "darwin":
            return
        safe_title = title.replace("\\", "\\\\").replace('"', '\\"')
        safe_msg = message.replace("\\", "\\\\").replace('"', '\\"')
        script = f'display notification "{safe_msg}" with title "{safe_title}"'
        try:
            subprocess.Popen(
                ["/usr/bin/osascript", "-e", script],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def _maybe_open_gate_browser(self) -> None:
        """In --no-ca fallback mode, pop open the local gate page (debounced)."""
        if not self.enable_auto_open_fallback or sys.platform != "darwin":
            return
        now = time.monotonic()
        if now - self._last_popup_mono < 8.0:
            return
        self._last_popup_mono = now
        gate_url = f"http://127.0.0.1:{self.web_port}/"
        try:
            subprocess.Popen(
                ["/usr/bin/open", gate_url],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except OSError:
            pass

    def terminate_all_tunnels(self) -> int:
        """Immediately abort every active Instagram TCP tunnel."""
        snapshot = list(self.active_tunnels)
        self.active_tunnels.clear()
        closed = 0
        for transport in snapshot:
            try:
                if not transport.is_closing():
                    transport.abort()
                    closed += 1
            except Exception:
                pass
        if closed:
            LOGGER.info("Terminated %d active Instagram tunnel socket(s).", closed)
        return closed

    async def start(self) -> None:
        self._stopping = False
        self._web_server = await asyncio.start_server(
            self._handle_web_client, host="127.0.0.1", port=self.web_port
        )
        self._proxy_server = await asyncio.start_server(
            self._handle_proxy_client, host="127.0.0.1", port=self.proxy_port
        )
        # Update actual bound ports (helpful when port=0 is passed in automated tests).
        if self._web_server.sockets:
            self.web_port = self._web_server.sockets[0].getsockname()[1]
        if self._proxy_server.sockets:
            self.proxy_port = self._proxy_server.sockets[0].getsockname()[1]

        self._watcher_task = asyncio.create_task(self._expiry_watcher())
        LOGGER.info(
            "Instagram Gate running — Web/PAC: http://127.0.0.1:%d | Proxy: 127.0.0.1:%d | In-tab TLS redirect: %s",
            self.web_port,
            self.proxy_port,
            "ON" if self.ca_enabled else "OFF (fallback popup mode)",
        )

    async def stop(self) -> None:
        self._stopping = True
        self._state_changed.set()
        if self._watcher_task is not None:
            self._watcher_task.cancel()
            try:
                await self._watcher_task
            except asyncio.CancelledError:
                pass
            self._watcher_task = None

        self.terminate_all_tunnels()

        for srv in (self._web_server, self._proxy_server):
            if srv is not None:
                srv.close()
                await srv.wait_closed()
        self._web_server = None
        self._proxy_server = None

    async def _expiry_watcher(self) -> None:
        """Monitors the 3-minute unlock timer and severs active Instagram tunnels immediately on expiry."""
        was_unlocked = False
        while not self._stopping:
            rem = self.state.remaining_seconds()
            if rem > 0.0:
                was_unlocked = True
                if (
                    self.state.unlock_duration_seconds >= 60.0
                    and rem <= 30.0
                    and not self.state.warned_30s
                ):
                    self.state.warned_30s = True
                    self._notify_macos(
                        "Instagram Gate",
                        "30 seconds left before Instagram locks again.",
                    )
                sleep_for = min(0.5, rem)
                self._state_changed.clear()
                try:
                    await asyncio.wait_for(self._state_changed.wait(), timeout=sleep_for)
                except asyncio.TimeoutError:
                    pass
            else:
                if was_unlocked:
                    was_unlocked = False
                    self.state.lock_now()
                    self.terminate_all_tunnels()
                    LOGGER.info("Unlock timer expired — Instagram is LOCKED again.")
                    self._notify_macos(
                        "Instagram Gate",
                        "3 minutes are up. Instagram is locked again.",
                    )
                self._state_changed.clear()
                await self._state_changed.wait()

    # -------------------------------------------------------------------------
    # Local Web UI + API + PAC Server (127.0.0.1:8765)
    # -------------------------------------------------------------------------

    def _is_valid_local_origin(self, headers: dict[str, str]) -> bool:
        """Block cross-origin CSRF requests from arbitrary websites to our localhost API."""
        allowed_hosts = {
            f"127.0.0.1:{self.web_port}",
            f"localhost:{self.web_port}",
        }
        host_hdr = headers.get("host", "").strip().lower()
        if host_hdr and host_hdr not in allowed_hosts:
            return False

        origin = headers.get("origin", "").strip().lower()
        if origin:
            if origin not in {f"http://{h}" for h in allowed_hosts}:
                return False

        sec_fetch_site = headers.get("sec-fetch-site", "").strip().lower()
        if sec_fetch_site and sec_fetch_site not in {"same-origin", "none"}:
            return False

        return True

    async def _send_http_response(
        self,
        writer: asyncio.StreamWriter,
        status: int,
        reason: str,
        body: bytes,
        content_type: str = "text/plain; charset=utf-8",
        extra_headers: dict[str, str] | None = None,
        head_only: bool = False,
    ) -> None:
        hdrs = {
            "Content-Type": content_type,
            "Content-Length": str(len(body)),
            "Cache-Control": "no-store, no-cache, must-revalidate",
            "X-Content-Type-Options": "nosniff",
            "Connection": "close",
        }
        if extra_headers:
            hdrs.update(extra_headers)
        lines = [f"HTTP/1.1 {status} {reason}"] + [f"{k}: {v}" for k, v in hdrs.items()]
        payload = ("\r\n".join(lines) + "\r\n\r\n").encode("latin-1")
        if not head_only:
            payload += body
        writer.write(payload)
        await writer.drain()

    async def _send_json(
        self, writer: asyncio.StreamWriter, status: int, data: dict[str, Any]
    ) -> None:
        reason = {
            200: "OK",
            400: "Bad Request",
            403: "Forbidden",
            404: "Not Found",
            405: "Method Not Allowed",
            409: "Conflict",
            500: "Internal Server Error",
            502: "Bad Gateway",
        }.get(status, "OK")
        body = json.dumps(data).encode("utf-8")
        await self._send_http_response(
            writer, status, reason, body, content_type="application/json; charset=utf-8"
        )

    async def _handle_web_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            head = await read_http_head(reader)
            if head is None:
                return
            request_line, headers, _ = head
            parts = request_line.split(" ")
            if len(parts) < 2:
                await self._send_json(writer, 400, {"error": "Malformed HTTP request."})
                return
            method, target = parts[0].upper(), parts[1]
            parsed = urlparse(target)
            path = parsed.path

            # PAC endpoint (must be accessible by browsers & macOS CFNetwork directly)
            if path == "/proxy.pac" and method in ("GET", "HEAD"):
                pac_bytes = build_pac_script(self.proxy_port).encode("utf-8")
                await self._send_http_response(
                    writer,
                    200,
                    "OK",
                    pac_bytes,
                    content_type="application/x-ns-proxy-autoconfig",
                    extra_headers={"Cache-Control": "no-cache"},
                    head_only=(method == "HEAD"),
                )
                return

            # Static UI assets
            if method in ("GET", "HEAD") and (path == "/" or path.startswith("/static/")):
                rel = "index.html" if path == "/" else path[len("/static/") :]
                candidate = (self.static_dir / rel).resolve()
                if (
                    candidate != self.static_dir
                    and self.static_dir in candidate.parents
                    and candidate.is_file()
                ):
                    ctype = MIME_TYPES.get(candidate.suffix.lower(), "application/octet-stream")
                    data = candidate.read_bytes()
                    await self._send_http_response(
                        writer,
                        200,
                        "OK",
                        data,
                        content_type=ctype,
                        extra_headers={
                            "X-Frame-Options": "DENY",
                            "Content-Security-Policy": (
                                "default-src 'self'; style-src 'self'; script-src 'self'; "
                                "img-src 'self' data:; frame-ancestors 'none';"
                            ),
                        },
                        head_only=(method == "HEAD"),
                    )
                    return
                await self._send_json(writer, 404, {"error": "Not found."})
                return

            # API routes
            if path == "/api/status" and method == "GET":
                self.state.reload_config_if_changed()
                await self._send_json(
                    writer, 200, self.state.status_payload(ca_enabled=self.ca_enabled)
                )
                return

            if path == "/api/challenge" and method == "GET":
                if not self._is_valid_local_origin(headers):
                    await self._send_json(writer, 403, {"error": "Forbidden origin."})
                    return
                self.state.reload_config_if_changed()
                next_question = None
                unanswered_count = 0
                load_error = ""
                if self.state.quiz_enabled:
                    try:
                        next_question, unanswered_count = await asyncio.to_thread(
                            self.state.quiz_client.fetch_next_question
                        )
                    except QuizClientError as exc:
                        LOGGER.warning("Failed to fetch Quiz Queue question: %s", exc)
                        load_error = str(exc)

                payload = self.state.issue_challenge(
                    question=next_question,
                    quiz_unanswered_count=unanswered_count,
                    quiz_load_error=load_error,
                )
                payload["locked"] = not self.state.is_unlocked()
                payload["remaining_seconds"] = round(self.state.remaining_seconds(), 2)
                await self._send_json(writer, 200, payload)
                return

            if path in ("/api/unlock", "/api/lock", "/api/statement", "/api/statement/reset"):
                if method != "POST":
                    await self._send_json(writer, 405, {"error": "Method not allowed."})
                    return
                if not self._is_valid_local_origin(headers):
                    await self._send_json(writer, 403, {"error": "Forbidden cross-origin request."})
                    return

                content_length = int(headers.get("content-length", "0") or "0")
                if content_length < 0 or content_length > MAX_BODY_BYTES:
                    await self._send_json(writer, 400, {"error": "Invalid request size."})
                    return

                raw_body = b""
                if content_length > 0:
                    raw_body = await asyncio.wait_for(
                        reader.readexactly(content_length), timeout=READ_TIMEOUT
                    )
                body_json: dict[str, Any] = {}
                if raw_body:
                    try:
                        body_json = json.loads(raw_body.decode("utf-8"))
                    except json.JSONDecodeError:
                        await self._send_json(writer, 400, {"error": "Invalid JSON body."})
                        return

                if path == "/api/unlock":
                    self.state.reload_config_if_changed()
                    try:
                        challenge, cleaned_answer = self.state.validate_unlock_attempt(
                            challenge_id=body_json.get("challenge_id", ""),
                            typed_text=body_json.get("typed_text", ""),
                            keystroke_count=body_json.get("keystroke_count", 0),
                            max_chunk_size=body_json.get("max_chunk_size", 1),
                            quiz_answer=body_json.get("quiz_answer", ""),
                            answer_keystroke_count=body_json.get("answer_keystroke_count", 0),
                            answer_max_chunk_size=body_json.get("answer_max_chunk_size", 1),
                        )
                    except ValueError as exc:
                        await self._send_json(writer, 400, {"ok": False, "error": str(exc)})
                        return

                    sheet_write: dict[str, Any] | None = None
                    if challenge.quiz_required and challenge.question is not None:
                        try:
                            sheet_write = await asyncio.to_thread(
                                self.state.quiz_client.submit_answer,
                                challenge.question.id,
                                cleaned_answer,
                            )
                        except QuestionAlreadyAnsweredError as exc:
                            # Refresh the next unanswered question onto the SAME challenge so
                            # the user keeps their already-completed 100-word statement!
                            fresh_q = None
                            fresh_count = 0
                            try:
                                fresh_q, fresh_count = await asyncio.to_thread(
                                    self.state.quiz_client.fetch_next_question
                                )
                            except QuizClientError:
                                pass
                            self.state.replace_challenge_question(challenge.challenge_id, fresh_q)
                            await self._send_json(
                                writer,
                                409,
                                {
                                    "ok": False,
                                    "already_answered": True,
                                    "error": (
                                        f"{exc} Loaded the next unanswered question — your completed "
                                        "100-word statement is preserved."
                                    ),
                                    "quiz_question": fresh_q.to_public_dict() if fresh_q else None,
                                    "quiz_unanswered_count": fresh_count,
                                    "quiz_required": fresh_q is not None,
                                    "quiz_queue_empty": fresh_q is None,
                                },
                            )
                            return
                        except QuizClientError as exc:
                            LOGGER.warning("Could not write quiz answer to Google Sheet: %s", exc)
                            await self._send_json(
                                writer,
                                502,
                                {
                                    "ok": False,
                                    "quiz_error": True,
                                    "write_configured": self.state.quiz_client.write_configured,
                                    "error": str(exc),
                                },
                            )
                            return

                    result = self.state.complete_unlock(
                        challenge.challenge_id, sheet_write=sheet_write
                    )
                    self._state_changed.set()
                    next_url = sanitize_next_url(body_json.get("next"))
                    result["next"] = next_url
                    if sheet_write:
                        LOGGER.info(
                            "Saved answer for %s to %s & UNLOCKED Instagram for %.0fs (session #%d today).",
                            sheet_write.get("question_id"),
                            sheet_write.get("cell"),
                            self.state.unlock_duration_seconds,
                            result["sessions_today"],
                        )
                    else:
                        LOGGER.info(
                            "Instagram UNLOCKED for %.0fs (session #%d today).",
                            self.state.unlock_duration_seconds,
                            result["sessions_today"],
                        )
                    await self._send_json(writer, 200, result)
                    return

                if path == "/api/lock":
                    self.state.lock_now()
                    killed = self.terminate_all_tunnels()
                    self._state_changed.set()
                    LOGGER.info("Instagram manually LOCKED (%d active sockets closed).", killed)
                    await self._send_json(
                        writer, 200, {"ok": True, "locked": True, "closed_sockets": killed}
                    )
                    return

                if path == "/api/statement":
                    try:
                        res = self.state.update_statement(body_json.get("statement", ""))
                    except PermissionError as exc:
                        await self._send_json(writer, 403, {"ok": False, "error": str(exc)})
                        return
                    except ValueError as exc:
                        await self._send_json(writer, 400, {"ok": False, "error": str(exc)})
                        return
                    LOGGER.info("Updated custom statement (%d words).", res["word_count"])
                    await self._send_json(writer, 200, res)
                    return

                if path == "/api/statement/reset":
                    try:
                        res = self.state.reset_statement()
                    except PermissionError as exc:
                        await self._send_json(writer, 403, {"ok": False, "error": str(exc)})
                        return
                    LOGGER.info("Reset statement back to default 100-word statement.")
                    await self._send_json(writer, 200, res)
                    return

            # Helpful query param redirect helper: /go?next=...
            if path == "/go" and method == "GET":
                qs = parse_qs(parsed.query)
                dest = sanitize_next_url(qs.get("next", [None])[0])
                await self._send_http_response(
                    writer,
                    302,
                    "Found",
                    b"",
                    extra_headers={"Location": dest},
                )
                return

            await self._send_json(writer, 404, {"error": "Endpoint not found."})
        except (ConnectionError, asyncio.TimeoutError, asyncio.IncompleteReadError, OSError):
            pass
        except Exception:
            LOGGER.exception("Unexpected error in web handler")
        finally:
            try:
                writer.close()
            except Exception:
                pass

    # -------------------------------------------------------------------------
    # Local HTTP/HTTPS Proxy Server (127.0.0.1:8766)
    # -------------------------------------------------------------------------

    async def _handle_proxy_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        try:
            head = await read_http_head(reader)
            if head is None:
                return
            request_line, headers, raw_head = head
            parts = request_line.split(" ")
            if len(parts) < 3:
                return
            method, target, version = parts[0].upper(), parts[1], parts[2]

            if method == "CONNECT":
                await self._handle_connect(reader, writer, target)
            else:
                await self._handle_plain_http_proxy(
                    reader, writer, method, target, version, headers, raw_head
                )
        except (ConnectionError, asyncio.TimeoutError, ssl.SSLError, OSError):
            pass
        except Exception:
            LOGGER.debug("Proxy handler exception", exc_info=True)
        finally:
            try:
                if not writer.is_closing():
                    writer.close()
            except Exception:
                pass

    async def _handle_connect(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, target: str
    ) -> None:
        host, port = self._split_host_port(target, default_port=443)
        if not host:
            writer.write(b"HTTP/1.1 400 Bad Request\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return

        gated = is_gated_host(host)
        if not gated or self.state.is_unlocked():
            await self._tunnel_tcp(reader, writer, host, port, track=gated)
            return

        # LOCKED and host is Instagram/CDN!
        if is_instagram_navigable_host(host) and self.ssl_ctx is not None:
            await self._serve_locked_tls_redirect(reader, writer, host)
            return

        # Fallback (--no-ca) or CDN subresource host: refuse tunnel cleanly.
        body = (
            f"Instagram Gate is locked. Complete your 100-word statement at "
            f"http://127.0.0.1:{self.web_port}/\r\n"
        ).encode("utf-8")
        resp = (
            "HTTP/1.1 503 Service Unavailable\r\n"
            "Content-Type: text/plain; charset=utf-8\r\n"
            f"Content-Length: {len(body)}\r\n"
            "Connection: close\r\n\r\n"
        ).encode("latin-1") + body
        writer.write(resp)
        await writer.drain()

        if self.ssl_ctx is None and is_instagram_primary_web_host(host):
            self._maybe_open_gate_browser()

    async def _serve_locked_tls_redirect(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter, connect_host: str
    ) -> None:
        """Accept CONNECT while locked, terminate TLS with Instagram-only leaf cert, and redirect."""
        assert self.ssl_ctx is not None
        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()

        try:
            await upgrade_server_stream_to_tls(writer, self.ssl_ctx, timeout=5.0)
        except (ssl.SSLError, asyncio.TimeoutError, ConnectionError, OSError):
            return

        inner = await read_http_head(reader, timeout=5.0)
        if inner is None:
            return
        req_line, headers, _ = inner
        parts = req_line.split(" ")
        if len(parts) < 2:
            return
        method, path = parts[0].upper(), parts[1]
        if not path.startswith("/"):
            path = "/"

        req_host = clean_host(headers.get("host", connect_host)) or clean_host(connect_host)

        if is_top_level_html_navigation(method, path, headers):
            next_url = sanitize_next_url(f"https://{req_host}{path}")
            gate_url = f"http://127.0.0.1:{self.web_port}/?next={quote(next_url, safe='')}"
            html_body = build_redirect_bridge_html(gate_url)
            await self._send_http_response(
                writer,
                200,
                "OK",
                html_body,
                content_type="text/html; charset=utf-8",
                head_only=(method == "HEAD"),
            )
        else:
            payload = json.dumps(
                {"locked": True, "gate": f"http://127.0.0.1:{self.web_port}/"}
            ).encode("utf-8")
            await self._send_http_response(
                writer,
                403,
                "Forbidden",
                payload,
                content_type="application/json; charset=utf-8",
                head_only=(method == "HEAD"),
            )

    async def _handle_plain_http_proxy(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        method: str,
        target: str,
        version: str,
        headers: dict[str, str],
        raw_head: bytes,
    ) -> None:
        parsed = urlparse(target)
        host = clean_host(parsed.hostname or headers.get("host", ""))
        port = parsed.port or 80
        path = parsed.path or "/"
        if parsed.query:
            path = f"{path}?{parsed.query}"

        if not host:
            await self._send_http_response(writer, 400, "Bad Request", b"Missing host")
            return

        gated = is_gated_host(host)
        if gated and not self.state.is_unlocked():
            if is_instagram_navigable_host(host) and is_top_level_html_navigation(
                method, path, headers
            ):
                next_url = sanitize_next_url(f"https://{host}{path}")
                gate_url = f"http://127.0.0.1:{self.web_port}/?next={quote(next_url, safe='')}"
                await self._send_http_response(
                    writer,
                    302,
                    "Found",
                    b"",
                    extra_headers={"Location": gate_url},
                )
            else:
                await self._send_http_response(
                    writer,
                    403,
                    "Forbidden",
                    b'{"locked":true}',
                    content_type="application/json; charset=utf-8",
                )
            return

        # Unlocked or non-Instagram plain HTTP: forward cleanly to origin.
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=10.0
            )
        except (OSError, asyncio.TimeoutError):
            await self._send_http_response(writer, 502, "Bad Gateway", b"Upstream unreachable")
            return

        # Re-check lock right after connecting (avoid race at exact expiry boundary).
        if gated and not self.state.is_unlocked():
            up_writer.close()
            await self._send_http_response(writer, 403, "Forbidden", b'{"locked":true}')
            return

        # Rewrite absolute-form request line to origin-form and strip hop-by-hop proxy headers.
        head_lines = raw_head.decode("latin-1", errors="replace").split("\r\n")
        out_lines = [f"{method} {path} {version}"]
        for line in head_lines[1:]:
            if not line:
                break
            low = line.lower()
            if low.startswith("proxy-connection:") or low.startswith("proxy-authorization:"):
                continue
            out_lines.append(line)
        rewritten = ("\r\n".join(out_lines) + "\r\n\r\n").encode("latin-1")

        client_transport = writer.transport
        up_transport = up_writer.transport
        if gated:
            self.active_tunnels.add(client_transport)
            self.active_tunnels.add(up_transport)

        try:
            up_writer.write(rewritten)
            await up_writer.drain()
            await self._relay_bidirectional(reader, writer, up_reader, up_writer)
        finally:
            if gated:
                self.active_tunnels.discard(client_transport)
                self.active_tunnels.discard(up_transport)
            try:
                up_writer.close()
            except Exception:
                pass

    async def _tunnel_tcp(
        self,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        host: str,
        port: int,
        track: bool,
    ) -> None:
        try:
            up_reader, up_writer = await asyncio.wait_for(
                asyncio.open_connection(host, port), timeout=10.0
            )
        except (OSError, asyncio.TimeoutError):
            writer.write(b"HTTP/1.1 502 Bad Gateway\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return

        if track and not self.state.is_unlocked():
            up_writer.close()
            writer.write(b"HTTP/1.1 503 Service Unavailable\r\nConnection: close\r\n\r\n")
            await writer.drain()
            return

        writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
        await writer.drain()

        client_transport = writer.transport
        up_transport = up_writer.transport
        if track:
            self.active_tunnels.add(client_transport)
            self.active_tunnels.add(up_transport)

        try:
            await self._relay_bidirectional(reader, writer, up_reader, up_writer)
        finally:
            if track:
                self.active_tunnels.discard(client_transport)
                self.active_tunnels.discard(up_transport)
            try:
                up_writer.close()
            except Exception:
                pass

    async def _relay_bidirectional(
        self,
        c_reader: asyncio.StreamReader,
        c_writer: asyncio.StreamWriter,
        u_reader: asyncio.StreamReader,
        u_writer: asyncio.StreamWriter,
    ) -> None:
        async def pipe(src: asyncio.StreamReader, dst: asyncio.StreamWriter) -> None:
            try:
                while True:
                    chunk = await src.read(32768)
                    if not chunk:
                        break
                    dst.write(chunk)
                    await dst.drain()
            except (ConnectionError, OSError, asyncio.CancelledError):
                pass
            finally:
                try:
                    if dst.can_write_eof():
                        dst.write_eof()
                except Exception:
                    pass

        t1 = asyncio.create_task(pipe(c_reader, u_writer))
        t2 = asyncio.create_task(pipe(u_reader, c_writer))
        done, pending = await asyncio.wait({t1, t2}, return_when=asyncio.FIRST_COMPLETED)
        for task in pending:
            task.cancel()
        await asyncio.gather(*done, *pending, return_exceptions=True)

    @staticmethod
    def _split_host_port(target: str, default_port: int = 443) -> tuple[str, int]:
        target = target.strip()
        if target.startswith("["):
            end = target.find("]")
            if end == -1:
                return "", default_port
            host = target[1:end]
            rest = target[end + 1 :]
            if rest.startswith(":"):
                try:
                    return host, int(rest[1:])
                except ValueError:
                    return host, default_port
            return host, default_port
        if ":" in target:
            host, port_s = target.rsplit(":", 1)
            try:
                return clean_host(host), int(port_s)
            except ValueError:
                return clean_host(host), default_port
        return clean_host(target), default_port


async def run_forever(args: argparse.Namespace) -> None:
    config_dir = Path(args.config_dir).expanduser() if args.config_dir else None
    state = GateState(
        config_dir=config_dir,
        unlock_duration_seconds=args.unlock_seconds,
    )
    static_dir = Path(__file__).resolve().parent / "static"
    daemon = InstagramGateDaemon(
        state=state,
        static_dir=static_dir,
        web_port=args.web_port,
        proxy_port=args.proxy_port,
        enable_notifications=not args.no_notifications,
    )

    stop_event = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, stop_event.set)
        except NotImplementedError:
            pass

    await daemon.start()
    try:
        await stop_event.wait()
    finally:
        LOGGER.info("Shutting down Instagram Gate...")
        await daemon.stop()


def main() -> None:
    parser = argparse.ArgumentParser(description="Instagram Gate local daemon")
    parser.add_argument("--web-port", type=int, default=DEFAULT_WEB_PORT)
    parser.add_argument("--proxy-port", type=int, default=DEFAULT_PROXY_PORT)
    parser.add_argument("--unlock-seconds", type=float, default=None)
    parser.add_argument("--config-dir", type=str, default=None)
    parser.add_argument("--no-notifications", action="store_true")
    parser.add_argument("--verbose", action="store_true")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    asyncio.run(run_forever(args))


if __name__ == "__main__":
    main()
