"""Comprehensive unit and live integration tests for Instagram Gate."""

from __future__ import annotations

import asyncio
import json
import ssl
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import sys

PROJECT_DIR = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_DIR))

from gate_core import (  # noqa: E402
    DEFAULT_STATEMENT,
    GateState,
    count_words,
    is_gated_host,
    is_instagram_navigable_host,
    is_instagram_subresource_host,
    normalize_statement,
    sanitize_next_url,
    validate_statement,
)
from gate_server import InstagramGateDaemon, build_pac_script  # noqa: E402
from quiz_client import (  # noqa: E402
    GoogleSheetQuizClient,
    QuizQuestion,
    parse_gviz_response,
    pick_next_question,
    validate_quiz_answer,
)


def make_valid_custom_statement(word_count: int = 105) -> str:
    vocab = [
        "mindful", "focus", "clarity", "intention", "presence", "attention", "calm", "purpose",
        "choice", "habit", "balance", "time", "energy", "creative", "project", "reading", "writing",
        "walking", "breathing", "quiet", "morning", "evening", "thoughtful", "deliberate", "steady",
        "simple", "honest", "grounded", "patient", "present", "aware", "craft", "learning", "deep",
    ]
    words = [vocab[i % len(vocab)] for i in range(word_count)]
    return " ".join(words) + "."


def generate_test_certs(cert_dir: Path) -> tuple[Path, Path, Path]:
    cert_dir.mkdir(parents=True, exist_ok=True)
    ca_cnf = cert_dir / "ca.cnf"
    leaf_cnf = cert_dir / "leaf.cnf"
    ca_key = cert_dir / "ca.key"
    ca_crt = cert_dir / "ca.crt"
    leaf_key = cert_dir / "leaf.key"
    leaf_csr = cert_dir / "leaf.csr"
    leaf_crt = cert_dir / "leaf.crt"

    ca_cnf.write_text(
        "[req]\ndistinguished_name = dn\nx509_extensions = v3_ca\nprompt = no\n"
        "[dn]\nCN = Instagram Gate Test CA\n"
        "[v3_ca]\nbasicConstraints = critical, CA:TRUE, pathlen:0\n"
        "keyUsage = critical, keyCertSign, cRLSign\n"
        "subjectKeyIdentifier = hash\n"
        "nameConstraints = critical, permitted;DNS:instagram.com, permitted;DNS:ig.me\n",
        encoding="utf-8",
    )
    leaf_cnf.write_text(
        "[req]\ndistinguished_name = dn\nprompt = no\n"
        "[dn]\nCN = instagram.com\n"
        "[v3_leaf]\nbasicConstraints = critical, CA:FALSE\n"
        "keyUsage = critical, digitalSignature\n"
        "extendedKeyUsage = serverAuth\n"
        "subjectAltName = DNS:instagram.com, DNS:*.instagram.com, DNS:ig.me, DNS:*.ig.me\n",
        encoding="utf-8",
    )

    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-keyout", str(ca_key), "-out", str(ca_crt), "-days", "30", "-config", str(ca_cnf),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            "openssl", "req", "-new", "-newkey", "ec", "-pkeyopt", "ec_paramgen_curve:prime256v1",
            "-nodes", "-keyout", str(leaf_key), "-out", str(leaf_csr), "-config", str(leaf_cnf),
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    subprocess.run(
        [
            "openssl", "x509", "-req", "-in", str(leaf_csr), "-CA", str(ca_crt), "-CAkey", str(ca_key),
            "-CAcreateserial", "-out", str(leaf_crt), "-days", "30",
            "-extfile", str(leaf_cnf), "-extensions", "v3_leaf",
        ],
        check=True,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    ca_key.unlink()
    return ca_crt, leaf_crt, leaf_key


class TestGateCore(unittest.TestCase):
    def test_default_statement_is_exactly_100_words_and_valid(self) -> None:
        self.assertEqual(count_words(DEFAULT_STATEMENT), 100)
        self.assertEqual(validate_statement(DEFAULT_STATEMENT), DEFAULT_STATEMENT)

    def test_statement_normalization_and_validation(self) -> None:
        raw = "“Mindful”   choice—right\nnow… " + make_valid_custom_statement(100)
        norm = normalize_statement(raw)
        self.assertNotIn("“", norm)
        self.assertNotIn("—", norm)
        self.assertNotIn("\n", norm)
        self.assertEqual(validate_statement(raw), norm)

        with self.assertRaises(ValueError):
            validate_statement("Too short statement with only seven words.")

        with self.assertRaises(ValueError):
            validate_statement(" ".join(["a"] * 120))

        with self.assertRaises(ValueError):
            validate_statement(make_valid_custom_statement(100) + " 🚀")

    def test_host_matching_and_next_sanitization(self) -> None:
        for host in ("instagram.com", "www.instagram.com", "m.instagram.com", "i.instagram.com", "ig.me", "www.ig.me"):
            self.assertTrue(is_instagram_navigable_host(host), host)
            self.assertTrue(is_gated_host(host), host)

        for host in ("cdninstagram.com", "static.cdninstagram.com", "instagram.fnyc1-1.fna.fbcdn.net"):
            self.assertFalse(is_instagram_navigable_host(host), host)
            self.assertTrue(is_instagram_subresource_host(host), host)
            self.assertTrue(is_gated_host(host), host)

        for host in ("google.com", "facebook.com", "notinstagram.com", "instagram.com.evil.com", "scontent.fnyc1-1.fna.fbcdn.net"):
            self.assertFalse(is_gated_host(host), host)

        self.assertEqual(
            sanitize_next_url("https://www.instagram.com/direct/inbox/?tab=1"),
            "https://www.instagram.com/direct/inbox/?tab=1",
        )
        self.assertEqual(
            sanitize_next_url("http://instagram.com/explore"),
            "https://instagram.com/explore",
        )
        self.assertEqual(
            sanitize_next_url("https://evil.com/phish"),
            "https://www.instagram.com/",
        )
        self.assertEqual(
            sanitize_next_url("javascript:alert(1)"),
            "https://www.instagram.com/",
        )

    def test_challenge_verification_and_unlock_only_editing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cfg = Path(tmp)
            state = GateState(
                config_dir=cfg,
                unlock_duration_seconds=180,
                min_typing_seconds_override=0.05,
                quiz_enabled=False,
            )

            # Locked by default; editing forbidden while locked
            self.assertFalse(state.is_unlocked())
            with self.assertRaises(PermissionError):
                state.update_statement(make_valid_custom_statement(102))

            ch = state.issue_challenge()
            cid = ch["challenge_id"]

            # Too fast rejected
            with self.assertRaises(ValueError):
                state.verify_and_unlock(cid, DEFAULT_STATEMENT, len(DEFAULT_STATEMENT), max_chunk_size=1)

            time.sleep(0.06)

            # Wrong text rejected (challenge stays alive so user can fix typo)
            with self.assertRaises(ValueError):
                state.verify_and_unlock(cid, DEFAULT_STATEMENT[:-1] + "!", len(DEFAULT_STATEMENT), max_chunk_size=1)

            # Bulk paste rejected
            with self.assertRaises(ValueError):
                state.verify_and_unlock(cid, DEFAULT_STATEMENT, len(DEFAULT_STATEMENT), max_chunk_size=25)

            # Too few keystrokes rejected
            with self.assertRaises(ValueError):
                state.verify_and_unlock(cid, DEFAULT_STATEMENT, 10, max_chunk_size=1)

            # Valid unlock succeeds
            res = state.verify_and_unlock(cid, DEFAULT_STATEMENT, len(DEFAULT_STATEMENT), max_chunk_size=1)
            self.assertTrue(res["ok"])
            self.assertTrue(state.is_unlocked())
            self.assertGreater(state.remaining_seconds(), 170.0)

            # Replay of same challenge_id rejected
            with self.assertRaises(ValueError):
                state.verify_and_unlock(cid, DEFAULT_STATEMENT, len(DEFAULT_STATEMENT), max_chunk_size=1)

            # Custom statement allowed while unlocked & persisted across restarts
            custom = make_valid_custom_statement(104)
            upd = state.update_statement(custom)
            self.assertEqual(upd["word_count"], 104)

            reloaded = GateState(config_dir=cfg, unlock_duration_seconds=180)
            self.assertEqual(reloaded.statement, custom)

            # Reset while unlocked restores default
            state.reset_statement()
            self.assertEqual(state.statement, DEFAULT_STATEMENT)


async def raw_http_request(
    host: str,
    port: int,
    method: str,
    path: str,
    headers: dict[str, str] | None = None,
    body: bytes = b"",
) -> tuple[int, dict[str, str], bytes]:
    reader, writer = await asyncio.open_connection(host, port)
    try:
        hdrs = {"Host": f"{host}:{port}", "Connection": "close"}
        if body:
            hdrs["Content-Length"] = str(len(body))
        if headers:
            hdrs.update(headers)
        req = f"{method} {path} HTTP/1.1\r\n" + "".join(f"{k}: {v}\r\n" for k, v in hdrs.items()) + "\r\n"
        writer.write(req.encode("latin-1") + body)
        await writer.drain()

        raw_head = await reader.readuntil(b"\r\n\r\n")
        head_lines = raw_head.decode("latin-1").split("\r\n")
        status_code = int(head_lines[0].split(" ")[1])
        resp_headers: dict[str, str] = {}
        for line in head_lines[1:]:
            if ":" in line:
                k, v = line.split(":", 1)
                resp_headers[k.strip().lower()] = v.strip()
        resp_body = await reader.read()
        return status_code, resp_headers, resp_body
    finally:
        writer.close()


class TestGateServerIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = Path(self._tmp.name)
        self.ca_crt, self.leaf_crt, self.leaf_key = generate_test_certs(self.cfg_dir / "certs")
        self.state = GateState(
            config_dir=self.cfg_dir,
            unlock_duration_seconds=1.0,
            min_typing_seconds_override=0.02,
            quiz_enabled=False,
        )
        self.daemon = InstagramGateDaemon(
            state=self.state,
            static_dir=PROJECT_DIR / "static",
            web_port=0,
            proxy_port=0,
            cert_file=self.leaf_crt,
            key_file=self.leaf_key,
            enable_notifications=False,
            enable_auto_open_fallback=False,
        )
        await self.daemon.start()

    async def asyncTearDown(self) -> None:
        await self.daemon.stop()
        self._tmp.cleanup()

    async def test_web_ui_pac_and_csrf_guards(self) -> None:
        # PAC endpoint
        code, hdrs, body = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/proxy.pac")
        self.assertEqual(code, 200)
        self.assertIn("application/x-ns-proxy-autoconfig", hdrs["content-type"])
        self.assertEqual(body.decode("utf-8"), build_pac_script(self.daemon.proxy_port))

        # Static index + JS + path traversal rejection
        code, _, html_body = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/")
        self.assertEqual(code, 200)
        self.assertIn(b"Instagram Gate", html_body)

        code, _, _ = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/static/../gate_core.py")
        self.assertEqual(code, 404)

        # Cross-origin POST blocked
        code, _, _ = await raw_http_request(
            "127.0.0.1",
            self.daemon.web_port,
            "POST",
            "/api/lock",
            headers={"Origin": "https://evil.example"},
        )
        self.assertEqual(code, 403)

    async def test_locked_https_tls_redirect_and_api_block(self) -> None:
        # 1. Top-level HTTPS navigation to www.instagram.com redirects cleanly in-tab via local cert
        reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
        try:
            writer.write(b"CONNECT www.instagram.com:443 HTTP/1.1\r\nHost: www.instagram.com:443\r\n\r\n")
            await writer.drain()
            connect_resp = await reader.readuntil(b"\r\n\r\n")
            self.assertTrue(connect_resp.startswith(b"HTTP/1.1 200"))

            client_ssl = ssl.create_default_context(cafile=str(self.ca_crt))
            await writer.start_tls(client_ssl, server_hostname="www.instagram.com")

            writer.write(
                b"GET /reels/ HTTP/1.1\r\n"
                b"Host: www.instagram.com\r\n"
                b"Sec-Fetch-Dest: document\r\n"
                b"Accept: text/html\r\n\r\n"
            )
            await writer.drain()
            resp = await reader.read()
            self.assertIn(b"HTTP/1.1 200 OK", resp)
            expected_gate = f"http://127.0.0.1:{self.daemon.web_port}/?next=https%3A%2F%2Fwww.instagram.com%2Freels%2F"
            self.assertIn(expected_gate.encode("utf-8"), resp)
        finally:
            writer.close()

        # 2. Background API call on www.instagram.com gets 403 JSON (no popup/redirect)
        reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
        try:
            writer.write(b"CONNECT www.instagram.com:443 HTTP/1.1\r\nHost: www.instagram.com:443\r\n\r\n")
            await writer.drain()
            await reader.readuntil(b"\r\n\r\n")

            client_ssl = ssl.create_default_context(cafile=str(self.ca_crt))
            await writer.start_tls(client_ssl, server_hostname="www.instagram.com")

            writer.write(
                b"GET /api/v1/feed/timeline/ HTTP/1.1\r\n"
                b"Host: www.instagram.com\r\n"
                b"Sec-Fetch-Dest: empty\r\n"
                b"Accept: application/json\r\n\r\n"
            )
            await writer.drain()
            resp = await reader.read()
            self.assertIn(b"HTTP/1.1 403 Forbidden", resp)
            self.assertIn(b'"locked": true', resp)
        finally:
            writer.close()

        # 3. Subresource CDN host is refused immediately without TLS handshake
        reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
        try:
            writer.write(b"CONNECT static.cdninstagram.com:443 HTTP/1.1\r\nHost: static.cdninstagram.com:443\r\n\r\n")
            await writer.drain()
            resp = await reader.read()
            self.assertIn(b"HTTP/1.1 503 Service Unavailable", resp)
        finally:
            writer.close()

        # 4. Plain HTTP proxy navigation redirects directly to gate
        reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
        try:
            writer.write(
                b"GET http://instagram.com/explore/ HTTP/1.1\r\n"
                b"Host: instagram.com\r\n"
                b"Accept: text/html\r\n\r\n"
            )
            await writer.drain()
            resp = await reader.read()
            self.assertIn(b"HTTP/1.1 302 Found", resp)
            self.assertIn(f"Location: http://127.0.0.1:{self.daemon.web_port}/?next=".encode("utf-8"), resp)
        finally:
            writer.close()

    async def test_unlock_tunnel_and_automatic_expiry_kills_active_connection(self) -> None:
        # Start a local dummy echo server pretending to be upstream Instagram
        async def echo_handler(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                while data := await r.read(1024):
                    w.write(b"ECHO:" + data)
                    await w.drain()
            except Exception:
                pass
            finally:
                w.close()

        echo_server = await asyncio.start_server(echo_handler, "127.0.0.1", 0)
        echo_port = echo_server.sockets[0].getsockname()[1]

        try:
            # 1. Statement edit blocked while locked
            code, _, _ = await raw_http_request(
                "127.0.0.1",
                self.daemon.web_port,
                "POST",
                "/api/statement",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"statement": make_valid_custom_statement(101)}).encode("utf-8"),
            )
            self.assertEqual(code, 403)

            # 2. Fetch challenge & unlock via API
            code, _, body = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/api/challenge")
            self.assertEqual(code, 200)
            ch = json.loads(body)
            await asyncio.sleep(0.05)

            unlock_payload = json.dumps(
                {
                    "challenge_id": ch["challenge_id"],
                    "typed_text": ch["statement"],
                    "keystroke_count": len(ch["statement"]),
                    "max_chunk_size": 1,
                    "next": "https://www.instagram.com/direct/inbox/",
                }
            ).encode("utf-8")
            code, _, body = await raw_http_request(
                "127.0.0.1",
                self.daemon.web_port,
                "POST",
                "/api/unlock",
                headers={"Content-Type": "application/json"},
                body=unlock_payload,
            )
            self.assertEqual(code, 200)
            res = json.loads(body)
            self.assertTrue(res["ok"])
            self.assertEqual(res["next"], "https://www.instagram.com/direct/inbox/")

            # 3. Statement edit ALLOWED while unlocked
            code, _, body = await raw_http_request(
                "127.0.0.1",
                self.daemon.web_port,
                "POST",
                "/api/statement",
                headers={"Content-Type": "application/json"},
                body=json.dumps({"statement": make_valid_custom_statement(103)}).encode("utf-8"),
            )
            self.assertEqual(code, 200)
            self.assertEqual(json.loads(body)["word_count"], 103)

            # 4. Open CONNECT tunnel to www.instagram.com (intercept upstream connect to local echo server)
            orig_open_conn = asyncio.open_connection

            async def fake_open_connection(host: str, port: int, *args, **kwargs):
                if host == "www.instagram.com":
                    return await orig_open_conn("127.0.0.1", echo_port)
                return await orig_open_conn(host, port, *args, **kwargs)

            with mock.patch("gate_server.asyncio.open_connection", side_effect=fake_open_connection):
                reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
                try:
                    writer.write(b"CONNECT www.instagram.com:443 HTTP/1.1\r\nHost: www.instagram.com:443\r\n\r\n")
                    await writer.drain()
                    resp = await reader.readuntil(b"\r\n\r\n")
                    self.assertTrue(resp.startswith(b"HTTP/1.1 200"))

                    # Verify raw TCP pass-through works while unlocked
                    writer.write(b"hello-ig")
                    await writer.drain()
                    echoed = await asyncio.wait_for(reader.read(64), timeout=2.0)
                    self.assertEqual(echoed, b"ECHO:hello-ig")

                    # Wait for the 1.0s unlock timer to expire -> active tunnel MUST terminate!
                    try:
                        after_expiry = await asyncio.wait_for(reader.read(64), timeout=2.5)
                        self.assertEqual(after_expiry, b"")
                    except ConnectionError:
                        pass  # TCP RST from transport.abort() is expected and desirable!

                    self.assertFalse(self.state.is_unlocked())
                finally:
                    writer.close()
        finally:
            echo_server.close()
            await echo_server.wait_closed()

    async def test_lock_now_immediately_kills_active_tunnel(self) -> None:
        async def echo_handler(r: asyncio.StreamReader, w: asyncio.StreamWriter) -> None:
            try:
                while data := await r.read(1024):
                    w.write(b"OK:" + data)
                    await w.drain()
            except Exception:
                pass
            finally:
                w.close()

        echo_server = await asyncio.start_server(echo_handler, "127.0.0.1", 0)
        echo_port = echo_server.sockets[0].getsockname()[1]

        try:
            self.state.unlock_duration_seconds = 60.0
            ch = self.state.issue_challenge()
            await asyncio.sleep(0.05)
            self.state.verify_and_unlock(ch["challenge_id"], ch["statement"], len(ch["statement"]), 1)

            orig_open_conn = asyncio.open_connection

            async def fake_open_connection(host: str, port: int, *args, **kwargs):
                if host == "www.instagram.com":
                    return await orig_open_conn("127.0.0.1", echo_port)
                return await orig_open_conn(host, port, *args, **kwargs)

            with mock.patch("gate_server.asyncio.open_connection", side_effect=fake_open_connection):
                reader, writer = await asyncio.open_connection("127.0.0.1", self.daemon.proxy_port)
                try:
                    writer.write(b"CONNECT www.instagram.com:443 HTTP/1.1\r\nHost: www.instagram.com:443\r\n\r\n")
                    await writer.drain()
                    resp = await reader.readuntil(b"\r\n\r\n")
                    self.assertTrue(resp.startswith(b"HTTP/1.1 200"))

                    writer.write(b"ping")
                    await writer.drain()
                    self.assertEqual(await asyncio.wait_for(reader.read(64), timeout=2.0), b"OK:ping")

                    # Click "Lock Now" via POST /api/lock
                    code, _, body = await raw_http_request(
                        "127.0.0.1", self.daemon.web_port, "POST", "/api/lock"
                    )
                    self.assertEqual(code, 200)
                    self.assertGreaterEqual(json.loads(body)["closed_sockets"], 1)

                    try:
                        closed_data = await asyncio.wait_for(reader.read(64), timeout=1.5)
                        self.assertEqual(closed_data, b"")
                    except ConnectionError:
                        pass
                finally:
                    writer.close()
        finally:
            echo_server.close()
            await echo_server.wait_closed()

    async def test_no_ca_fallback_mode_blocks_connect(self) -> None:
        fallback_daemon = InstagramGateDaemon(
            state=GateState(
                config_dir=self.cfg_dir / "noca",
                unlock_duration_seconds=180,
                quiz_enabled=False,
            ),
            static_dir=PROJECT_DIR / "static",
            web_port=0,
            proxy_port=0,
            cert_file=self.cfg_dir / "nonexistent.crt",
            key_file=self.cfg_dir / "nonexistent.key",
            enable_notifications=False,
            enable_auto_open_fallback=False,
        )
        await fallback_daemon.start()
        try:
            self.assertFalse(fallback_daemon.ca_enabled)
            reader, writer = await asyncio.open_connection("127.0.0.1", fallback_daemon.proxy_port)
            try:
                writer.write(b"CONNECT www.instagram.com:443 HTTP/1.1\r\nHost: www.instagram.com:443\r\n\r\n")
                await writer.drain()
                resp = await reader.read()
                self.assertIn(b"HTTP/1.1 503 Service Unavailable", resp)
            finally:
                writer.close()
        finally:
            await fallback_daemon.stop()


class TestQuizClientUnit(unittest.TestCase):
    def test_parse_gviz_and_priority_selection(self) -> None:
        sample = (
            '/*O_o*/\n'
            'google.visualization.Query.setResponse({"status":"ok","table":{"cols":[],"rows":['
            '{"c":[{"v":"Q001"},{"v":"Ngo"},{"v":"Agency"},{"v":"Name six components."},{"v":"Already answered"},'
            '{"v":0,"f":"0"},{"v":"Date(2026,11,29)","f":"2026-12-29"},null,null,null,null,{"v":"Learning"}]},'
            '{"c":[{"v":"Q002"},{"v":"Cotra"},{"v":"Schemers"},{"v":"Name three kinds."},null,'
            '{"v":0,"f":"0"},{"v":"Date(2026,11,29)","f":"2026-12-29"},null,null,null,null,{"v":"Learning"}]},'
            '{"c":[{"v":"Q007"},{"v":"Ngo"},{"v":"Training game"},{"v":"Explain training game."},null,'
            '{"v":0,"f":"0"},{"v":"Date(2026,11,3)","f":"2026-12-03"},null,null,null,null,{"v":"New"}]}'
            ']}});'
        )
        rows = parse_gviz_response(sample)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[0].answer, "Already answered")
        self.assertEqual(rows[1].answer, "")
        self.assertEqual(rows[2].next_due, "2026-12-03")

        # Q001 skipped (answered), Q002 (due Learning) comes before Q007 (due New)
        first = pick_next_question(rows, today_str="2026-12-29")
        self.assertIsNotNone(first)
        self.assertEqual(first.id, "Q002")

        # Excluding Q002 advances to Q007
        second = pick_next_question(rows, today_str="2026-12-29", excluded_ids={"Q002"})
        self.assertIsNotNone(second)
        self.assertEqual(second.id, "Q007")

        # Excluding all unanswered returns None
        none_left = pick_next_question(rows, today_str="2026-12-29", excluded_ids={"Q002", "Q007"})
        self.assertIsNone(none_left)

    def test_validate_quiz_answer(self) -> None:
        good = (
            "Saints genuinely want the intended goal, sycophants optimize for human approval, "
            "and schemers pursue long-term power while playing along in training."
        )
        self.assertEqual(validate_quiz_answer(good, len(good), max_chunk_size=1), good)

        with self.assertRaises(ValueError):
            validate_quiz_answer("too short answer", 20, max_chunk_size=1)

        with self.assertRaises(ValueError):
            validate_quiz_answer(good, len(good), max_chunk_size=25)

        with self.assertRaises(ValueError):
            validate_quiz_answer(good, 5, max_chunk_size=1)

    def test_setup_quiz_generated_apps_script_accepts_its_own_secret(self) -> None:
        secret = "TestSecretToken1234567890"
        template = (PROJECT_DIR / "apps_script" / "InstagramGate.gs").read_text(encoding="utf-8")
        rendered = template.replace(
            'const IG_GATE_SECRET = "PASTE_YOUR_SECRET_HERE";',
            f"const IG_GATE_SECRET = {json.dumps(secret)};",
            1,
        )
        # Ensure secret appears ONLY in the declaration, never in a guard comparison
        self.assertEqual(rendered.count(secret), 1)
        # Execute doPost in Node with mocked Apps Script globals to verify auth passes
        harness = rendered + """
const ContentService = {
  MimeType: { JSON: "application/json" },
  createTextOutput: (txt) => ({ setMimeType: () => ({ text: txt }) }),
};
const SpreadsheetApp = {
  getActiveSpreadsheet: () => ({
    getSheetByName: () => ({
      getName: () => "Quiz Queue",
      getLastRow: () => 1,
      getLastColumn: () => 12,
    }),
  }),
};
const okRes = JSON.parse(doPost({ postData: { contents: JSON.stringify({ action: "list", secret: IG_GATE_SECRET }) } }).text);
const badRes = JSON.parse(doPost({ postData: { contents: JSON.stringify({ action: "list", secret: "wrong" }) } }).text);
if (!okRes.ok) { console.error("Expected okRes.ok=true, got:", okRes); process.exit(1); }
if (badRes.ok) { console.error("Expected badRes.ok=false, got:", badRes); process.exit(1); }
"""
        proc = subprocess.run(["node", "-e", harness], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)

    def test_template_csv_and_mobile_userscript_and_unconfigured_fallback(self) -> None:
        import csv

        # 1. Blank template CSV has expected 12 columns and empty Column E
        tpl = PROJECT_DIR / "templates" / "quiz_queue_template.csv"
        with tpl.open("r", encoding="utf-8", newline="") as f:
            rows = list(csv.reader(f))
        self.assertGreaterEqual(len(rows), 4)
        self.assertEqual(len(rows[0]), 12)
        self.assertEqual(rows[0][0], "ID")
        self.assertEqual(rows[0][3], "Question")
        self.assertIn("YOUR ANSWER", rows[0][4])
        for data_row in rows[1:]:
            self.assertEqual(data_row[4].strip(), "")

        # 2. Mobile userscript passes JS syntax check and has a 100-word default statement
        mobile_js = PROJECT_DIR / "mobile" / "instagram-gate.user.js"
        proc = subprocess.run(["node", "--check", str(mobile_js)], capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        js_src = mobile_js.read_text(encoding="utf-8")
        self.assertIn("@match        *://instagram.com/*", js_src)
        self.assertIn("@run-at       document-start", js_src)

        # 3. Unconfigured fresh install cleanly disables quiz requirement until sheet is linked
        with tempfile.TemporaryDirectory() as tmp:
            fresh = GateState(config_dir=Path(tmp))
            self.assertFalse(fresh.quiz_enabled)
            ch = fresh.issue_challenge()
            self.assertFalse(ch["quiz_required"])


class TestQuizQueueIntegration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.cfg_dir = Path(self._tmp.name)
        self.secret = "test-secret-token-123"
        self.sheet_rows = [
            {
                "row_number": 2,
                "id": "Q001",
                "source": "Ngo, AGI Safety",
                "concept": "Agency",
                "question": "Name Ngo's six components of agency and pick the riskiest.",
                "answer": "",
                "box": 0,
                "next_due": "2026-12-29",
                "last_asked": "2026-12-27",
                "last_result": "Missed",
                "status": "Learning",
            },
            {
                "row_number": 3,
                "id": "Q002",
                "source": "Cotra",
                "concept": "Saints / Sycophants / Schemers",
                "question": "Contrast saints, sycophants, and schemers under gradient descent.",
                "answer": "",
                "box": 0,
                "next_due": "2026-12-29",
                "last_asked": "2026-12-25",
                "last_result": "Missed",
                "status": "Learning",
            },
        ]
        self._echo_store: dict[str, bytes] = {}

        # Simulate Google Apps Script Web App behavior: POST executes action and returns 302 -> GET /echo/<id>
        async def mock_apps_script(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
            try:
                raw_head = await reader.readuntil(b"\r\n\r\n")
                lines = raw_head.decode("latin-1").split("\r\n")
                method, path, _ = lines[0].split(" ", 2)
                hdrs = {}
                for line in lines[1:]:
                    if ":" in line:
                        k, v = line.split(":", 1)
                        hdrs[k.strip().lower()] = v.strip()

                if method == "GET" and path.startswith("/echo/"):
                    token = path.split("/echo/", 1)[1]
                    body = self._echo_store.pop(token, b'{"ok":false,"error":"missing echo"}')
                    resp = (
                        f"HTTP/1.1 200 OK\r\nContent-Type: application/json\r\n"
                        f"Content-Length: {len(body)}\r\nConnection: close\r\n\r\n"
                    ).encode("latin-1") + body
                    writer.write(resp)
                    await writer.drain()
                    return

                cl = int(hdrs.get("content-length", "0"))
                raw_body = await reader.readexactly(cl) if cl > 0 else b"{}"
                payload = json.loads(raw_body.decode("utf-8"))

                if payload.get("secret") != self.secret:
                    out = {"ok": False, "error": "Unauthorized"}
                elif payload.get("action") == "list":
                    out = {"ok": True, "sheet_name": "Quiz Queue", "rows": list(self.sheet_rows)}
                elif payload.get("action") == "submit_answer":
                    qid = payload.get("question_id")
                    ans = payload.get("answer", "")
                    match = next((r for r in self.sheet_rows if r["id"] == qid), None)
                    if not match:
                        out = {"ok": False, "error": "Not found"}
                    elif match["answer"]:
                        out = {
                            "ok": False,
                            "already_answered": True,
                            "row_number": match["row_number"],
                            "cell": f"E{match['row_number']}",
                            "error": f"Question {qid} already has an answer on the sheet.",
                        }
                    else:
                        match["answer"] = ans
                        out = {
                            "ok": True,
                            "question_id": qid,
                            "row_number": match["row_number"],
                            "cell": f"E{match['row_number']}",
                        }
                else:
                    out = {"ok": False, "error": "Unknown action"}

                token = f"t{len(self._echo_store) + 1}"
                self._echo_store[token] = json.dumps(out).encode("utf-8")
                redirect = (
                    f"HTTP/1.1 302 Found\r\nLocation: http://127.0.0.1:{self.mock_port}/echo/{token}\r\n"
                    f"Content-Length: 0\r\nConnection: close\r\n\r\n"
                ).encode("latin-1")
                writer.write(redirect)
                await writer.drain()
            finally:
                writer.close()

        self.mock_server = await asyncio.start_server(mock_apps_script, "127.0.0.1", 0)
        self.mock_port = self.mock_server.sockets[0].getsockname()[1]

        config_path = self.cfg_dir / "config.json"
        config_path.write_text(
            json.dumps(
                {
                    "statement": DEFAULT_STATEMENT,
                    "quiz": {
                        "enabled": True,
                        "spreadsheet_id": "test-sheet-id",
                        "sheet_name": "Quiz Queue",
                        "webhook_url": f"http://127.0.0.1:{self.mock_port}/exec",
                        "webhook_secret": self.secret,
                    },
                }
            ),
            encoding="utf-8",
        )

        self.state = GateState(
            config_dir=self.cfg_dir,
            unlock_duration_seconds=60.0,
            min_typing_seconds_override=0.02,
            quiz_enabled=True,
        )
        self.daemon = InstagramGateDaemon(
            state=self.state,
            static_dir=PROJECT_DIR / "static",
            web_port=0,
            proxy_port=0,
            cert_file=self.cfg_dir / "none.crt",
            key_file=self.cfg_dir / "none.key",
            enable_notifications=False,
            enable_auto_open_fallback=False,
        )
        await self.daemon.start()

    async def asyncTearDown(self) -> None:
        await self.daemon.stop()
        self.mock_server.close()
        await self.mock_server.wait_closed()
        self._tmp.cleanup()

    async def test_full_quiz_unlock_writes_to_sheet_and_handles_conflict(self) -> None:
        # 1. Challenge returns Q001 from mock Apps Script (through 302 redirect)
        code, _, body = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/api/challenge")
        self.assertEqual(code, 200)
        ch = json.loads(body)
        self.assertTrue(ch["quiz_required"])
        self.assertTrue(ch["quiz_write_configured"])
        self.assertEqual(ch["quiz_question"]["id"], "Q001")

        await asyncio.sleep(0.05)

        # 2. Missing quiz answer is rejected (and does not write to sheet or unlock)
        code, _, body = await raw_http_request(
            "127.0.0.1",
            self.daemon.web_port,
            "POST",
            "/api/unlock",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "challenge_id": ch["challenge_id"],
                    "typed_text": ch["statement"],
                    "keystroke_count": len(ch["statement"]),
                    "max_chunk_size": 1,
                    "quiz_answer": "idk",
                    "answer_keystroke_count": 3,
                    "answer_max_chunk_size": 1,
                }
            ).encode("utf-8"),
        )
        self.assertEqual(code, 400)
        self.assertEqual(self.sheet_rows[0]["answer"], "")
        self.assertFalse(self.state.is_unlocked())

        # 3. Valid statement + valid manual answer writes to Q001 Column E and unlocks
        answer_q1 = (
            "Ngo lists planning, long-term goal-directedness, self-awareness, consequentialist reasoning, "
            "and coherent world-modeling; long-horizon optimization seems riskiest."
        )
        code, _, body = await raw_http_request(
            "127.0.0.1",
            self.daemon.web_port,
            "POST",
            "/api/unlock",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "challenge_id": ch["challenge_id"],
                    "typed_text": ch["statement"],
                    "keystroke_count": len(ch["statement"]),
                    "max_chunk_size": 1,
                    "quiz_answer": answer_q1,
                    "answer_keystroke_count": len(answer_q1),
                    "answer_max_chunk_size": 1,
                }
            ).encode("utf-8"),
        )
        self.assertEqual(code, 200)
        res = json.loads(body)
        self.assertTrue(res["ok"])
        self.assertEqual(res["sheet_write"]["question_id"], "Q001")
        self.assertEqual(res["sheet_write"]["cell"], "E2")
        self.assertEqual(self.sheet_rows[0]["answer"], answer_q1)
        self.assertTrue(self.state.is_unlocked())

        # 4. Re-lock -> next challenge automatically serves Q002!
        await raw_http_request("127.0.0.1", self.daemon.web_port, "POST", "/api/lock")
        code, _, body = await raw_http_request("127.0.0.1", self.daemon.web_port, "GET", "/api/challenge")
        self.assertEqual(code, 200)
        ch2 = json.loads(body)
        self.assertEqual(ch2["quiz_question"]["id"], "Q002")

        # 5. Simulate Q002 being answered directly on Google Sheets before submit -> 409 preserves challenge!
        self.sheet_rows[1]["answer"] = "Answered directly in Google Sheets"
        await asyncio.sleep(0.05)
        answer_q2 = (
            "Saints internalize the true objective, sycophants flatter evaluators, "
            "and schemers deliberately deceive during training to gain power later."
        )
        code, _, body = await raw_http_request(
            "127.0.0.1",
            self.daemon.web_port,
            "POST",
            "/api/unlock",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "challenge_id": ch2["challenge_id"],
                    "typed_text": ch2["statement"],
                    "keystroke_count": len(ch2["statement"]),
                    "max_chunk_size": 1,
                    "quiz_answer": answer_q2,
                    "answer_keystroke_count": len(answer_q2),
                    "answer_max_chunk_size": 1,
                }
            ).encode("utf-8"),
        )
        self.assertEqual(code, 409)
        conflict = json.loads(body)
        self.assertTrue(conflict["already_answered"])
        # All rows now answered -> queue cleared! Same challenge_id now unlocks with statement alone!
        self.assertTrue(conflict["quiz_queue_empty"])
        self.assertEqual(self.sheet_rows[1]["answer"], "Answered directly in Google Sheets")

        code, _, body = await raw_http_request(
            "127.0.0.1",
            self.daemon.web_port,
            "POST",
            "/api/unlock",
            headers={"Content-Type": "application/json"},
            body=json.dumps(
                {
                    "challenge_id": ch2["challenge_id"],
                    "typed_text": ch2["statement"],
                    "keystroke_count": len(ch2["statement"]),
                    "max_chunk_size": 1,
                }
            ).encode("utf-8"),
        )
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])


if __name__ == "__main__":
    unittest.main()
