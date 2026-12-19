"""AWS request signing (Signature Version 4), credentials and the binary
event stream, for Amazon Bedrock's Converse API (#9). Standard library only:
no boto3.

Credentials are found the way the AWS command line finds them, minus the
parts that need AWS's own tools (SSO and instance roles):
  1. AWS_ACCESS_KEY_ID, AWS_SECRET_ACCESS_KEY and AWS_SESSION_TOKEN;
  2. the profile named by AWS_PROFILE (else "default") in
     ~/.aws/credentials (AWS_SHARED_CREDENTIALS_FILE) or ~/.aws/config
     (AWS_CONFIG_FILE).
The region comes from AWS_REGION, AWS_DEFAULT_REGION, the profile's region in
~/.aws/config, else us-east-1.
"""

from __future__ import annotations

import configparser
import datetime as dt
import hashlib
import hmac
import json
import os
import struct
import zlib
from dataclasses import dataclass
from pathlib import Path
from typing import Iterator, Mapping
from urllib.parse import quote, unquote, urlsplit

DEFAULT_REGION = "us-east-1"


@dataclass(frozen=True)
class Credentials:
    access_key: str
    secret_key: str
    token: str = ""


def _profile_name(env: Mapping[str, str]) -> str:
    return env.get("AWS_PROFILE") or env.get("AWS_DEFAULT_PROFILE") or "default"


def _read(path: Path) -> configparser.ConfigParser:
    parser = configparser.ConfigParser(interpolation=None)
    try:
        parser.read(path, encoding="utf-8")
    except (OSError, configparser.Error):
        pass
    return parser


def _files(env: Mapping[str, str], home: Path) -> tuple[Path, Path]:
    creds = Path(env.get("AWS_SHARED_CREDENTIALS_FILE") or home / ".aws" / "credentials").expanduser()
    config = Path(env.get("AWS_CONFIG_FILE") or home / ".aws" / "config").expanduser()
    return creds, config


def _section(parser: configparser.ConfigParser, names: tuple[str, ...]) -> Mapping[str, str] | None:
    for name in names:
        if parser.has_section(name):
            return parser[name]
    return None


def find_credentials(env: Mapping[str, str] | None = None, home: Path | None = None) -> Credentials | None:
    """AWS keys from the environment or the shared files, or None."""
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    if env.get("AWS_ACCESS_KEY_ID") and env.get("AWS_SECRET_ACCESS_KEY"):
        return Credentials(env["AWS_ACCESS_KEY_ID"], env["AWS_SECRET_ACCESS_KEY"], env.get("AWS_SESSION_TOKEN", ""))
    profile = _profile_name(env)
    creds_file, config_file = _files(env, home)
    for parser, names in ((_read(creds_file), (profile,)),
                          (_read(config_file), (f"profile {profile}", profile))):
        section = _section(parser, names)
        if section and section.get("aws_access_key_id") and section.get("aws_secret_access_key"):
            return Credentials(section["aws_access_key_id"].strip(), section["aws_secret_access_key"].strip(),
                               (section.get("aws_session_token") or "").strip())
    return None


def find_region(env: Mapping[str, str] | None = None, home: Path | None = None) -> str:
    env = os.environ if env is None else env
    home = Path.home() if home is None else home
    for key in ("AWS_REGION", "AWS_DEFAULT_REGION"):
        if env.get(key):
            return env[key].strip()
    profile = _profile_name(env)
    section = _section(_read(_files(env, home)[1]), (f"profile {profile}", profile))
    if section and section.get("region"):
        return section["region"].strip()
    return DEFAULT_REGION


# ------------------------------------------------------------ Signature Version 4
def _hmac(key: bytes, text: str) -> bytes:
    return hmac.new(key, text.encode("utf-8"), hashlib.sha256).digest()


def canonical_path(path: str) -> str:
    """The path as AWS signs it: every segment URI-encoded once more (all
    services but S3), so the %3A in a Bedrock model id is signed as %253A."""
    return quote(path or "/", safe="/-_.~")


def sign(method: str, url: str, headers: Mapping[str, str], body: bytes, creds: Credentials,
         region: str, service: str, now: dt.datetime | None = None) -> dict[str, str]:
    """`headers` plus x-amz-date, the session token if any, and Authorization.
    Every header given (and host) is signed."""
    now = (now or dt.datetime.now(dt.timezone.utc)).astimezone(dt.timezone.utc)
    stamp, day = now.strftime("%Y%m%dT%H%M%SZ"), now.strftime("%Y%m%d")
    parts = urlsplit(url)
    out = {k.lower(): str(v).strip() for k, v in headers.items()}
    out["host"] = parts.netloc
    out["x-amz-date"] = stamp
    if creds.token:
        out["x-amz-security-token"] = creds.token
    names = sorted(out)
    query = "&".join(sorted(
        f"{quote(unquote(k), safe='-_.~')}={quote(unquote(v), safe='-_.~')}"
        for k, _, v in (p.partition("=") for p in parts.query.split("&") if p)))
    canonical = "\n".join([
        method.upper(), canonical_path(parts.path), query,
        "".join(f"{n}:{' '.join(out[n].split())}\n" for n in names),
        ";".join(names), hashlib.sha256(body).hexdigest(),
    ])
    scope = f"{day}/{region}/{service}/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", stamp, scope, hashlib.sha256(canonical.encode("utf-8")).hexdigest()])
    key = _hmac(_hmac(_hmac(_hmac(("AWS4" + creds.secret_key).encode("utf-8"), day), region), service), "aws4_request")
    signature = hmac.new(key, to_sign.encode("utf-8"), hashlib.sha256).hexdigest()
    out["authorization"] = (f"AWS4-HMAC-SHA256 Credential={creds.access_key}/{scope}, "
                            f"SignedHeaders={';'.join(names)}, Signature={signature}")
    return out


# ------------------------------------------------------------ the event stream
class EventStreamError(ValueError):
    pass


def _header_value(data: bytes, i: int, kind: int) -> tuple[object, int]:
    if kind in (0, 1):
        return kind == 0, i
    sizes = {2: ">b", 3: ">h", 4: ">i", 5: ">q", 8: ">q"}
    if kind in sizes:
        fmt = sizes[kind]
        n = struct.calcsize(fmt)
        return struct.unpack_from(fmt, data, i)[0], i + n
    if kind in (6, 7):
        n = struct.unpack_from(">H", data, i)[0]
        raw = data[i + 2:i + 2 + n]
        return (raw.decode("utf-8") if kind == 7 else raw), i + 2 + n
    if kind == 9:
        return data[i:i + 16], i + 16
    raise EventStreamError(f"unknown header type {kind}")


def parse_message(frame: bytes) -> tuple[dict[str, object], bytes]:
    """(headers, payload) of one whole event-stream message."""
    total, hlen, prelude_crc = struct.unpack_from(">III", frame, 0)
    if total != len(frame):
        raise EventStreamError("message length does not match")
    if zlib.crc32(frame[:8]) != prelude_crc or zlib.crc32(frame[:-4]) != struct.unpack(">I", frame[-4:])[0]:
        raise EventStreamError("message checksum does not match")
    headers: dict[str, object] = {}
    i, end = 12, 12 + hlen
    while i < end:
        n = frame[i]
        name = frame[i + 1:i + 1 + n].decode("utf-8")
        value, i = _header_value(frame, i + 2 + n, frame[i + 1 + n])
        headers[name] = value
    return headers, frame[end:-4]


def encode_message(headers: Mapping[str, str], payload: bytes) -> bytes:
    """One event-stream message with string headers (tests build streams with it)."""
    head = b"".join(struct.pack(">B", len(k.encode())) + k.encode() + b"\x07" + struct.pack(">H", len(v.encode())) + v.encode()
                    for k, v in headers.items())
    total = 12 + len(head) + len(payload) + 4
    prelude = struct.pack(">II", total, len(head))
    start = prelude + struct.pack(">I", zlib.crc32(prelude)) + head + payload
    return start + struct.pack(">I", zlib.crc32(start))


class EventStream:
    """Splits the bytes of an event stream, fed in any pieces, into events."""

    def __init__(self) -> None:
        self._buf = bytearray()

    def feed(self, data: bytes) -> Iterator[dict]:
        """Each whole event so far, as {"type", "kind", "body"}: type is the
        event name (contentBlockDelta, metadata...) or the exception's name,
        kind is "event" or "exception", body the decoded JSON payload."""
        self._buf += data
        while len(self._buf) >= 12:
            total = struct.unpack_from(">I", self._buf, 0)[0]
            if total < 16:
                raise EventStreamError("bad message length")
            if len(self._buf) < total:
                return
            frame = bytes(self._buf[:total])
            del self._buf[:total]
            headers, payload = parse_message(frame)
            kind = str(headers.get(":message-type", "event"))
            name = str(headers.get(":event-type") or headers.get(":exception-type") or headers.get(":error-code") or "")
            try:
                body = json.loads(payload) if payload else {}
            except ValueError:
                body = {"message": payload.decode("utf-8", "replace")}
            if kind == "error" and headers.get(":error-message"):
                body = {"message": headers[":error-message"]}
            yield {"type": name, "kind": kind, "body": body if isinstance(body, dict) else {}}
