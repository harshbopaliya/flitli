"""Google Cloud Vertex AI (#4). Offline: the HTTP transport is mocked, and
neither google-auth nor gcloud is called for real."""

from __future__ import annotations

import asyncio
import json
import sys
import types

import httpx
import pytest

from flitli.config import load
from flitli.llm import Message, ModelError, get_model
from flitli.llm import vertex

REAL_GOOGLE_AUTH = vertex._google_auth  # the fixture below replaces it in every test
MSGS = [Message("system", "You are Flitli."), Message("user", "Namaste")]
SSE = (b'data: {"choices":[{"delta":{"content":"Theek hai"}}]}\n\n'
       b'data: {"choices":[{"delta":{"content":", ho gaya."}}],"usage":{"prompt_tokens":12,"completion_tokens":4}}\n\n'
       b"data: [DONE]\n\n")


@pytest.fixture(autouse=True)
def no_cloud(monkeypatch):
    """No real gcloud, google-auth or Google Cloud settings in tests."""
    for var in ("VERTEX_ACCESS_TOKEN", "GOOGLE_APPLICATION_CREDENTIALS", "GOOGLE_CLOUD_PROJECT", "GCLOUD_PROJECT",
                "CLOUDSDK_CORE_PROJECT", "GOOGLE_CLOUD_LOCATION", "GOOGLE_CLOUD_REGION", "FLITLI_VERTEX_BASE_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(vertex.shutil, "which", lambda name: None)
    monkeypatch.setattr(vertex, "_google_auth", lambda: None)
    vertex.forget_token()
    yield
    vertex.forget_token()


def collect(model) -> str:
    async def go() -> str:
        return "".join([t async for t in model.stream(MSGS, 100)])

    return asyncio.run(go())


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


def test_gemini_on_vertex_with_a_token(monkeypatch):
    monkeypatch.setenv("VERTEX_ACCESS_TOKEN", "ya29.token")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "my-proj")
    seen = {}

    def handler(req):
        seen["url"], seen["auth"], seen["body"] = str(req.url), req.headers["authorization"], json.loads(req.content)
        return httpx.Response(200, content=SSE)

    model = get_model("vertex:gemini-3.5-flash", load(), client=client(handler))
    assert collect(model) == "Theek hai, ho gaya."
    assert seen["url"] == ("https://aiplatform.googleapis.com/v1beta1/projects/my-proj/locations/global/"
                           "endpoints/openapi/chat/completions")
    assert seen["auth"] == "Bearer ya29.token"
    assert seen["body"]["model"] == "google/gemini-3.5-flash"
    assert (model.usage.input_tokens, model.usage.output_tokens) == (12, 4)


def test_region_and_partner_models(monkeypatch):
    monkeypatch.setenv("VERTEX_ACCESS_TOKEN", "t")
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "p")
    monkeypatch.setenv("GOOGLE_CLOUD_LOCATION", "asia-south1")
    seen = {}

    def handler(req):
        seen["url"], seen["model"] = str(req.url), json.loads(req.content)["model"]
        return httpx.Response(200, content=SSE)

    model = get_model("vertex:meta/llama-4-maverick-17b-128e-instruct-maas", load(), client=client(handler))
    collect(model)
    assert seen["url"].startswith("https://asia-south1-aiplatform.googleapis.com/v1beta1/projects/p/locations/asia-south1/")
    assert seen["model"] == "meta/llama-4-maverick-17b-128e-instruct-maas"


def test_the_project_comes_from_the_service_account_file(monkeypatch, tmp_path):
    key = tmp_path / "sa.json"
    key.write_text(json.dumps({"type": "service_account", "project_id": "from-file"}), encoding="utf-8")
    monkeypatch.setenv("GOOGLE_APPLICATION_CREDENTIALS", str(key))
    assert vertex.project() == "from-file"
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "from-env")
    assert vertex.project() == "from-env"


def test_google_auth_is_used_when_installed(monkeypatch):
    import datetime as dt

    made = []

    class Creds:
        token = None
        expiry = dt.datetime.now() + dt.timedelta(hours=1)

        def refresh(self, request):
            made.append(request)
            self.token = "ya29.from-service-account"

    auth = types.ModuleType("google.auth")
    auth.default = lambda scopes: (Creds(), "proj")
    transport = types.ModuleType("google.auth.transport")
    requests_mod = types.ModuleType("google.auth.transport.requests")
    requests_mod.Request = lambda: "request"
    google = types.ModuleType("google")
    google.auth = auth
    auth.transport = transport
    transport.requests = requests_mod
    monkeypatch.setitem(sys.modules, "google", google)
    monkeypatch.setitem(sys.modules, "google.auth", auth)
    monkeypatch.setitem(sys.modules, "google.auth.transport", transport)
    monkeypatch.setitem(sys.modules, "google.auth.transport.requests", requests_mod)
    monkeypatch.setattr(vertex, "_google_auth", REAL_GOOGLE_AUTH)
    assert vertex.access_token() == "ya29.from-service-account"
    assert vertex.access_token() == "ya29.from-service-account" and len(made) == 1  # kept, not made again


def test_gcloud_is_the_fallback_and_its_token_is_kept(monkeypatch):
    calls = []
    monkeypatch.setattr(vertex.shutil, "which", lambda name: "/usr/bin/gcloud" if name == "gcloud" else None)

    class Done:
        def __init__(self, out):
            self.returncode, self.stdout = 0, out

    def run(argv, **kw):
        calls.append(argv[1:])
        return Done("ya29.gcloud\n" if "print-access-token" in argv else "gcloud-proj\n")

    monkeypatch.setattr(vertex.subprocess, "run", run)
    assert vertex.access_token() == "ya29.gcloud"
    assert vertex.access_token() == "ya29.gcloud"
    assert vertex.project() == "gcloud-proj"
    assert calls == [["auth", "print-access-token"], ["config", "get-value", "project"]]


def test_no_sign_in_says_how(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "p")
    model = get_model("vertex:gemini-3.5-flash", load(), client=client(lambda r: httpx.Response(500)))
    with pytest.raises(ModelError, match="no Google Cloud sign-in for vertex"):
        collect(model)
    monkeypatch.delenv("GOOGLE_CLOUD_PROJECT")
    monkeypatch.setenv("VERTEX_ACCESS_TOKEN", "t")
    model = get_model("vertex:gemini-3.5-flash", load(), client=client(lambda r: httpx.Response(500)))
    with pytest.raises(ModelError, match="no Google Cloud project for vertex"):
        collect(model)


def test_an_expired_token_is_made_again_once(monkeypatch):
    monkeypatch.setenv("GOOGLE_CLOUD_PROJECT", "p")
    tokens = iter(["old", "new"])
    monkeypatch.setattr(vertex, "_google_auth", lambda: (next(tokens), 10 ** 12))
    sent = []

    def handler(req):
        sent.append(req.headers["authorization"])
        if req.headers["authorization"] == "Bearer old":
            return httpx.Response(401, json={"error": {"message": "token expired"}})
        return httpx.Response(200, content=SSE)

    model = get_model("vertex:gemini-3.5-flash", load(), client=client(handler))
    assert collect(model) == "Theek hai, ho gaya."
    assert sent == ["Bearer old", "Bearer new"]


def test_a_vertex_brain_can_also_see_the_screen():
    cfg = load(provider="vertex:gemini-3.5-flash")
    assert cfg.screen_spec() == "vertex:gemini-3.5-flash"
