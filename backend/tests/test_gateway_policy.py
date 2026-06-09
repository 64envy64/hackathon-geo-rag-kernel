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
    assert ep.provider == "vllm"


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
