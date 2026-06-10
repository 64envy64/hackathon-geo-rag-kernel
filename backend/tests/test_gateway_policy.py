"""The compliance-critical tests: offline operation, fail-closed routing, forbidden bans,
preferred-provider selection, and citation-locality of the answer path."""
from __future__ import annotations

import os

import pytest

from app.services.gateway.audit import InMemoryAuditSink
from app.services.gateway.model_gateway import ModelGateway, PolicyError
from app.services.gateway.policy import ChatRequest, Modality, ProviderPolicy
from app.settings import Settings

POLICY_PATH = os.path.join(os.path.dirname(__file__), "..", "..", "model_policy.yaml")


def _gw(mode="remote", no_network=True, key="") -> ModelGateway:
    s = Settings(inference_mode=mode, no_network=no_network, openrouter_api_key=key,
                 model_policy_path=POLICY_PATH)
    return ModelGateway(s, ProviderPolicy.load(POLICY_PATH), InMemoryAuditSink())


def test_runs_offline_with_stub():
    gw = _gw()
    res, rcpt = gw.chat(ChatRequest(task="answer", messages=[{"role": "user", "content": "привет"}]))
    assert rcpt.stub is True
    assert rcpt.egress_mode == "remote-simulated"   # route valid, call stubbed
    assert "[STUB]" in res.text


def test_preferred_provider_with_structured_outputs():
    gw = _gw()
    # answer task requiring structured_outputs must pick DeepInfra (Baidu lacks it) for v4-flash
    ep = gw.select(ChatRequest(task="answer", require_structured_outputs=True))
    assert ep.model_id == "deepseek/deepseek-v4-flash"
    assert ep.provider == "deepinfra"
    assert ep.structured_outputs is True


def test_fail_closed_when_no_endpoint_qualifies():
    gw = _gw()
    # require_zdr on an image+structured task that no remote endpoint satisfies for task=ocr
    with pytest.raises(PolicyError):
        gw.select(ChatRequest(task="ocr", required_modalities=[Modality.image],
                              require_structured_outputs=True, require_zdr=True))


def test_local_mode_selects_local_egress_only():
    gw = _gw(mode="local")
    ep = gw.select(ChatRequest(task="answer"))
    assert ep.egress == "local"
    # ollama endpoints are FIRST in the policy table -> they win ties in local mode
    assert ep.provider == "ollama"
    assert ep.model_id == "qwen3:4b"


def test_local_mode_routes_vlm_to_gemma_via_ollama():
    gw = _gw(mode="local")
    ep = gw.select(ChatRequest(task="vlm", required_modalities=[Modality.image]))
    assert ep.egress == "local"
    assert ep.provider == "ollama"
    assert ep.model_id == "gemma3:4b"


def test_provider_for_dispatches_ollama_with_base_url():
    from app.services.gateway.providers import OllamaProvider, StubProvider

    s = Settings(inference_mode="local", no_network=False, model_policy_path=POLICY_PATH,
                 ollama_base_url="http://localhost:11434/v1", ollama_timeout_s=321)
    gw = ModelGateway(s, ProviderPolicy.load(POLICY_PATH), InMemoryAuditSink())
    ep = gw.select(ChatRequest(task="answer"))
    provider, is_stub = gw._provider_for(ep)
    # ollama needs NO api key -> the missing-credentials stub fallback must NOT trigger
    assert isinstance(provider, OllamaProvider)
    assert is_stub is False
    assert provider.base_url == "http://localhost:11434/v1"
    assert provider.timeout == 321

    # NO_NETWORK=true still forces the stub even for local ollama (hard offline switch)
    s2 = Settings(inference_mode="local", no_network=True, model_policy_path=POLICY_PATH)
    gw2 = ModelGateway(s2, ProviderPolicy.load(POLICY_PATH), InMemoryAuditSink())
    provider2, is_stub2 = gw2._provider_for(gw2.select(ChatRequest(task="answer")))
    assert isinstance(provider2, StubProvider)
    assert is_stub2 is True


def test_provider_for_dispatches_openrouter_with_timeout():
    from app.services.gateway.providers import OpenRouterProvider

    s = Settings(inference_mode="remote", no_network=False, openrouter_api_key="test-key",
                 openrouter_timeout_s=222, model_policy_path=POLICY_PATH)
    gw = ModelGateway(s, ProviderPolicy.load(POLICY_PATH), InMemoryAuditSink())
    ep = gw.select(ChatRequest(task="answer"))
    provider, is_stub = gw._provider_for(ep)
    assert isinstance(provider, OpenRouterProvider)
    assert is_stub is False
    assert provider.timeout == 222


def test_forbidden_provider_is_rejected_even_if_in_table():
    pol = ProviderPolicy.load(POLICY_PATH)
    from app.services.gateway.policy import EndpointCapability
    bad = EndpointCapability(model_id="gpt-oss-120b", provider="openai",
                             modalities=[Modality.text], structured_outputs=True,
                             egress="remote", role=["answer"])
    pol.endpoints.append(bad)
    gw = ModelGateway(Settings(model_policy_path=POLICY_PATH), pol, InMemoryAuditSink())
    # gpt-oss (OpenAI origin) and provider openai are both forbidden -> never selected
    ep = gw.select(ChatRequest(task="answer", require_structured_outputs=True))
    assert ep.provider != "openai"
    assert "gpt-oss" not in ep.model_id


def test_audit_receipt_recorded():
    gw = _gw()
    gw.chat(ChatRequest(task="answer", messages=[{"role": "user", "content": "x"}]))
    recent = gw.audit.recent()
    assert len(recent) == 1
    assert recent[0].prompt_sha256
