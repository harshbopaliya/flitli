"""flitli doctor --net times a new connection against a kept-open one."""

from __future__ import annotations

import asyncio
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from flitli import config, netcheck


class _H(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def setup(self):
        super().setup()
        self.server.connections += 1

    def log_message(self, *a):
        pass

    def do_HEAD(self):
        self.send_response(404)
        self.send_header("content-length", "0")
        self.end_headers()


def test_time_host_opens_a_new_connection_each_time_then_keeps_one():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _H)
    srv.connections, srv.daemon_threads = 0, True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        new, kept = asyncio.run(netcheck.time_host(f"http://127.0.0.1:{srv.server_address[1]}/", tries=3))
        assert new >= 0 and kept >= 0
        assert srv.connections == 3 + 1  # three new ones, then one kept open
    finally:
        srv.shutdown()
        srv.server_close()


def test_hosts_lists_each_https_service_once(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    monkeypatch.setenv("SARVAM_API_KEY", "k")
    cfg = config.load(provider="openai:gpt-6.2-sol", screen="openai:gpt-6.2-sol")
    found = netcheck.hosts(cfg)
    assert ("Model (the brain)", "https://api.openai.com/") in found
    assert [u for _, u in found].count("https://api.openai.com/") == 1
    assert ("Speech-to-text", "https://api.sarvam.ai/") in found


def test_main_prints_the_saving(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "k")
    cfg = config.load(provider="openai:gpt-6.2-sol", stt="fake:")
    lines = []

    async def timer(url):
        return 800.0, 150.0

    assert netcheck.main(cfg, printer=lines.append, timer=timer) == 0
    assert any("api.openai.com" in line and "saves  650 ms" in line for line in lines)


def test_main_without_keys():
    lines = []
    assert netcheck.main(config.load(provider="fake", stt="fake:"), printer=lines.append) == 1
    assert "No service" in lines[0]


def test_doctor_net_flag(monkeypatch):
    from flitli import cli

    called = []
    monkeypatch.setattr(netcheck, "main", lambda cfg: called.append(cfg) or 0)
    assert cli.main(["doctor", "--net"]) == 0 and called
