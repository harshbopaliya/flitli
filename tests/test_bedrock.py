"""Amazon Bedrock through the Converse API (#9). Offline: the HTTP transport
is mocked, and the stream is built with the same event-stream framing AWS
sends."""

from __future__ import annotations

import asyncio
import datetime as dt
import json

import httpx
import pytest

from flitli.config import load
from flitli.llm import Message, ModelError, get_model
from flitli.llm import aws
from flitli.llm.bedrock import Bedrock

NOW = dt.datetime(2015, 8, 30, 12, 36, tzinfo=dt.timezone.utc)
EXAMPLE = aws.Credentials("AKIDEXAMPLE", "wJalrXUtnFEMI/K7MDENG+bPxRfiCYEXAMPLEKEY")
PNG = b"\x89PNG\r\n\x1a\n" + b"\0" * 16
MSGS = [Message("system", "You are Flitli."), Message("user", "Namaste"), Message("assistant", "Haan?"),
        Message("user", "What is on screen?", [PNG])]


def event(name: str, body: dict) -> bytes:
    return aws.encode_message({":event-type": name, ":content-type": "application/json", ":message-type": "event"},
                              json.dumps(body).encode())


def exception(name: str, message: str) -> bytes:
    return aws.encode_message({":exception-type": name, ":content-type": "application/json",
                               ":message-type": "exception"}, json.dumps({"message": message}).encode())


REPLY = b"".join([
    event("messageStart", {"role": "assistant"}),
    event("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "Theek hai, "}}),
    event("contentBlockDelta", {"contentBlockIndex": 0, "delta": {"text": "Chrome khol raha hoon."}}),
    event("contentBlockStop", {"contentBlockIndex": 0}),
    event("messageStop", {"stopReason": "end_turn"}),
    event("metadata", {"usage": {"inputTokens": 120, "outputTokens": 9, "cacheReadInputTokens": 30}}),
])


def collect(model, messages=MSGS) -> str:
    async def go() -> str:
        return "".join([t async for t in model.stream(messages, 200)])

    return asyncio.run(go())


def client(handler) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


# ------------------------------------------------------------ signing
@pytest.mark.parametrize("method,url,signature", [
    # AWS's own Signature Version 4 test suite (get-vanilla, post-vanilla, get-vanilla-query-order-key-case)
    ("GET", "https://example.amazonaws.com/", "5fa00fa31553b73ebf1942676e86291e8372ff2a2260956d9b8aae1d763fbf31"),
    ("POST", "https://example.amazonaws.com/", "5da7c1a2acd57cee7505fc6676e4e544621c30862966e37dddb68e92efbe5d6b"),
    ("GET", "https://example.amazonaws.com/?Param2=value2&Param1=value1",
     "b97d918cfa904a5beff61c982a1b6f458b799221646efd99d3219ec94cdf2500"),
])
def test_signatures_match_aws_test_suite(method, url, signature):
    headers = aws.sign(method, url, {}, b"", EXAMPLE, "us-east-1", "service", NOW)
    assert headers["authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIDEXAMPLE/20150830/us-east-1/service/aws4_request, "
        f"SignedHeaders=host;x-amz-date, Signature={signature}")
    assert headers["x-amz-date"] == "20150830T123600Z" and headers["host"] == "example.amazonaws.com"


def test_a_session_token_is_signed_and_the_model_id_is_encoded_twice():
    creds = aws.Credentials("AKID", "secret", "session-token")
    headers = aws.sign("POST", "https://bedrock-runtime.ap-south-1.amazonaws.com/model/x.y-v1%3A0/converse-stream",
                       {"content-type": "application/json"}, b"{}", creds, "ap-south-1", "bedrock", NOW)
    assert headers["x-amz-security-token"] == "session-token"
    assert "SignedHeaders=content-type;host;x-amz-date;x-amz-security-token" in headers["authorization"]
    assert aws.canonical_path("/model/x.y-v1%3A0/converse-stream") == "/model/x.y-v1%253A0/converse-stream"


# ------------------------------------------------------------ credentials and region
def test_credentials_from_env_then_profile_files(tmp_path):
    env = {"AWS_ACCESS_KEY_ID": "AKENV", "AWS_SECRET_ACCESS_KEY": "s1", "AWS_SESSION_TOKEN": "t1"}
    assert aws.find_credentials(env, tmp_path) == aws.Credentials("AKENV", "s1", "t1")
    (tmp_path / ".aws").mkdir()
    (tmp_path / ".aws" / "credentials").write_text(
        "[default]\naws_access_key_id = AKDEF\naws_secret_access_key = s2\n\n"
        "[work]\naws_access_key_id = AKWORK\naws_secret_access_key = s3\naws_session_token = t3\n", encoding="utf-8")
    (tmp_path / ".aws" / "config").write_text(
        "[default]\nregion = ap-south-1\n\n[profile cfgonly]\naws_access_key_id = AKCFG\naws_secret_access_key = s4\n"
        "region = eu-west-1\n", encoding="utf-8")
    assert aws.find_credentials({}, tmp_path) == aws.Credentials("AKDEF", "s2")
    assert aws.find_credentials({"AWS_PROFILE": "work"}, tmp_path) == aws.Credentials("AKWORK", "s3", "t3")
    assert aws.find_credentials({"AWS_PROFILE": "cfgonly"}, tmp_path) == aws.Credentials("AKCFG", "s4")
    assert aws.find_credentials({"AWS_PROFILE": "nobody"}, tmp_path) is None
    assert aws.find_region({}, tmp_path) == "ap-south-1"
    assert aws.find_region({"AWS_PROFILE": "cfgonly"}, tmp_path) == "eu-west-1"
    assert aws.find_region({"AWS_REGION": "us-west-2"}, tmp_path) == "us-west-2"
    assert aws.find_region({}, tmp_path / "none") == "us-east-1"


def test_the_endpoint_follows_the_region(monkeypatch):
    assert get_model("bedrock:m", load()).base_url == "https://bedrock-runtime.us-east-1.amazonaws.com"
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    assert get_model("aws:m", load()).base_url == "https://bedrock-runtime.ap-south-1.amazonaws.com"
    # an endpoint set for the older OpenAI-style route still works, and names the region to sign for
    monkeypatch.setenv("FLITLI_BEDROCK_BASE_URL", "https://bedrock-runtime.eu-west-1.amazonaws.com/openai/v1")
    model = get_model("bedrock:m", load())
    assert model.base_url == "https://bedrock-runtime.eu-west-1.amazonaws.com" and model.region == "eu-west-1"


# ------------------------------------------------------------ the request and the stream
def test_converse_request_with_aws_credentials(monkeypatch):
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDTEST")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    monkeypatch.setenv("AWS_REGION", "ap-south-1")
    seen = {}

    def handler(req: httpx.Request) -> httpx.Response:
        seen["url"], seen["headers"], seen["body"] = str(req.url), req.headers, json.loads(req.content)
        return httpx.Response(200, content=REPLY, headers={"content-type": "application/vnd.amazon.eventstream"})

    model = get_model("bedrock:anthropic.claude-haiku-5-5-v1:0", load(), client=client(handler))
    assert collect(model) == "Theek hai, Chrome khol raha hoon."
    assert seen["url"] == ("https://bedrock-runtime.ap-south-1.amazonaws.com/model/"
                           "anthropic.claude-haiku-5-5-v1%3A0/converse-stream")
    auth = seen["headers"]["authorization"]
    assert auth.startswith("AWS4-HMAC-SHA256 Credential=AKIDTEST/") and "/ap-south-1/bedrock/aws4_request" in auth
    body = seen["body"]
    assert body["system"] == [{"text": "You are Flitli."}]
    assert [t["role"] for t in body["messages"]] == ["user", "assistant", "user"]
    last = body["messages"][-1]["content"]
    assert last[0]["image"]["format"] == "png" and last[0]["image"]["source"]["bytes"]
    assert last[1] == {"text": "What is on screen?"}
    assert body["inferenceConfig"]["maxTokens"] == 200
    # thinking is off for Claude, as with the Anthropic API
    assert body["additionalModelRequestFields"]["thinking"] == {"type": "disabled"}
    assert (model.usage.input_tokens, model.usage.output_tokens, model.usage.cached_tokens) == (150, 9, 30)


def test_a_bedrock_api_key_is_sent_as_a_bearer_token(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "bedrock-key")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "AKIDTEST")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "secret")
    seen = {}

    def handler(req):
        seen.update(req.headers)
        return httpx.Response(200, content=REPLY)

    model = get_model("bedrock:meta.llama4-maverick-17b-instruct-v1:0", load(), client=client(handler))
    assert collect(model).startswith("Theek hai")
    assert seen["authorization"] == "Bearer bedrock-key"
    assert "additionalModelRequestFields" not in model.payload(MSGS, 10)  # only Claude gets thinking fields


def test_no_credentials_says_how_to_sign_in():
    model = get_model("bedrock:mistral.mistral-large-2407-v1:0", load(), client=client(lambda r: httpx.Response(500)))
    with pytest.raises(ModelError, match="no AWS credentials for bedrock"):
        collect(model)


def test_the_stream_arrives_in_any_pieces(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "k")

    class Pieces(httpx.AsyncByteStream):
        async def __aiter__(self):
            for i in range(0, len(REPLY), 7):
                yield REPLY[i:i + 7]

    model = get_model("bedrock:amazon.nova-lite-v1:0", load(),
                      client=client(lambda r: httpx.Response(200, stream=Pieces())))
    assert collect(model) == "Theek hai, Chrome khol raha hoon."


def test_throttling_before_the_reply_is_retried_and_errors_after_are_not(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "k")
    monkeypatch.setattr("flitli.llm.bedrock.retry_delay", lambda attempt, after: 0)
    calls = []

    def handler(req):
        calls.append(1)
        if len(calls) == 1:
            return httpx.Response(429, json={"message": "Too many requests"})
        if len(calls) == 2:
            return httpx.Response(200, content=exception("throttlingException", "slow down"))
        return httpx.Response(200, content=REPLY)

    model = get_model("bedrock:amazon.nova-lite-v1:0", load(), client=client(handler))
    assert collect(model).startswith("Theek hai") and len(calls) == 3

    broken = event("contentBlockDelta", {"delta": {"text": "Half"}}) + exception("modelStreamErrorException", "boom")
    model = get_model("bedrock:amazon.nova-lite-v1:0", load(),
                      client=client(lambda r: httpx.Response(200, content=broken)))
    with pytest.raises(ModelError, match="modelStreamErrorException: boom"):
        collect(model)


def test_an_http_error_is_reported_without_the_key(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "bedrock-secret-token-123")

    def handler(req):
        return httpx.Response(400, json={"message": "The provided model identifier is invalid. bedrock-secret-token-123"})

    model = get_model("bedrock:nope", load(), client=client(handler))
    with pytest.raises(ModelError) as err:
        collect(model)
    assert "HTTP 400" in str(err.value) and "bedrock-secret-token-123" not in str(err.value)


def test_a_refused_thinking_field_falls_back(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "k")
    sent = []

    def handler(req):
        body = json.loads(req.content)
        sent.append(body.get("additionalModelRequestFields"))
        if body.get("additionalModelRequestFields"):
            return httpx.Response(400, json={"message": "thinking: Extra inputs are not permitted"})
        return httpx.Response(200, content=REPLY)

    model = get_model("bedrock:anthropic.claude-3-haiku-20240307-v1:0", load(), client=client(handler))
    assert collect(model).startswith("Theek hai")
    assert sent[-1] is None and len(sent) >= 2


def test_list_models_reads_the_accounts_text_models(monkeypatch):
    monkeypatch.setenv("AWS_BEARER_TOKEN_BEDROCK", "k")

    def handler(req):
        assert str(req.url) == "https://bedrock.us-east-1.amazonaws.com/foundation-models?byOutputModality=TEXT"
        return httpx.Response(200, json={"modelSummaries": [{"modelId": "anthropic.claude-haiku-5-5-v1:0"},
                                                            {"modelId": "meta.llama4-scout-17b-instruct-v1:0"}]})

    model = get_model("bedrock:x", load(), client=client(handler))
    assert asyncio.run(model.list_models()) == ["anthropic.claude-haiku-5-5-v1:0", "meta.llama4-scout-17b-instruct-v1:0"]


def test_event_stream_checks_its_checksums():
    frame = bytearray(event("contentBlockDelta", {"delta": {"text": "x"}}))
    frame[-6] ^= 1
    with pytest.raises(aws.EventStreamError):
        list(aws.EventStream().feed(bytes(frame)))


def test_a_bedrock_brain_can_also_see_the_screen():
    cfg = load(provider="bedrock:anthropic.claude-haiku-5-5-v1:0")
    assert cfg.screen_spec() == "bedrock:anthropic.claude-haiku-5-5-v1:0"
    assert isinstance(get_model("bedrock:m", load()), Bedrock)
