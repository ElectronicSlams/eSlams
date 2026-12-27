#!/usr/bin/env python3
"""Refresh the eSlams provider model registry.

Run the updater from a checkout with the Core runtime dependencies installed.
It merges public model metadata, optional configured provider model lists, and
local overrides into an explicitly requested new snapshot. Review the result
before replacing any packaged registry data.
"""

from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = ROOT / "src" / "eslams" / "providers" / "data"
DEFAULT_OVERRIDES = DATA_DIR / "overrides.json"
sys.path.insert(0, str(ROOT / "src"))
MAX_PUBLIC_BYTES = 64 * 1024 * 1024
MODELS_DEV_URL = "https://models.dev/api.json"
LITELLM_URL = (
    "https://raw.githubusercontent.com/BerriAI/litellm/main/model_prices_and_context_window.json"
)

PROVIDER_ALIASES = {
    "adept": "adept-ai",
    "ai21": "ai21-labs",
    "google": "google",
    "gemini": "google",
    "vertex_ai": "google",
    "openai": "openai",
    "anthropic": "anthropic",
    "mistral": "mistral-ai",
    "cohere": "cohere",
    "xai": "xai",
    "deepseek": "deepseek",
    "alibaba": "qwen",
    "alibaba-cn": "qwen",
    "dashscope": "qwen",
    "meta-llama": "meta",
    "moonshot": "moonshot-ai",
    "moonshotai": "moonshot-ai",
    "moonshotai-cn": "moonshot-ai",
    "tencent-coding-plan": "tencent",
    "tencent-tokenhub": "tencent",
    "volcengine": "bytedance",
    "zhipuai": "zhipu",
    "zhipuai-coding-plan": "zhipu",
    "bailing": "ant-group",
    "inception-labs": "inception",
    "inceptionlabs": "inception",
    "gigachat": "sber",
    "amazon": "amazon-aws",
    "amazon-bedrock": "bedrock",
    "amazon-nova": "amazon-aws",
    "bedrock": "bedrock",
    "arcee": "arcee-ai",
    "baichuan": "baichuan-ai",
    "character": "character-ai",
    "contextual": "contextual-ai",
    "databricks": "databricks-mosaicml",
    "essential": "essential-ai",
    "inflection": "inflection-ai",
    "liquid": "liquid-ai",
    "nous": "nous-research",
    "reka": "reka-ai",
    "samsung": "samsung-research",
    "sarvam": "sarvam-ai",
    "xverse": "xverse-ai",
    "azure": "microsoft",
    "azure_ai": "microsoft",
    "watsonx": "ibm",
    "perplexity": "perplexity",
}


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Update eSlams provider model registry.")
    parser.add_argument("--output", type=Path, required=True, help="Write a new snapshot here.")
    parser.add_argument("--overrides", type=Path, default=DEFAULT_OVERRIDES)
    parser.add_argument(
        "--providers",
        default="",
        help="Comma-separated provider filter such as openai,anthropic,google.",
    )
    parser.add_argument("--skip-public", action="store_true")
    args = parser.parse_args(argv)

    if args.output.exists() or args.output.is_symlink():
        parser.error(
            "--output must be a new file; inspect the snapshot before replacing registry data"
        )

    provider_filter = {item.strip().lower() for item in args.providers.split(",") if item.strip()}
    records: dict[tuple[str, str], dict[str, Any]] = {}
    sources: list[str] = []

    if not args.skip_public:
        models_dev = _fetch_json(MODELS_DEV_URL)
        if isinstance(models_dev, dict):
            sources.append("models.dev")
            for record in _records_from_models_dev(models_dev):
                _merge_record(records, record, provider_filter)
        litellm = _fetch_json(LITELLM_URL)
        if isinstance(litellm, dict):
            sources.append("litellm")
            for record in _records_from_litellm(litellm):
                _merge_record(records, record, provider_filter)

    for record in _records_from_provider_apis():
        _merge_record(records, record, provider_filter)
        if "provider-api" not in sources:
            sources.append("provider-api")

    overrides = _read_json(args.overrides)
    for record in overrides.get("models", []):
        if isinstance(record, dict):
            _merge_record(
                records,
                {**record, "sources": _sources(record, "local-override")},
                provider_filter,
            )

    payload = {
        "generated_at": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "sources": sources or ["local-override"],
        "organizations": _organizations(overrides),
        "models": [records[key] for key in sorted(records)],
    }
    args.output.parent.mkdir(parents=True, exist_ok=True)
    rendered = json.dumps(payload, indent=2, sort_keys=True, allow_nan=False) + "\n"
    with args.output.open("x", encoding="utf-8", newline="\n") as destination:
        destination.write(rendered)
    print(json.dumps({"output": str(args.output), "models": len(payload["models"])}, indent=2))
    return 0


def _records_from_models_dev(payload: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for provider_id, provider_payload in payload.items():
        if not isinstance(provider_payload, dict):
            continue
        provider = _normalize_provider(str(provider_payload.get("id") or provider_id))
        models = provider_payload.get("models")
        if not isinstance(models, dict):
            continue
        for model_id, model_payload in models.items():
            if not isinstance(model_payload, dict):
                continue
            modalities = model_payload.get("modalities")
            limit = model_payload.get("limit")
            input_modalities = (
                _strings((modalities or {}).get("input"))
                if isinstance(modalities, dict)
                else ["text"]
            )
            output_modalities = (
                _strings((modalities or {}).get("output"))
                if isinstance(modalities, dict)
                else ["text"]
            )
            mode_is_text = "text" in input_modalities and "text" in output_modalities
            records.append(
                {
                    "provider": provider,
                    "model": str(model_payload.get("id") or model_id),
                    "available_from_api": None,
                    "game_agent_supported": mode_is_text,
                    "endpoints": ["chat"],
                    "modalities": {"input": input_modalities, "output": output_modalities},
                    "supports_temperature": bool(model_payload.get("temperature", False)),
                    "supports_reasoning": bool(model_payload.get("reasoning", False)),
                    "reasoning_efforts": [],
                    "default_reasoning_effort": None,
                    "supports_google_thinking_config": False,
                    "max_output_tokens": (
                        _int((limit or {}).get("output")) if isinstance(limit, dict) else None
                    ),
                    "context_window": (
                        _int((limit or {}).get("context")) if isinstance(limit, dict) else None
                    ),
                    "last_verified_at": None,
                    "sources": ["models.dev"],
                }
            )
    return records


def _records_from_litellm(payload: dict[str, Any]) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for model_id, model_payload in payload.items():
        if model_id == "sample_spec" or not isinstance(model_payload, dict):
            continue
        provider_value = model_payload.get("litellm_provider")
        if not provider_value:
            continue
        provider = _normalize_provider(str(provider_value))
        mode = str(model_payload.get("mode", "chat"))
        text_mode = mode in {"chat", "completion", "responses"}
        records.append(
            {
                "provider": provider,
                "model": str(model_id),
                "available_from_api": None,
                "game_agent_supported": text_mode,
                "endpoints": [mode],
                "modalities": {"input": ["text"], "output": ["text"] if text_mode else []},
                "supports_temperature": True,
                "supports_reasoning": bool(model_payload.get("supports_reasoning", False)),
                "reasoning_efforts": [],
                "default_reasoning_effort": None,
                "supports_google_thinking_config": False,
                "max_output_tokens": _int(
                    model_payload.get("max_output_tokens") or model_payload.get("max_tokens")
                ),
                "context_window": _int(
                    model_payload.get("max_input_tokens") or model_payload.get("max_tokens")
                ),
                "pricing": _pricing_from_litellm(model_payload),
                "last_verified_at": None,
                "sources": ["litellm"],
            }
        )
    return records


def _records_from_provider_apis() -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    from eslams.provider_credentials import provider_key
    from eslams.provider_preflight import provider_models_live

    for provider, environment in (("openai", "OPENAI_API_KEY"), ("google", "GEMINI_API_KEY")):
        if provider_key(environment):
            for model in provider_models_live(provider) or []:
                records.append(_api_availability_record(provider, model))
    return records


def _api_availability_record(provider: str, model: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "available_from_api": True,
        "last_verified_at": datetime.now(timezone.utc)
        .replace(microsecond=0)
        .isoformat()
        .replace("+00:00", "Z"),
        "sources": ["provider-api"],
    }


def _merge_record(
    records: dict[tuple[str, str], dict[str, Any]],
    record: dict[str, Any],
    provider_filter: set[str],
) -> None:
    provider = _normalize_provider(str(record["provider"]))
    if provider_filter and provider not in provider_filter:
        return
    model = str(record["model"])
    key = (provider, model)
    existing = records.get(key, {})
    merged = {**existing, **record, "provider": provider, "model": model}
    merged["sources"] = sorted(set(_sources(existing) + _sources(record)))
    records[key] = merged


def _organizations(overrides: dict[str, Any]) -> list[dict[str, str]]:
    from eslams.providers.registry import REQUESTED_PROVIDER_ORGANIZATIONS

    organizations = dict(REQUESTED_PROVIDER_ORGANIZATIONS)
    for item in overrides.get("organizations", []):
        if isinstance(item, dict) and item.get("provider"):
            organizations[_normalize_provider(str(item["provider"]))] = str(
                item.get("name") or item["provider"]
            )
    return [
        {"provider": provider, "name": name} for provider, name in sorted(organizations.items())
    ]


def _fetch_json(url: str) -> dict[str, Any]:
    """Read a single public source without provider authentication or redirects."""
    if url not in {MODELS_DEV_URL, LITELLM_URL}:
        raise ValueError("unknown public registry source")
    try:
        with httpx.stream(
            "GET", url,
            headers={"User-Agent": "eSlams-Core-Registry/0.1", "Accept-Encoding": "identity"},
            follow_redirects=False, trust_env=False, timeout=30,
        ) as response:
            encoding = response.headers.get("content-encoding", "identity").strip().lower()
            if response.status_code == 200 and encoding in {"identity", ""}:
                body = bytearray()
                for chunk in response.iter_bytes(chunk_size=65536):
                    if len(body) + len(chunk) > MAX_PUBLIC_BYTES:
                        raise ValueError("registry source too large")
                    body.extend(chunk)
                payload = json.loads(body)
                if isinstance(payload, dict):
                    return payload
    except (OSError, httpx.HTTPError, ValueError, RecursionError):
        pass
    raise ValueError("public registry source fetch failed, no snapshot written")


def _read_json(path: Path) -> dict[str, Any]:
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def _normalize_provider(value: str) -> str:
    normalized = value.strip().lower().replace("_", "-")
    return PROVIDER_ALIASES.get(normalized, normalized)


def _sources(record: dict[str, Any], extra: str | None = None) -> list[str]:
    sources = [str(item) for item in record.get("sources", []) if item]
    if extra:
        sources.append(extra)
    return sources


def _strings(value: Any) -> list[str]:
    if isinstance(value, list):
        return [str(item) for item in value if item]
    return []


def _int(value: Any) -> int | None:
    return value if isinstance(value, int) and not isinstance(value, bool) else None


def _number(value: Any) -> float | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    return None


def _pricing_from_litellm(payload: dict[str, Any]) -> dict[str, Any]:
    fields = {
        "input_cost_per_token": payload.get("input_cost_per_token"),
        "output_cost_per_token": payload.get("output_cost_per_token"),
        "cache_creation_input_token_cost": payload.get("cache_creation_input_token_cost"),
        "cache_read_input_token_cost": payload.get("cache_read_input_token_cost"),
        "output_cost_per_reasoning_token": payload.get("output_cost_per_reasoning_token"),
    }
    pricing = {name: value for name, raw in fields.items() if (value := _number(raw)) is not None}
    if not pricing:
        return {}
    return {
        **pricing,
        "currency": "USD",
        "unit": "token",
        "source": "litellm",
    }


if __name__ == "__main__":
    raise SystemExit(main())
