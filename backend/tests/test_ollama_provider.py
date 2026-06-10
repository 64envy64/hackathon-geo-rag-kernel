"""OllamaProvider unit tests — fully OFFLINE: httpx is monkeypatched, no network, no models.
Covers: <think> stripping (Qwen3), json_schema -> json_object structured-output fallback,
defensive JSON parsing (code fences), and temperature pass-through."""
from __future__ import annotations

import json

import app.services.gateway.providers as P
from app.services.gateway.policy import ChatRequest, EndpointCapability, Modality
from app.services.gateway.providers import OpenRouterProvider, OllamaProvider, parse_json_defensively, strip_think

EP = EndpointCapability(model_id="qwen3:4b", provider="ollama", modalities=[Modality.text],
                        structured_outputs=True, context_length=32768, zdr=True,
                        egress="local", role=["answer", "extract", "judge"])


def _resp(content: str, prompt_tokens: int = 10, completion_tokens: int = 20) -> dict:
    return {
        "choices": [{"message": {"role": "assistant", "content": content}}],
        "usage": {"prompt_tokens": prompt_tokens, "completion_tokens": completion_tokens},
    }


class _FakeResponse:
    def __init__(self, payload: dict):
        self._payload = payload

    def raise_for_status(self):
        return None

    def json(self) -> dict:
        return self._payload


class _FakeClient:
    """Replaces httpx.Client inside the providers module: records requests, replays canned
    responses in order."""

    calls: list[dict] = []
    responses: list[dict] = []

    def __init__(self, timeout=None):
        self.timeout = timeout

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def post(self, url, json=None, headers=None):
        _FakeClient.calls.append({"url": url, "json": json, "headers": headers})
        return _FakeResponse(_FakeClient.responses.pop(0))


def _install(monkeypatch, responses: list[dict]):
    _FakeClient.calls = []
    _FakeClient.responses = list(responses)
    monkeypatch.setattr(P.httpx, "Client", _FakeClient)


# ── helpers ──────────────────────────────────────────────────────────────────

def test_strip_think_removes_reasoning_block():
    assert strip_think("<think>думаю...\nещё думаю</think>Ответ готов.") == "Ответ готов."
    assert strip_think("без размышлений") == "без размышлений"
    # unclosed think (cut off at max_tokens) -> nothing usable after it
    assert strip_think("Начало.<think>обрыв") == "Начало."


def test_parse_json_defensively_handles_fences_and_garbage():
    assert parse_json_defensively('{"a": 1}') == {"a": 1}
    assert parse_json_defensively('```json\n{"a": 1}\n```') == {"a": 1}
    assert parse_json_defensively('Вот ответ: {"a": 1} — готово') == {"a": 1}
    assert parse_json_defensively("просто текст") is None
    assert parse_json_defensively("[1, 2]") is None   # an object is required
    assert parse_json_defensively("") is None


# ── provider behavior ────────────────────────────────────────────────────────

def test_ollama_strips_think_from_plain_text(monkeypatch):
    _install(monkeypatch, [_resp("<think>рассуждение модели</think>Пористость высокая.")])
    res = OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "вопрос"}]))
    assert res.text == "Пористость высокая."
    assert res.obj is None
    assert len(_FakeClient.calls) == 1
    # no OpenRouter provider-pin extension for local ollama
    assert "provider" not in _FakeClient.calls[0]["json"]


def test_ollama_structured_output_first_try_json_schema(monkeypatch):
    obj = {"answer": "ок", "claims": []}
    _install(monkeypatch, [_resp("<think>x</think>" + json.dumps(obj, ensure_ascii=False))])
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    res = OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                        response_schema=schema))
    assert res.obj == obj
    assert len(_FakeClient.calls) == 1
    assert _FakeClient.calls[0]["json"]["response_format"]["type"] == "json_schema"
    assert _FakeClient.calls[0]["json"]["response_format"]["json_schema"]["schema"] == schema


def test_ollama_falls_back_to_json_object_retry_once(monkeypatch):
    obj = {"answer": "ок", "claims": []}
    _install(monkeypatch, [
        _resp("<think>я не буду отвечать JSON</think>это не json"),     # attempt 1: invalid
        _resp("```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"),  # retry: fenced JSON
    ])
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    res = OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                        response_schema=schema))
    assert res.obj == obj
    assert len(_FakeClient.calls) == 2
    retry = _FakeClient.calls[1]["json"]
    assert retry["response_format"] == {"type": "json_object"}
    # the JSON schema is embedded into the retry system prompt
    assert retry["messages"][0]["role"] == "system"
    assert "JSON" in retry["messages"][0]["content"]
    assert json.dumps(schema, ensure_ascii=False)[:20] in retry["messages"][0]["content"]
    # token usage accumulated over both calls
    assert res.in_tokens == 20 and res.out_tokens == 40


def test_ollama_retry_failure_returns_text_with_none_obj(monkeypatch):
    _install(monkeypatch, [_resp("не json"), _resp("опять не json")])
    res = OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                        response_schema={"type": "object"}))
    assert res.obj is None          # caller decides what to do; nothing is invented
    assert res.text == "не json"    # first attempt's text is returned
    assert len(_FakeClient.calls) == 2


def test_ollama_passes_temperature_and_model_from_request(monkeypatch):
    _install(monkeypatch, [_resp("ок")])
    OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                        temperature=0.7, max_tokens=256))
    sent = _FakeClient.calls[0]["json"]
    assert sent["temperature"] == 0.7
    # reasoning tokens count toward max_tokens on qwen3 -> the provider floors the budget
    assert sent["max_tokens"] == OllamaProvider.MIN_MAX_TOKENS
    assert sent["model"] == "qwen3:4b"
    # no Authorization header without an api key (Ollama needs none)
    assert "Authorization" not in (_FakeClient.calls[0]["headers"] or {})


def test_ollama_respects_larger_caller_budget(monkeypatch):
    _install(monkeypatch, [_resp("ок")])
    OllamaProvider("http://localhost:11434/v1").chat(
        EP, ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                        max_tokens=8192))
    assert _FakeClient.calls[0]["json"]["max_tokens"] == 8192


def test_openrouter_defensively_parses_structured_json(monkeypatch):
    obj = {"answer": "ок", "claims": []}
    _install(monkeypatch, [_resp("<think>x</think>```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```")])
    schema = {"type": "object", "properties": {"answer": {"type": "string"}}}
    res = OpenRouterProvider("https://openrouter.ai/api/v1", "secret", timeout=222).chat(
        EP.model_copy(update={"provider": "deepinfra", "egress": "remote"}),
        ChatRequest(task="answer", messages=[{"role": "user", "content": "в"}],
                    response_schema=schema))
    assert res.obj == obj
    assert res.text == "```json\n" + json.dumps(obj, ensure_ascii=False) + "\n```"
    assert _FakeClient.calls[0]["json"]["provider"] == {"order": ["deepinfra"], "allow_fallbacks": False}
    assert _FakeClient.calls[0]["headers"]["Authorization"] == "Bearer secret"
