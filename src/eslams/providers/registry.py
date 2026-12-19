"""Model/capability registry for provider-backed game agents."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib import resources
from pathlib import Path
from typing import Any, cast

from eslams.hashing import sha256_json
from eslams.providers.azure import ALIASES
from eslams.providers.capabilities import ModelCapabilities
from eslams.providers.huawei import model_records as huawei_model_records
from eslams.providers.inception import PROVIDER_ALIASES as INCEPTION_ALIASES
from eslams.providers.morph import capability_records as morph_capability_records
from eslams.providers.morph import is_specialized as morph_is_specialized
from eslams.providers.zai import ALIASES as ZAI_ALIASES

REQUESTED_PROVIDER_ORGANIZATIONS: tuple[tuple[str, str], ...] = (
    ("qwen", "Alibaba / Qwen"),
    ("anthropic", "Anthropic"),
    ("cursor", "Cursor"),
    ("deepseek", "DeepSeek"),
    ("google", "Google / DeepMind"),
    ("meta", "Meta AI"),
    ("openai", "OpenAI"),
    ("xai", "xAI"),
    ("01-ai", "01.AI"),
    ("ant-group", "Ant Group"),
    ("baidu", "Baidu"),
    ("bytedance", "ByteDance / Seed"),
    ("huawei", "Huawei"),
    ("iflytek", "iFlytek"),
    ("kuaishou", "Kuaishou"),
    ("meituan", "Meituan"),
    ("minimax", "MiniMax"),
    ("openbmb", "OpenBMB / ModelBest"),
    ("sensetime", "SenseTime"),
    ("shanghai-ai-lab", "Shanghai AI Lab"),
    ("stepfun", "StepFun"),
    ("tencent", "Tencent"),
    ("xiaomi", "Xiaomi"),
    ("zhipu", "Zhipu AI / Z.ai"),
    ("adept-ai", "Adept AI"),
    ("ai21-labs", "AI21 Labs"),
    ("ai71", "AI71"),
    ("aion-labs", "Aion Labs"),
    ("aleph-alpha", "Aleph Alpha"),
    ("ai2", "Allen Institute for AI, AI2"),
    ("amazon-aws", "Amazon / AWS"),
    ("anthracite-org", "Anthracite Org"),
    ("apple", "Apple"),
    ("arcee-ai", "Arcee AI"),
    ("baai", "BAAI, Beijing Academy of AI"),
    ("baichuan-ai", "Baichuan AI"),
    ("bigcode", "BigCode / ServiceNow / Hugging Face"),
    ("bigscience", "BigScience / Hugging Face community"),
    ("character-ai", "Character.AI"),
    ("cognitivecomputations", "Cognitive Computations"),
    ("cohere", "Cohere"),
    ("contextual-ai", "Contextual AI"),
    ("core42", "Core42 / Inception / G42"),
    ("databricks-mosaicml", "Databricks / MosaicML"),
    ("deepcogito", "DeepCogito"),
    ("eleutherai", "EleutherAI"),
    ("essential-ai", "Essential AI"),
    ("gryphe", "Gryphe"),
    ("ibm", "IBM"),
    ("ibm-granite", "IBM Granite"),
    ("inclusionai", "InclusionAI"),
    ("inflection-ai", "Inflection AI"),
    ("kakao", "Kakao"),
    ("krutrim", "Krutrim"),
    ("kwaipilot", "KwaiPilot"),
    ("lg", "LG AI Research"),
    ("lighton", "LightOn"),
    ("liquid-ai", "Liquid AI"),
    ("mancer", "Mancer"),
    ("microsoft", "Microsoft"),
    ("mistral-ai", "Mistral AI"),
    ("moonshot-ai", "Moonshot AI"),
    ("morph", "Morph"),
    ("naver", "Naver"),
    ("nex-agi", "Nex AGI"),
    ("nous-research", "Nous Research"),
    ("nvidia", "NVIDIA"),
    ("openrouter", "OpenRouter"),
    ("perceptron", "Perceptron"),
    ("perplexity", "Perplexity"),
    ("poolside", "Poolside"),
    ("reka-ai", "Reka AI"),
    ("relace", "Relace"),
    ("sakana", "Sakana AI"),
    ("salesforce", "Salesforce AI Research"),
    ("samsung-research", "Samsung Research"),
    ("sao10k", "Sao10K"),
    ("sarvam-ai", "Sarvam AI"),
    ("sber", "Sber"),
    ("sdaia", "SDAIA / IBM / Saudi ecosystem"),
    ("sk-telecom", "SK Telecom"),
    ("snowflake", "Snowflake"),
    ("tii", "Technology Innovation Institute, UAE"),
    ("thedrummer", "TheDrummer"),
    ("thinkingmachines", "Thinking Machines"),
    ("undi95", "Undi95"),
    ("upstage", "Upstage"),
    ("writer", "Writer"),
    ("xverse-ai", "XVERSE AI"),
    ("yandex", "Yandex"),
)

# The public catalog grew from the original 69 curated organizations by adding
# Cursor's API-discovered Composer row and 20 author namespaces present in the
# release-pinned OpenRouter text-model snapshot. Keeping this provenance
# explicit prevents a display-only provider from being added without a source.
PLATFORM_API_DISCOVERED_PROVIDER_KEYS: tuple[str, ...] = ("cursor",)
FROZEN_OPENROUTER_DISCOVERED_PROVIDER_KEYS: tuple[str, ...] = (
    "aion-labs",
    "anthracite-org",
    "cognitivecomputations",
    "deepcogito",
    "gryphe",
    "ibm-granite",
    "inclusionai",
    "kwaipilot",
    "mancer",
    "morph",
    "nex-agi",
    "openrouter",
    "perceptron",
    "poolside",
    "relace",
    "sakana",
    "sao10k",
    "thedrummer",
    "thinkingmachines",
    "undi95",
)

PROVIDER_ALIASES = {
    "deep-seek": "deepseek",
    "longcat": "meituan",
    "meituan-longcat": "meituan",
    "qianfan": "baidu",
    "baidu-qianfan": "baidu",
    "hunyuan": "tencent-hunyuan",
    "byteplus-modelark": "byteplus",
    "byteplus-ark": "byteplus",
    "modelark": "byteplus",
    "sensenova": "sensetime",
    "sense-nova": "sensetime",
    "sense-time": "sensetime",
    "nvidia-nim": "nvidia",
    "nvidia-hosted": "nvidia",
    "rhai": "ibm-rhai",
    "redhat-ai-inference": "ibm-rhai",
    "x-ai": "xai",
    "cohere-ai": "cohere",
    "writer-ai": "writer",
    "writerai": "writer",
    "fireworks-ai": "fireworks",
    "snowflake-cortex": "snowflake",
    "cortex": "snowflake",
    "spark": "iflytek",
    "iflytek-spark": "iflytek",
    "xfyun": "iflytek",
    "poolside-ai": "poolside",
    "poolsideai": "poolside",
    "mimo": "xiaomi",
    "xiaomi-mimo": "xiaomi",
    "adept": "adept-ai",
    "ai21": "ai21-labs",
    "gemini": "google",
    "google-deepmind": "google",
    "vertex-ai": "google",
    "qwen": "qwen",
    "alibaba": "qwen",
    "alibaba-cn": "qwen",
    "dashscope": "qwen",
    "meta-llama": "meta",
    "amazon": "amazon-aws",
    "amazon-bedrock": "bedrock",
    "amazon-nova": "amazon-aws",
    "arcee": "arcee-ai",
    "baichuan": "baichuan-ai",
    "character": "character-ai",
    "contextual": "contextual-ai",
    "databricks": "databricks-mosaicml",
    "essential": "essential-ai",
    "inflection": "inflection-ai",
    "liquid": "liquid-ai",
    "mistral": "mistral-ai",
    "kimi": "moonshot-ai",
    "moonshot": "moonshot-ai",
    "moonshotai": "moonshot-ai",
    "moonshotai-cn": "moonshot-ai",
    "nous": "nous-research",
    "reka": "reka-ai",
    "samsung": "samsung-research",
    "sarvam": "sarvam-ai",
    "tencent-coding-plan": "tencent",
    "tencent-tokenhub": "tencent",
    "volcengine": "bytedance",
    **ZAI_ALIASES,
    "bailing": "ant-group",
    **INCEPTION_ALIASES,
    "gigachat": "sber",
    "aws": "amazon-aws",
    "bedrock": "bedrock",
    **dict.fromkeys(ALIASES, "azure"),
    "watsonx-ai": "watsonx",
    "ibm-watsonx": "watsonx",
    "ibm-watsonx-ai": "watsonx",
    "xverse": "xverse-ai",
}


@dataclass(frozen=True)
class ProviderRegistry:
    models: dict[tuple[str, str], ModelCapabilities]
    organizations: dict[str, str]
    generated_at: str | None = None
    sources: tuple[str, ...] = ()

    def get(self, provider: str, model: str) -> ModelCapabilities | None:
        return self.models.get((_normalize(provider), model))

    def resolve(self, provider: str, model: str) -> ModelCapabilities:
        return self.get(provider, model) or ModelCapabilities.unknown(_normalize(provider), model)

    def list_models(
        self,
        *,
        provider: str | None = None,
        game_agent_supported: bool | None = None,
    ) -> list[ModelCapabilities]:
        records = list(self.models.values())
        if provider is not None:
            normalized = _normalize(provider)
            records = [record for record in records if record.provider == normalized]
        if game_agent_supported is not None:
            records = [
                record
                for record in records
                if record.allows_text_game_agent() is game_agent_supported
            ]
        return sorted(records, key=lambda item: (item.provider, item.model))

    def warnings_for(
        self,
        provider: str,
        model: str,
        *,
        api_key_env: str | None = None,
    ) -> list[str]:
        record = self.get(provider, model)
        warnings: list[str] = []
        if record is None:
            warnings.append(f"provider model {provider}:{model} is not in the registry")
            return warnings
        if record.available_from_api is False:
            warnings.append(f"provider model {provider}:{model} is marked unavailable from API")
        if record.lifecycle in {"deprecated", "retired"}:
            warnings.append(f"provider model {provider}:{model} lifecycle is {record.lifecycle}")
        if not record.allows_text_game_agent():
            warnings.append(f"provider model {provider}:{model} is not marked game_agent_supported")
        if api_key_env:
            warnings.append("Provider credentials must be configured for live inference.")
        return warnings


@lru_cache(maxsize=1)
def load_provider_registry() -> ProviderRegistry:
    generated = _load_package_json("models.generated.json")
    overrides = _load_package_json("overrides.json")
    overrides["models"] = [
        *overrides.get("models", []), *_load_package_json("sarvam.json").get("models", []),
    ]
    overrides["models"] = [
        *overrides.get("models", []), *_load_package_json("perceptron.json")["models"],
    ]
    overrides["models"] = [
        *overrides.get("models", []), *_load_package_json("ant_ling.json").get("models", []),
    ]
    overrides = {**overrides, "models": [*morph_capability_records(),
                                        *overrides.get("models", [])]}
    return _registry_from_payloads(
        generated, {**overrides, "models": [*overrides.get("models", []), *huawei_model_records()]},
    )


def load_provider_registry_from_paths(
    generated_path: Path,
    overrides_path: Path | None = None,
) -> ProviderRegistry:
    generated = json.loads(generated_path.read_text(encoding="utf-8"))
    overrides = (
        json.loads(overrides_path.read_text(encoding="utf-8"))
        if overrides_path and overrides_path.exists()
        else {}
    )
    return _registry_from_payloads(generated, overrides, external=True)


def _registry_from_payloads(
    generated: dict[str, Any],
    overrides: dict[str, Any],
    *,
    external: bool = False,
) -> ProviderRegistry:
    organizations = dict(REQUESTED_PROVIDER_ORGANIZATIONS)
    for item in generated.get("organizations", []):
        if isinstance(item, dict) and isinstance(item.get("provider"), str):
            organizations[_normalize(item["provider"])] = str(item.get("name") or item["provider"])
    for item in overrides.get("organizations", []):
        if isinstance(item, dict) and isinstance(item.get("provider"), str):
            organizations[_normalize(item["provider"])] = str(item.get("name") or item["provider"])

    records: dict[tuple[str, str], dict[str, Any]] = {}
    for source in (generated, overrides):
        for item in source.get("models", []):
            if not isinstance(item, dict) or not item.get("provider") or not item.get("model"):
                continue
            key = (_normalize(str(item["provider"])), str(item["model"]))
            merged = {**records.get(key, {}), **item, "provider": key[0], "model": key[1]}
            records[key] = merged

    for (provider, model), raw_record in records.items():
        if provider == "morph" and morph_is_specialized(model):
            raw_record["game_agent_supported"] = False
    models = {key: ModelCapabilities.from_mapping(value) for key, value in records.items()}
    if external:
        for key, slug in snapshot_slugs(models).items():
            models[key] = replace(models[key], public_slug=slug)
    else:
        _resolve_packaged_slugs(models)
    return ProviderRegistry(
        models=models,
        organizations=organizations,
        generated_at=(
            generated.get("generated_at")
            if isinstance(generated.get("generated_at"), str)
            else None
        ),
        sources=tuple(str(item) for item in generated.get("sources", []) if item),
    )


def _resolve_packaged_slugs(models: dict[tuple[str, str], ModelCapabilities]) -> None:
    """Preserve published spellings, including the two legacy collision groups."""
    groups: dict[str, list[tuple[str, str]]] = {}
    for key, record in models.items():
        assert record.public_slug is not None
        groups.setdefault(record.public_slug, []).append(key)
    reserved = set(groups)
    for slug, keys in sorted(groups.items()):
        if len(keys) < 2:
            continue
        for key in sorted(keys):
            digest = sha256_json(list(key)).split(":", 1)[1][:12]
            candidate = f"{slug}-{digest}"
            while candidate in reserved:
                candidate += "-1"
            reserved.add(candidate)
            models[key] = replace(models[key], public_slug=candidate)


def _slug_part(value: str, *, model: bool) -> str:
    # A literal hyphen separates the provider from the model. An underscore
    # always introduces exactly two lowercase hex digits for one UTF-8 byte.
    alphabet = b"abcdefghijklmnopqrstuvwxyz0123456789." + (b"-" if model else b"")
    return "".join(
        chr(byte) if byte in alphabet else f"_{byte:02x}" for byte in value.encode("utf-8")
    )


def snapshot_slugs(keys: Iterable[tuple[str, str]]) -> dict[tuple[str, str], str]:
    """Assign stable routes independent of filter, sort order or other new rows."""
    published = {key: row.public_slug for key, row in load_provider_registry().models.items()}
    reserved = set(published.values())
    result = {}
    for key in keys:
        provider, model = key
        slug = published.get((_normalize(provider), model))
        if slug is None:
            left = _slug_part(_normalize(provider), model=False)
            right = _slug_part(model, model=True)
            slug = f"{left}-{right}"
            # Double underscores cannot occur in the byte encoding.
            while not slug[0].isalnum() or slug in reserved:
                slug = "m2__" + slug
        result[key] = slug
    return result


def _load_package_json(filename: str) -> dict[str, Any]:
    package = resources.files("eslams.providers").joinpath("data").joinpath(filename)
    return cast(dict[str, Any], json.loads(package.read_text(encoding="utf-8")))


def _normalize(value: str) -> str:
    normalized = value.strip().lower().replace("_", "-")
    return PROVIDER_ALIASES.get(normalized, normalized)
