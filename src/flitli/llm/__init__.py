"""Chat models from any provider, picked by one "vendor:model" string."""

from __future__ import annotations

import httpx

from ..config import Config, ConfigError, split_spec
from .anthropic import Anthropic
from .azure import Azure
from .base import ChatModel, Message, ModelError, Usage
from .fake import Fake
from .gemini import Gemini
from .openai_chat import OpenAIChat
from .router import Router
from .sarvam import Sarvam

__all__ = ["ChatModel", "Message", "ModelError", "Router", "Usage", "get_model"]

ADAPTERS = {"openai": OpenAIChat, "anthropic": Anthropic, "gemini": Gemini, "sarvam": Sarvam, "azure": Azure}


def get_model(spec: str, config: Config, client: httpx.AsyncClient | None = None) -> ChatModel:
    vendor_name, model = split_spec(spec)
    vendor = config.vendor(vendor_name)
    if vendor.kind == "fake":
        return Fake(model or "demo")
    model = model or vendor.default_model
    if not model:
        raise ConfigError(f"{spec!r} needs a model name, for example {vendor_name}:<model>")
    cls = ADAPTERS[vendor.kind]
    return cls(model=model, api_key=config.api_key(vendor_name), base_url=config.base_url(vendor_name), vendor=vendor_name, client=client)
