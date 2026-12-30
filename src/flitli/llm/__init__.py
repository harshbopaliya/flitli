"""Chat models from any provider, picked by one "vendor:model" string."""

from __future__ import annotations

import asyncio
import httpx

from ..config import REASONING_LEVELS, VENDORS, Config, ConfigError, split_spec
from .anthropic import Anthropic
from .azure import Azure
from .bedrock import Bedrock
from .base import ChatModel, Message, ModelError, Usage, closest_model, reset_reasoning_cache, scrub
from .fake import Fake
from .gemini import Gemini
from .openai_chat import OpenAIChat
from .pricing import cost_inr, format_inr, lookup_price
from .router import FallbackModel, Router
from .sarvam import Sarvam
from .tiers import ModelStats, TieredModel, starting_tier
from .vertex import Vertex

__all__ = [
    "REASONING_LEVELS", "ChatModel", "FallbackModel", "Message", "ModelError", "ModelStats", "Router", "TieredModel",
    "Usage", "reset_reasoning_cache", "starting_tier",
    "closest_model", "cost_inr", "format_inr", "get_model", "get_task_model",
    "list_configured_models", "lookup_price",
]

ADAPTERS = {"openai": OpenAIChat, "anthropic": Anthropic, "gemini": Gemini, "sarvam": Sarvam, "azure": Azure, "bedrock": Bedrock, "vertex": Vertex}


def get_model(spec: str, config: Config, client: httpx.AsyncClient | None = None) -> ChatModel:
    vendor_name, model = split_spec(spec)
    vendor = config.vendor(vendor_name)
    if vendor.kind == "fake":
        return Fake(model or "demo")
    model = model or vendor.default_model
    if not model:
        raise ConfigError(f"{spec!r} needs a model name, for example {vendor_name}:<model>")
    cls = ADAPTERS[vendor.kind]
    return cls(model=model, api_key=config.api_key(vendor_name), base_url=config.base_url(vendor_name), vendor=vendor_name, client=client,
               reasoning=config.reasoning, prompt_cache=config.prompt_cache, fast_mode=config.fast_mode)


def configured_vendors(config: Config, provider: str = "") -> list[str]:
    """Vendors to query in `flitli models`: explicit provider, or every configured vendor."""
    if provider:
        vendor, _ = split_spec(provider)
        config.vendor(vendor)  # validate vendor name
        return [vendor]
    vendors = [name for name, v in VENDORS.items() if name != "fake" and v.key_envs and config.api_key(name)]
    for spec in (config.provider, config.screen, config.screen_fast_spec()):
        if spec:
            v, _ = split_spec(spec)
            if v in VENDORS and v != "fake" and v not in vendors:
                vendors.append(v)
    return vendors


async def _query_vendor(vendor: str, config: Config, client: httpx.AsyncClient) -> tuple[str, str, list[str] | str]:
    try:
        model = get_model(f"{vendor}:{VENDORS[vendor].default_model or '_'}", config, client=client)
        names = await model.list_models()
    except (ConfigError, ModelError) as exc:
        return vendor, "error", scrub(str(exc))
    if names is None:
        return vendor, "unknown", []
    return vendor, "ok", names


def list_configured_models(
    config: Config,
    provider: str = "",
    client: httpx.AsyncClient | None = None,
) -> list[tuple[str, str, list[str] | str]]:
    """Query accessible models grouped by provider: [(vendor, status, models_or_error)]."""
    vendors = configured_vendors(config, provider)
    if not vendors:
        return []

    async def gather() -> list[tuple[str, str, list[str] | str]]:
        if client is not None:
            return [await _query_vendor(v, config, client) for v in vendors]
        async with httpx.AsyncClient() as owned:
            return [await _query_vendor(v, config, owned) for v in vendors]

    return asyncio.run(gather())


def get_task_model(
    config: Config,
    task: str = "",
    client: httpx.AsyncClient | None = None,
    on_fallback=None,
    warmed: ChatModel | None = None,
) -> ChatModel:
    """Pick the best model for `task` from configured BRAIN_ORDER vendors with fallback,
    reusing an already-warmed instance when its spec matches a candidate.
    With route = "auto": the tiered model instead (llm/tiers.py)."""
    steps = config.route_specs() if config.route else []
    specs = [spec for _, spec in steps] or config.model_candidates(task)
    models: list[ChatModel] = []
    w_vendor, w_model = split_spec(getattr(warmed, "name", "")) if warmed is not None else ("", "")
    for spec in specs:
        c_vendor, c_model = split_spec(spec)
        if warmed is not None and w_vendor == c_vendor and (c_model == w_model or not c_model):
            if client is not None and getattr(warmed, "client", None) is None:
                warmed.client = client  # type: ignore[attr-defined]
            models.append(warmed)
            warmed = None
        else:
            models.append(get_model(spec, config) if client is None else get_model(spec, config, client=client))
    if steps:
        return TieredModel(models, [tier for tier, _ in steps], task=task, on_fallback=on_fallback)
    if len(models) == 1:
        return models[0]
    return FallbackModel(models, on_fallback=on_fallback, first_task=task if config.task_fast else None)
