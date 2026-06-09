"""Inference providers behind a single contract. No `openai` package — httpx over the
OpenAI-compatible REST shared by vLLM/SGLang/TGI/Ollama/OpenRouter.

StubProvider lets the whole system run with NO keys / NO GPU / NO_NETWORK=true.
"""
from __future__ import annotations

import json
from typing import Protocol

import httpx

from .policy import ChatRequest, EndpointCapability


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
                        "citation_ids": [],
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

    def chat(self, ep: EndpointCapability, req: ChatRequest) -> ChatResult:
        headers = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        payload: dict = {
            "model": ep.model_id,
            "messages": req.messages,
            "max_tokens": req.max_tokens,
            "temperature": req.temperature,
        }
        if req.response_schema is not None:
            payload["response_format"] = {"type": "json_schema", "json_schema": {"name": "out", "schema": req.response_schema}}
        # provider pin for OpenRouter
        if ep.provider not in ("vllm",):
            payload["provider"] = {"order": [ep.provider], "allow_fallbacks": False}
        with httpx.Client(timeout=self.timeout) as client:
            r = client.post(f"{self.base_url}/chat/completions", json=payload, headers=headers)
            r.raise_for_status()
            data = r.json()
        text = data["choices"][0]["message"]["content"]
        usage = data.get("usage", {})
        obj = None
        if req.response_schema is not None:
            try:
                obj = json.loads(text)
            except json.JSONDecodeError:
                obj = None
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
