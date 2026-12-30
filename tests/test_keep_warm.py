"""The model's connection stays open between tasks (llm/warm.py)."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
import pytest

from flitli import config
from flitli.llm import base, warm
from flitli.llm.base import Message, ModelError
from flitli.llm.openai_chat import OpenAIChat


class _Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"  # keep-alive, like a real provider

    def setup(self):
        super().setup()
        self.server.connections += 1

    def log_message(self, *args):
        pass

    def do_HEAD(self):
        self.server.heads += 1
        self.send_response(404)
        self.send_header("content-length", "0")
        self.end_headers()

    def do_POST(self):
        self.rfile.read(int(self.headers.get("content-length") or 0))
        if self.server.status != 200:
            body = json.dumps({"error": {"message": "bad request"}}).encode()
            self.send_response(self.server.status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        events = [{"choices": [{"delta": {"content": word}}]} for word in ("hello ", "there")]
        body = "".join(f"data: {json.dumps(e)}\n\n" for e in events) + "data: [DONE]\n\n"
        raw = body.encode()
        self.send_response(200)
        self.send_header("content-type", "text/event-stream")
        self.send_header("content-length", str(len(raw)))
        self.end_headers()
        self.wfile.write(raw)


@pytest.fixture
def server():
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    srv.connections = srv.heads = 0
    srv.status = 200
    srv.daemon_threads = True
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield srv
    srv.shutdown()
    srv.server_close()


def _model(srv) -> OpenAIChat:
    return OpenAIChat("m", "key", f"http://127.0.0.1:{srv.server_address[1]}/v1", vendor="openai")


def _task(model) -> str:
    """One task: its own event loop, as flitli live runs each task."""
    async def run():
        return "".join([t async for t in model.stream([Message("user", "hi")], max_tokens=20)])

    return asyncio.run(base.with_client_cleanup(run()))


def test_without_it_every_task_opens_a_new_connection(server):
    model = _model(server)
    assert _task(model) == "hello there"
    assert _task(model) == "hello there"
    assert server.connections == 2


def test_one_task_reuses_its_connection_after_done(server):
    """A reply that ends with [DONE] is read to its end, so the next reply in
    the same task goes over the same connection (HTTP/1.1, no h2 package)."""
    model = _model(server)

    async def two():
        a = "".join([t async for t in model.stream([Message("user", "hi")], max_tokens=20)])
        b = "".join([t async for t in model.stream([Message("user", "hi")], max_tokens=20)])
        return a + "|" + b

    assert asyncio.run(base.with_client_cleanup(two())) == "hello there|hello there"
    assert server.connections == 1


def test_with_it_the_next_task_reuses_the_open_connection(server):
    warm.start()
    model = _model(server)
    assert model.pooled()
    assert _task(model) == "hello there"
    assert _task(model) == "hello there"
    assert _task(model) == "hello there"
    assert server.connections == 1


def test_the_warm_up_opens_the_connection_the_first_task_then_uses(server):
    warm.start()
    model = _model(server)
    asyncio.run(base.with_client_cleanup(model.warm()))  # what flitli live does at start
    assert server.heads == 1 and server.connections == 1
    assert _task(model) == "hello there"
    assert server.connections == 1


def test_a_refused_request_raises_the_providers_error_not_a_stop(server):
    warm.start()
    server.status = 400
    with pytest.raises(ModelError, match="400"):
        _task(_model(server))
    server.status = 200
    assert _task(_model(server)) == "hello there"  # the pool is still fine


def test_a_client_given_at_creation_wins(server):
    warm.start()
    model = OpenAIChat("m", "k", "http://x/v1", vendor="openai",
                       client=httpx.AsyncClient(transport=httpx.MockTransport(lambda r: httpx.Response(500))))
    assert not model.pooled()


def test_get_json_goes_through_it(server):
    warm.start()
    model = _model(server)

    async def get():
        return await model.get_json(f"http://127.0.0.1:{server.server_address[1]}/v1/models")

    with pytest.raises(ModelError):  # the test server answers GET with 501
        asyncio.run(get())
    assert server.connections == 1


def test_stopping_a_reply_midway_stops_its_request():
    gate = threading.Event()

    async def slow_body():
        yield b'data: {"choices":[{"delta":{"content":"one "}}]}\n\n'
        while not gate.is_set():
            await asyncio.sleep(0.01)
        yield b'data: {"choices":[{"delta":{"content":"two"}}]}\n\n'

    def handler(request):
        if request.method == "HEAD":
            return httpx.Response(404)
        return httpx.Response(200, headers={"content-type": "text/event-stream"}, content=slow_body())

    pool = warm.start(transport=httpx.MockTransport(handler))
    model = OpenAIChat("m", "k", "https://api.example.com/v1", vendor="openai")

    async def first_word():
        async for text in model.stream([Message("user", "hi")], max_tokens=20):
            return text

    started = time.monotonic()
    assert asyncio.run(first_word()) == "one "
    assert time.monotonic() - started < 5  # did not wait for the rest
    gate.set()
    time.sleep(0.1)
    assert not [t for t in asyncio.all_tasks(pool.loop) if t is not pool._keeper]  # nothing left running


def test_it_keeps_the_connection_open_while_in_use_and_lets_it_go_when_idle():
    heads = []

    def handler(request):
        heads.append(time.monotonic())
        return httpx.Response(404)

    pool = warm.start(keep_s=0.05, idle_s=0.4, transport=httpx.MockTransport(handler))
    asyncio.run(warm.prime("https://api.example.com/"))
    time.sleep(0.3)
    assert pool.pings >= 2
    time.sleep(0.5)  # idle now
    count = len(heads)
    time.sleep(0.3)
    assert len(heads) == count


def test_stop_puts_things_back():
    warm.start()
    assert warm.active()
    warm.stop()
    assert not warm.active()
    assert not OpenAIChat("m", "k", "https://x/v1").pooled()


def test_keep_warm_is_on_by_default_and_can_be_turned_off(monkeypatch):
    assert config.load().keep_warm is True
    monkeypatch.setenv("FLITLI_KEEP_WARM", "off")
    assert config.load().keep_warm is False
    monkeypatch.setenv("FLITLI_KEEP_WARM", "maybe")
    with pytest.raises(config.ConfigError):
        config.load()


def _live(cfg, tmp_path):
    from flitli.live import Live

    return Live(cfg, lambda e: None, speak=False, cwd=str(tmp_path), screen=False)


def test_flitli_live_starts_it_at_start(tmp_path, monkeypatch):
    from flitli.hands import apps

    monkeypatch.setattr(apps, "installed", lambda fresh=False: {})
    cfg = config.load(provider="fake", stt="fake:")
    _live(cfg, tmp_path).warm_start().join(10)
    assert warm.active()


def test_flitli_live_leaves_it_off_when_turned_off(tmp_path, monkeypatch):
    from flitli.hands import apps

    monkeypatch.setattr(apps, "installed", lambda fresh=False: {})
    monkeypatch.setenv("FLITLI_KEEP_WARM", "false")
    cfg = config.load(provider="fake", stt="fake:")
    _live(cfg, tmp_path).warm_start().join(10)
    assert not warm.active()


# ------------------------------------------------------------ speech-to-text goes through it too
def _stt_server(status=200):
    class STT(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def setup(self):
            super().setup()
            self.server.connections += 1

        def log_message(self, *args):
            pass

        def do_HEAD(self):
            self.send_response(404)
            self.send_header("content-length", "0")
            self.end_headers()

        def do_POST(self):
            self.rfile.read(int(self.headers.get("content-length") or 0))
            body = json.dumps({"transcript": "hello", "language_code": "en-IN", "text": "hello"}).encode()
            self.send_response(status)
            self.send_header("content-type", "application/json")
            self.send_header("content-length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

    srv = ThreadingHTTPServer(("127.0.0.1", 0), STT)
    srv.connections = 0
    srv.daemon_threads = True
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def test_speech_to_text_reuses_the_open_connection():
    from flitli.voice.stt import OpenAISTT, SarvamSTT

    srv = _stt_server()
    try:
        url = f"http://127.0.0.1:{srv.server_address[1]}"
        warm.start()
        sarvam = SarvamSTT("k", url, "saarika:v3", "en", "transcribe")
        sarvam.hints = False
        other = OpenAISTT("groq", "whisper", "k", url + "/v1", "en")
        pcm = b"\0\0" * 1600
        for _ in range(2):
            assert asyncio.run(sarvam.transcribe(pcm)).text == "hello"
            assert asyncio.run(other.transcribe(pcm)).text == "hello"
        assert srv.connections == 1
    finally:
        srv.shutdown()
        srv.server_close()


def test_speech_to_text_without_it_opens_one_each_time():
    from flitli.voice.stt import SarvamSTT

    srv = _stt_server()
    try:
        sarvam = SarvamSTT("k", f"http://127.0.0.1:{srv.server_address[1]}", "saarika:v3", "en", "transcribe")
        sarvam.hints = False
        for _ in range(2):
            assert asyncio.run(sarvam.transcribe(b"\0\0" * 1600)).text == "hello"
        assert srv.connections == 2
    finally:
        srv.shutdown()
        srv.server_close()


def test_flitli_live_opens_the_speech_to_text_connection_too(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import flitli.voice.stt as stt_mod

    heads = []
    warm.start(transport=httpx.MockTransport(lambda r: heads.append(str(r.url)) or httpx.Response(404)))
    monkeypatch.setattr(stt_mod, "make_stt", lambda spec, cfg: SimpleNamespace(base_url="https://api.sarvam.ai"))
    _live(config.load(provider="fake", stt="fake:"), tmp_path)._warm_stt()
    assert heads == ["https://api.sarvam.ai/"]


def test_flitli_live_opens_the_screen_models_connection_too(tmp_path, monkeypatch):
    from types import SimpleNamespace

    import flitli.llm as llm_mod
    import flitli.voice.stt as stt_mod
    from flitli.live import Live

    heads = []
    warm.start(transport=httpx.MockTransport(lambda r: heads.append(str(r.url)) or httpx.Response(404)))
    monkeypatch.setattr(stt_mod, "make_stt", lambda spec, cfg: SimpleNamespace(base_url="https://api.sarvam.ai"))
    monkeypatch.setattr(llm_mod, "get_model", lambda spec, cfg: SimpleNamespace(
        base_url="https://generativelanguage.googleapis.com/v1beta"))
    cfg = config.load(provider="fake", stt="fake:")
    monkeypatch.setattr(type(cfg), "screen_spec", lambda self: "gemini:x")
    Live(cfg, lambda e: None, speak=False, cwd=str(tmp_path), screen=True)._warm_stt()
    assert heads == ["https://api.sarvam.ai/", "https://generativelanguage.googleapis.com/"]
