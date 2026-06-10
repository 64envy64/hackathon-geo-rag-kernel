"""ModelGateway — capability layer, not a dumb proxy.

Flow per call:
  1. preflight: filter the policy table to endpoints that satisfy
     {modalities, structured_outputs, zdr, egress==inference_mode} and are NOT forbidden.
  2. fail-closed: if no endpoint qualifies -> PolicyError (never silently route elsewhere).
  3. select: preferred provider first.
  4. dispatch: StubProvider when NO_NETWORK / missing creds; else httpx provider.
  5. route-receipt: one audit record per call (the compliance proof).
"""
from __future__ import annotations

import time
import uuid
from datetime import datetime, timezone

from app.logging_config import get_logger
from app.settings import Settings, get_settings

from .audit import AuditSink, RouteReceipt, get_audit_sink
from .policy import ChatRequest, EndpointCapability, ProviderPolicy
from .providers import ChatResult, OllamaProvider, OpenRouterProvider, StubProvider, VLLMProvider

log = get_logger("gateway")


class PolicyError(RuntimeError):
    """Raised when no allowed endpoint can satisfy the request (fail-closed)."""


class ModelGateway:
    def __init__(self, settings: Settings, policy: ProviderPolicy, audit: AuditSink):
        self.s = settings
        self.policy = policy
        self.audit = audit

    # ── preflight ──────────────────────────────────────────────────────────
    def _candidates(self, req: ChatRequest) -> list[EndpointCapability]:
        want_mods = set(req.required_modalities)
        target_egress = self.s.inference_mode.value
        out: list[EndpointCapability] = []
        for ep in self.policy.endpoints:
            if self.policy.is_forbidden(ep):
                continue
            if ep.egress != target_egress:
                continue
            if not want_mods.issubset(set(ep.modalities)):
                continue
            if req.require_structured_outputs and not ep.structured_outputs:
                continue
            if req.require_zdr and not ep.zdr:
                continue
            if req.task and ep.role and req.task not in ep.role:
                continue
            out.append(ep)
        return out

    def select(self, req: ChatRequest) -> EndpointCapability:
        cands = self._candidates(req)
        if not cands:
            raise PolicyError(
                f"No allowed endpoint for task={req.task} mode={self.s.inference_mode.value} "
                f"modalities={[m.value for m in req.required_modalities]} "
                f"structured={req.require_structured_outputs} zdr={req.require_zdr} (fail-closed)."
            )
        # preferred provider hint per model
        def rank(ep: EndpointCapability) -> tuple:
            pref = self.policy.preferred_providers.get(ep.model_id)
            return (0 if ep.provider == pref else 1, 0 if ep.preferred else 1)
        cands.sort(key=rank)
        return cands[0]

    # ── dispatch ───────────────────────────────────────────────────────────
    def _provider_for(self, ep: EndpointCapability):
        use_stub = self.s.no_network   # NO_NETWORK forces stub for EVERY provider, ollama included
        if ep.egress == "remote":
            if not self.s.openrouter_api_key:
                use_stub = True  # no creds -> safe stub
            provider = OpenRouterProvider(
                self.s.openrouter_base_url,
                self.s.openrouter_api_key,
                timeout=self.s.openrouter_timeout_s,
            )
        elif ep.provider == "ollama":
            # local Ollama needs NO api key — the missing-credentials stub fallback
            # above must never trigger here (only NO_NETWORK stubs it).
            provider = OllamaProvider(self.s.ollama_base_url, timeout=self.s.ollama_timeout_s)
        else:
            provider = VLLMProvider(self.s.vllm_base_url)
        if use_stub:
            return StubProvider(), True
        return provider, False

    def route_is_stub(self, ep: EndpointCapability) -> bool:
        """Would this endpoint be served by the StubProvider? (no provider call made)"""
        return self._provider_for(ep)[1]

    def chat(self, req: ChatRequest) -> tuple[ChatResult, RouteReceipt]:
        ep = self.select(req)               # raises PolicyError if nothing qualifies
        provider, is_stub = self._provider_for(ep)
        t0 = time.perf_counter()
        result = provider.chat(ep, req)
        latency_ms = int((time.perf_counter() - t0) * 1000)

        egress_mode = "none"
        if not is_stub:
            egress_mode = ep.egress
        elif ep.egress == "remote":
            egress_mode = "remote-simulated"  # route was valid; call was stubbed
        else:
            egress_mode = "local-simulated"

        receipt = RouteReceipt(
            receipt_id=f"rcpt_{uuid.uuid4().hex[:12]}",
            ts=datetime.now(timezone.utc).isoformat(),
            task=req.task,
            model_id=ep.model_id,
            provider=ep.provider if not is_stub else "stub",
            quantization=result.quantization,
            supported_params=(["structured_outputs"] if ep.structured_outputs else []),
            context_length=ep.context_length,
            egress_mode=egress_mode,
            inference_mode=self.s.inference_mode.value,
            prompt_sha256=RouteReceipt.hash_prompt(req.messages),
            in_tokens=result.in_tokens,
            out_tokens=result.out_tokens,
            latency_ms=latency_ms,
            stub=is_stub,
        )
        self.audit.record(receipt)
        log.info("model_call", task=req.task, model_id=ep.model_id, provider=receipt.provider,
                 egress=egress_mode, stub=is_stub, latency_ms=latency_ms)
        return result, receipt


_gateway: ModelGateway | None = None


def get_gateway() -> ModelGateway:
    global _gateway
    if _gateway is None:
        s = get_settings()
        _gateway = ModelGateway(s, ProviderPolicy.load(s.resolved_model_policy_path), get_audit_sink())
    return _gateway


def reset_gateway() -> None:
    """Drop the singleton (test isolation: settings may have been reset between tests)."""
    global _gateway
    _gateway = None
