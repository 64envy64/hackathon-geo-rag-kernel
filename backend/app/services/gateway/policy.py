"""Provider-policy-as-code: capability table + the request contract used for preflight.

Routing key is the TUPLE {model_id, provider, modalities, structured_outputs, zdr, egress},
not the model_id alone. Forbidden providers/models are rejected even if present in the table.
"""
from __future__ import annotations

from enum import Enum
from pathlib import Path

import yaml
from pydantic import BaseModel, Field


class Modality(str, Enum):
    text = "text"
    image = "image"
    video = "video"


class EndpointCapability(BaseModel):
    model_id: str
    provider: str
    modalities: list[Modality] = [Modality.text]
    structured_outputs: bool = False
    context_length: int = 8192
    zdr: bool = False
    egress: str = "remote"   # remote|local
    role: list[str] = Field(default_factory=list)
    preferred: bool = False


class ChatRequest(BaseModel):
    task: str                       # answer|extract|judge|vlm|caption|ocr_correct|embed
    messages: list[dict] = Field(default_factory=list)
    required_modalities: list[Modality] = [Modality.text]
    require_structured_outputs: bool = False
    require_zdr: bool = False
    response_schema: dict | None = None
    max_tokens: int = 1024
    temperature: float = 0.2


class ProviderPolicy(BaseModel):
    forbidden_providers: set[str] = Field(default_factory=set)
    forbidden_model_substrings: list[str] = Field(default_factory=list)
    preferred_providers: dict[str, str] = Field(default_factory=dict)
    endpoints: list[EndpointCapability] = Field(default_factory=list)

    @classmethod
    def load(cls, path: str | Path) -> "ProviderPolicy":
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}
        return cls(
            forbidden_providers=set(data.get("forbidden_providers", [])),
            forbidden_model_substrings=data.get("forbidden_model_substrings", []),
            preferred_providers=data.get("preferred_providers", {}),
            endpoints=[EndpointCapability(**e) for e in data.get("endpoints", [])],
        )

    def is_forbidden(self, ep: EndpointCapability) -> bool:
        if ep.provider in self.forbidden_providers:
            return True
        mid = ep.model_id.lower()
        return any(sub.lower() in mid for sub in self.forbidden_model_substrings)
