"""Runtime configuration. All knobs come from env (.env) so behavior is reproducible
and the skeleton runs with safe offline defaults."""
from __future__ import annotations

from enum import Enum
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

# Repo root = kernel/ (settings.py is kernel/backend/app/settings.py). Used to resolve
# .env / model_policy.yaml / data so the app runs the same from any CWD.
REPO_ROOT = Path(__file__).resolve().parents[2]


class InferenceMode(str, Enum):
    remote = "remote"  # LLM/VLM via OpenRouter open-weight (data leaves env) — demo default
    local = "local"    # vLLM, zero egress — enterprise wedge / proof


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=str(REPO_ROOT / ".env"), extra="ignore")

    # ── routing / safety ──
    inference_mode: InferenceMode = InferenceMode.remote
    no_network: bool = True            # hard offline switch (skeleton default)
    fast_ingestion_mode: bool = False  # full OCR path always exists; this only toggles laziness

    # ── providers ──
    openrouter_api_key: str = ""
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    openrouter_timeout_s: float = 300.0
    deepseek_api_key: str = ""
    vllm_base_url: str = "http://vllm:8000/v1"
    # Local Ollama endpoint (OpenAI-compatible; M1/CPU dev box zero-egress path).
    ollama_base_url: str = "http://localhost:11434/v1"
    ollama_timeout_s: float = 300.0

    # ── policy ──
    model_policy_path: str = "model_policy.yaml"

    # ── storage / infra ──
    storage_uri: str = "file:///data"
    # auto = postgres when POSTGRES_DSN is set AND reachable (2s probe), else memory with a
    # loud warning. postgres = strict/fail-closed. memory = explicit offline.
    store_backend: str = "auto"   # auto | memory | postgres
    # auto = dramatiq when REDIS_URL is set AND reachable (1s ping), else memory with a
    # loud warning. dramatiq = strict/fail-closed. memory = inline daemon-thread queue.
    queue_backend: str = "auto"   # auto | memory | dramatiq
    postgres_dsn: str = ""
    redis_url: str = ""
    qdrant_url: str = ""
    neo4j_uri: str = ""
    neo4j_auth: str = ""

    # ── ingestion / index / embeddings / rerank ──
    render_max_pages: int = 0   # 0 = all; cap useful for quick demos / inline runs
    embedder_mode: str = "auto"  # auto | stub | bge-m3  (strict modes fail-closed, no silent stub)
    reranker_mode: str = "auto"  # auto | stub | bge-reranker-v2-m3 (strict mode fail-closed)
    rerank_candidate_cap: int = 20  # cross-encoder cap; plan requires rerank <=20 candidates
    graph_backend: str = "memory"   # memory | neo4j
    graph_extraction_mode: str = "rule"  # rule | hybrid | llm (LLM adds structured NER/RE; rule fallback)
    graph_llm_max_blocks: int = 6        # cap slow local LLM extraction during ingest
    index_backend: str = "memory"  # memory | qdrant
    ocr_routes_path: str = "data/ocr_routes.yaml"

    # ── api / auth ──
    api_key: str = "dev-key-change-me"
    require_auth: bool = False   # scaffolded; OFF in skeleton. tenant isolation NOT yet enforced.
    log_level: str = "INFO"

    @property
    def egress_allowed(self) -> bool:
        """True only when we may actually call the network."""
        return not self.no_network

    @property
    def resolved_model_policy_path(self) -> str:
        """Find the policy file regardless of CWD: as-given, else relative to repo root."""
        p = Path(self.model_policy_path)
        if p.is_absolute() and p.exists():
            return str(p)
        if p.exists():
            return str(p.resolve())
        return str(REPO_ROOT / self.model_policy_path)

    @property
    def resolved_data_dir(self) -> str:
        return str(REPO_ROOT / "data")


_settings: Settings | None = None


def get_settings() -> Settings:
    global _settings
    if _settings is None:
        _settings = Settings()
    return _settings


def reset_settings() -> None:
    global _settings
    _settings = None
