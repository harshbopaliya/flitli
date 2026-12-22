"""Google Cloud Vertex AI (#4), through Vertex's OpenAI-compatible endpoint:
`vertex:gemini-3.5-flash`, or a partner or open model by its Vertex name
(`vertex:meta/llama-4-maverick-17b-128e-instruct-maas`).

Sign-in, first found wins:
  1. VERTEX_ACCESS_TOKEN: an OAuth access token you made yourself;
  2. google-auth (the `vertex` extra): a service-account file named by
     GOOGLE_APPLICATION_CREDENTIALS, or your `gcloud auth application-default
     login`;
  3. the gcloud command line: `gcloud auth print-access-token`.
The project comes from GOOGLE_CLOUD_PROJECT, the service-account file, else
`gcloud config get-value project`; the region from GOOGLE_CLOUD_LOCATION
(default: global). Tokens are kept until a few minutes before they expire.
"""

from __future__ import annotations

import contextlib
import json
import os
import shutil
import subprocess
import threading
import time
from pathlib import Path

from .base import ModelError
from .openai_chat import OpenAIChat

SCOPE = "https://www.googleapis.com/auth/cloud-platform"
DEFAULT_LOCATION = "global"
TOKEN_LIFE_S = 3000  # a gcloud token lasts an hour; get a new one after 50 minutes
_lock = threading.Lock()
_cache: dict[str, tuple[str, float]] = {}  # how the token was made -> (token, made at)


def location() -> str:
    return (os.environ.get("GOOGLE_CLOUD_LOCATION") or os.environ.get("GOOGLE_CLOUD_REGION") or DEFAULT_LOCATION).strip()


def _gcloud(*args: str) -> str:
    exe = shutil.which("gcloud")
    if not exe:
        return ""
    argv = [exe, *args]
    if exe.lower().endswith((".cmd", ".bat")):
        argv = ["cmd", "/c", *argv]
    try:
        proc = subprocess.run(argv, capture_output=True, text=True, timeout=30, stdin=subprocess.DEVNULL)
    except (OSError, subprocess.TimeoutExpired):
        return ""
    return proc.stdout.strip() if proc.returncode == 0 else ""


def project() -> str:
    for key in ("GOOGLE_CLOUD_PROJECT", "GCLOUD_PROJECT", "CLOUDSDK_CORE_PROJECT"):
        if os.environ.get(key):
            return os.environ[key].strip()
    path = os.environ.get("GOOGLE_APPLICATION_CREDENTIALS")
    if path:
        try:
            data = json.loads(Path(path).expanduser().read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("project_id"):
                return str(data["project_id"])
        except (OSError, ValueError):
            pass
    return _gcloud("config", "get-value", "project")


def endpoint(project_id: str, where: str) -> str:
    host = "aiplatform.googleapis.com" if where == "global" else f"{where}-aiplatform.googleapis.com"
    return f"https://{host}/v1beta1/projects/{project_id}/locations/{where}/endpoints/openapi"


def _google_auth() -> tuple[str, float] | None:
    """A token from google-auth (service account or application-default login), or None when not installed."""
    try:
        import google.auth
        import google.auth.transport.requests
    except ImportError:
        return None
    try:
        creds, _ = google.auth.default(scopes=[SCOPE])
        creds.refresh(google.auth.transport.requests.Request())
    except Exception as exc:  # no credentials, a bad file, no network
        raise ModelError(f"vertex sign-in failed: {type(exc).__name__}: {exc}") from None
    expiry = getattr(creds, "expiry", None)
    life = (expiry.timestamp() - time.time() - 300) if expiry is not None else TOKEN_LIFE_S
    return creds.token, time.monotonic() + max(60.0, min(life, TOKEN_LIFE_S))


def access_token() -> str:
    """An OAuth access token for Vertex, made once and reused until it is nearly expired."""
    if os.environ.get("VERTEX_ACCESS_TOKEN"):
        return os.environ["VERTEX_ACCESS_TOKEN"].strip()
    with _lock:
        held = _cache.get("token")
        if held and time.monotonic() < held[1]:
            return held[0]
        made = _google_auth()
        if made is None:
            token = _gcloud("auth", "print-access-token")
            if not token:
                raise ModelError(
                    "no Google Cloud sign-in for vertex: set GOOGLE_APPLICATION_CREDENTIALS to a service-account file "
                    '(and pip install -e ".[vertex]"), or run `gcloud auth login`, or set VERTEX_ACCESS_TOKEN')
            made = (token, time.monotonic() + TOKEN_LIFE_S)
        _cache["token"] = made
        return made[0]


def forget_token() -> None:
    with _lock:
        _cache.clear()


class Vertex(OpenAIChat):
    def __post_init__(self) -> None:
        if "/" not in self.model:  # Gemini by its own name; partner and open models are publisher/model
            self.model = f"google/{self.model}"
        if not self.base_url:
            self._project = ""  # found on first use: it may run gcloud

    def _url(self) -> str:
        if self.base_url:
            return self.base_url
        if not self._project:
            self._project = project()
            if not self._project:
                raise ModelError("no Google Cloud project for vertex: set GOOGLE_CLOUD_PROJECT")
        self.base_url = endpoint(self._project, location())
        return self.base_url

    def headers(self) -> dict[str, str]:
        return {"content-type": "application/json", "authorization": f"Bearer {access_token()}"}

    async def warm(self) -> None:
        return None  # finding the project may run gcloud; the first call opens the connection

    async def list_models(self) -> list[str] | None:
        return None

    async def stream(self, messages, max_tokens: int = 1500):
        self._url()
        for attempt in (1, 2):
            started = False
            try:
                async with contextlib.aclosing(super().stream(messages, max_tokens)) as texts:
                    async for text in texts:
                        started = True
                        yield text
                return
            except ModelError as exc:  # a token that expired early: sign in again once
                if started or attempt == 2 or "HTTP 401" not in str(exc) or os.environ.get("VERTEX_ACCESS_TOKEN"):
                    raise
                forget_token()
