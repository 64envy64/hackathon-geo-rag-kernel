"""Inference providers behind a single contract. No `openai` package — httpx over the
OpenAI-compatible REST shared by vLLM/SGLang/TGI/Ollama/OpenRouter.

StubProvider lets the whole system run with NO keys / NO GPU / NO_NETWORK=true.
"""
from __future__ import annotations

import json
import re
import time
from typing import Protocol

import httpx

from .policy import ChatRequest, EndpointCapability

# Reasoning models (Qwen3 in particular) emit <think>...</think> blocks before the real
# output. They must be stripped both from user-visible text and before JSON parsing.
_THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE_RE = re.compile(r"^```[a-zA-Z0-9_-]*\s*|\s*```$", re.MULTILINE)
_RETRY_STATUSES = {429, 500, 502, 503, 504}


def strip_think(text: str) -> str:
    """Remove <think>...</think> blocks (and a dangling unclosed <think> prefix)."""
    out = _THINK_RE.sub("", text or "")
    # unclosed think block (model hit max_tokens mid-thought) -> drop everything after it
    if "<think>" in out:
        out = out.split("<think>", 1)[0]
    return out.strip()


def parse_json_defensively(text: str) -> dict | None:
    """Best-effort JSON object extraction: strip code fences, then fall back to the
    outermost {...} span. Returns None when nothing parseable is found."""
    if not text:
        return None
    candidate = _FENCE_RE.sub("", text).strip()
    for attempt in (candidate, _outer_braces(candidate)):
        if not attempt:
            continue
        try:
            obj = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict):
            return obj
    return None


def _outer_braces(text: str) -> str | None:
    start, end = text.find("{"), text.rfind("}")
    if start != -1 and end > start:
        return text[start:end + 1]
    return None


def _retry_delay_s(resp: httpx.Response, attempt: int) -> float:
    raw = resp.headers.get("Retry-After")
    if raw:
        try:
            return max(0.0, min(float(raw), 120.0))
        except ValueError:
            pass
    base = 20.0 if resp.status_code == 429 else 2.0
    return min(base * (2 ** attempt), 120.0)


class ChatResult:
    def __init__(self, text: str, obj: dict | None, in_tokens: int, out_tokens: int, quantization: str = "unknown"):
        self.text = text
        self.obj = obj
        self.in_tokens = in_tokens
        self.out_tokens = out_tokens
        self.quantization = quantization


class Provider(Protocol):
    name: str
    def chat(self, ep: EndpointCapability, req: ChatRequest) -> ChatResult: ...


class StubProvider:
    """Deterministic, offline. Returns a canned grounded-shaped response. If a JSON
    response_schema is requested, emits a minimal object that satisfies the common
    {claims:[...]} contract so downstream validation has something real to chew on."""

    name = "stub"

    def chat(self, ep: EndpointCapability, req: ChatRequest) -> ChatResult:
        if req.response_schema is not None or req.require_structured_outputs:
            obj = {
                "claims": [
                    {
                        "claim_text": "[STUB] Ответ-заглушка для каркаса.",
                        "citation_ids": [1],
                    }
                ],
                "answer": "[STUB] Каркас запущен без сети/ключей. Реальная модель не вызывалась.",
            }
            return ChatResult(json.dumps(obj, ensure_ascii=False), obj, in_tokens=8, out_tokens=24, quantization="stub")
        return ChatResult(
            "[STUB] Каркас запущен без сети/ключей. Реальная модель не вызывалась.",
            None, in_tokens=8, out_tokens=16, quantization="stub",
        )


class _OpenAICompatProvider:
    """Shared httpx client for any OpenAI-compatible endpoint."""

    name = "openai-compat"

    def __init__(self, base_url: str, api_key: str = "", timeout: float = 60.0):
        self.base_url = base_url.rstrip("/")
        self.api_key = api_key
        self.timeout = timeout

    def _post(self, payload: dict) -> dict:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        with httpx.Client(timeout=self.timeout) as client:
            last: httpx.Response | None = None
            for attempt in range(5):
                r = client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
                status_code = getattr(r, "status_code", 200)
                if status_code not in _RETRY_STATUSES:
                    if hasattr(r, "raise_for_status"):
                        r.raise_for_status()
                    return r.json()
                last = r
                if attempt == 4:
                    break
                time.sleep(_retry_delay_s(r, attempt))
            assert last is not None
            last.raise_for_status()
            return last.json()

    def _base_payload(self, ep: EndpointCapability, req: ChatRequest) -> dict:
        return {
            "model": ep.model_id,
            "messages": req.messages,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
        }

    def chat(self, ep: EndpointCapability, req: ChatRequest) -> ChatResult:
        payload = self._base_payload(ep, req)
        if req.response_schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": req.response_schema}}
        # provider pin for OpenRouter only — local OpenAI-compat servers (vLLM/Ollama)
        # do not understand the OpenRouter "provider" routing extension.
        if ep.provider not in ("vllm", "ollama"):
            payload["provider"] = {"order": [ep.provider], "allow_fallbacks": False}
        data = self._post(payload)
        text = strip_think(data["choices"][0]["message"]["content"])
        usage = data.get("usage", {})
        obj = parse_json_defensively(text) if req.response_schema is not None else None
        return ChatResult(
            text, obj,
            in_tokens=usage.get("prompt_tokens", 0),
            out_tokens=usage.get("completion_tokens", 0),
            quantization=data.get("provider", "unknown") if isinstance(data.get("provider"), str) else "unknown",
        )


class OpenRouterProvider(_OpenAICompatProvider):
    name = "openrouter"


class VLLMProvider(_OpenAICompatProvider):
    name = "vllm"


class OllamaProvider(_OpenAICompatProvider):
    """Local Ollama (OpenAI-compatible /v1). No API key required, zero egress.

    Differences from a plain OpenAI-compat endpoint:
      * Qwen3 emits <think>...</think> reasoning blocks — stripped from the returned
        text and before any JSON parsing.
      * Structured outputs: try response_format=json_schema first (recent Ollama
        supports it); when the parsed object is missing/invalid, retry ONCE with the
        JSON schema embedded in the system prompt + response_format=json_object,
        parsing defensively (code fences, outer braces).
    """

    name = "ollama"

    # Qwen3's reasoning tokens count toward max_tokens (live finding: 512 tokens of
    # thinking -> finish_reason=length with EMPTY content). Floor the budget so the
    # visible answer survives the reasoning phase.
    MIN_MAX_TOKENS = 2048

    def __init__(self, base_url: str, api_key: str = "", timeout: float = 120.0):
        # no key needed for local Ollama; longer timeout: small models on CPU are slow
        super().__init__(base_url, api_key, timeout)

    def _base_payload(self, ep: EndpointCapability, req: ChatRequest) -> dict:
        payload = super()._base_payload(ep, req)
        payload["max_tokens"] = max(req.max_tokens, self.MIN_MAX_TOKENS)
        return payload

    def chat(self, ep: EndpointCapability, req: ChatRequest) -> ChatResult:
        payload = self._base_payload(ep, req)
        if req.response_schema is not None:
            payload["response_format"] = {
                "type": "json_schema",
                "json_schema": {"name": "out", "schema": req.response_schema},
            }
        data = self._post(payload)
        text = strip_think(data["choices"][0]["message"]["content"])
        usage = data.get("usage", {})
        obj = parse_json_defensively(text) if req.response_schema is not None else None

        if req.response_schema is not None and obj is None:
            # retry ONCE: schema in the system prompt + json_object mode
            schema_msg = {
                "role": "system",
                "content": (
                    "Ответь СТРОГО одним JSON-объектом по этой JSON-схеме, без пояснений "
                    "и без markdown:\n" + json.dumps(req.response_schema, ensure_ascii=False)
                ),
            }
            retry_payload = self._base_payload(ep, req)
            retry_payload["messages"] = [schema_msg, *req.messages]
            retry_payload["response_format"] = {"type": "json_object"}
            data2 = self._post(retry_payload)
            text2 = strip_think(data2["choices"][0]["message"]["content"])
            obj2 = parse_json_defensively(text2)
            if obj2 is not None:
                text, obj = text2, obj2
                usage2 = data2.get("usage", {})
                usage = {
                    "prompt_tokens": usage.get("prompt_tokens", 0) + usage2.get("prompt_tokens", 0),
                    "completion_tokens": usage.get("completion_tokens", 0) + usage2.get("completion_tokens", 0),
                }

        return ChatResult(
            text, obj,
            in_tokens=usage.get("prompt_tokens", 0),
            out_tokens=usage.get("completion_tokens", 0),
            quantization="unknown",  # Ollama's OpenAI-compat API does not report quantization
        )
