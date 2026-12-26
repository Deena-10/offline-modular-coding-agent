"""Configuration loader and Pydantic v2 schema for localcode."""

from __future__ import annotations

from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

import yaml
from pydantic import BaseModel, Field, field_validator

DEFAULT_EXCLUDE: list[str] = [
    ".git",
    "node_modules",
    "target",
    "build",
    "dist",
    ".venv",
    "__pycache__",
    ".agent",
]

_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


class LocalCodeConfig(BaseModel):
    """Runtime configuration for localcode, loaded from .agent/config.yaml."""

    model: str = "qwen2.5-coder:7b"
    ollama_url: str = "http://localhost:11434"
    num_ctx: int = Field(default=6144, ge=512)
    temperature_code: float = Field(default=0.1, ge=0.0, le=2.0)
    temperature_retry: float = Field(default=0.3, ge=0.0, le=2.0)
    temperature_json: float = Field(default=0.0, ge=0.0, le=2.0)
    keep_alive: str = "30m"
    request_timeout_seconds: float = Field(default=120.0, gt=0.0)
    num_predict_coder: int = Field(default=1200, ge=64)
    num_predict_tester: int = Field(default=1000, ge=64)
    num_predict_fixer: int = Field(default=1000, ge=64)
    num_predict_planner: int = Field(default=800, ge=64)
    num_predict_reviewer: int = Field(default=500, ge=64)
    language: str = "python"
    test_command: str = "pytest -q -x"
    source_dirs: list[str] = Field(default_factory=lambda: ["src"])
    test_dirs: list[str] = Field(default_factory=lambda: ["tests"])
    timeout_seconds: int = Field(default=120, ge=1)
    output_cap_chars: int = Field(default=20000, ge=100)
    max_fix_retries: int = Field(default=3, ge=0)
    reviewer_enabled: bool = False
    exclude: list[str] = Field(default_factory=lambda: list(DEFAULT_EXCLUDE))
    sandbox: Literal["none", "docker"] = "none"
    docker_image: str = ""
    docker_memory: str = "2g"
    docker_cpus: float = Field(default=2, gt=0)
    docker_network: str = "none"

    @field_validator("ollama_url")
    @classmethod
    def validate_local_ollama_url(cls, value: str) -> str:
        """Enforce offline-only policy: only local Ollama HTTP URLs are allowed."""
        parsed = urlparse(value.strip())
        if parsed.scheme not in {"http", "https"}:
            raise ValueError(f"ollama_url must use http or https scheme, got: {value!r}")
        if parsed.hostname not in _LOCAL_HOSTS:
            raise ValueError(
                f"ollama_url must point to a local host ({sorted(_LOCAL_HOSTS)}), got: {parsed.hostname!r}"
            )
        return value.strip().rstrip("/")

    @field_validator("language")
    @classmethod
    def validate_supported_language(cls, value: str) -> str:
        from localcode.adapters import get_adapter

        adapter = get_adapter(value)
        return adapter.name


def load_config(project_root: Path | None = None) -> LocalCodeConfig:
    """Load .agent/config.yaml from project_root if present, otherwise return defaults."""
    root = (project_root or Path.cwd()).resolve()
    config_path = root / ".agent" / "config.yaml"
    if not config_path.exists():
        return LocalCodeConfig()

    raw_text = config_path.read_text(encoding="utf-8")
    loaded = yaml.safe_load(raw_text)
    if loaded is None:
        return LocalCodeConfig()
    if not isinstance(loaded, dict):
        raise ValueError(f"Expected mapping in {config_path}, got {type(loaded).__name__}")

    return LocalCodeConfig.model_validate(loaded)
