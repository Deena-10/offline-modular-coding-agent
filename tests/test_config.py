"""Tests for localcode.config."""

from __future__ import annotations

from pathlib import Path

import pytest
from pydantic import ValidationError

from localcode.config import LocalCodeConfig, load_config


def test_default_config_values() -> None:
    cfg = LocalCodeConfig()
    assert cfg.model == "qwen2.5-coder:7b"
    assert cfg.ollama_url == "http://localhost:11434"
    assert cfg.num_ctx == 6144
    assert cfg.temperature_code == 0.1
    assert cfg.temperature_retry == 0.3
    assert cfg.temperature_json == 0.0
    assert cfg.keep_alive == "30m"
    assert cfg.test_command == "pytest -q -x"
    assert cfg.max_fix_retries == 3
    assert cfg.reviewer_enabled is False


def test_load_config_missing_file_returns_defaults(tmp_path: Path) -> None:
    cfg = load_config(tmp_path)
    assert cfg == LocalCodeConfig()


def test_load_config_reads_yaml_overrides(tmp_path: Path) -> None:
    agent_dir = tmp_path / ".agent"
    agent_dir.mkdir()
    (agent_dir / "config.yaml").write_text(
        "num_ctx: 4096\ntimeout_seconds: 60\nreviewer_enabled: true\n",
        encoding="utf-8",
    )
    cfg = load_config(tmp_path)
    assert cfg.num_ctx == 4096
    assert cfg.timeout_seconds == 60
    assert cfg.reviewer_enabled is True
    assert cfg.model == "qwen2.5-coder:7b"


def test_load_config_empty_yaml_returns_defaults(tmp_path: Path) -> None:
    agent_dir = tmp_path / ".agent"
    agent_dir.mkdir()
    (agent_dir / "config.yaml").write_text("", encoding="utf-8")
    assert load_config(tmp_path) == LocalCodeConfig()


def test_load_config_rejects_non_mapping_yaml(tmp_path: Path) -> None:
    agent_dir = tmp_path / ".agent"
    agent_dir.mkdir()
    (agent_dir / "config.yaml").write_text("- item1\n- item2\n", encoding="utf-8")
    with pytest.raises(ValueError, match="Expected mapping"):
        load_config(tmp_path)


def test_config_rejects_non_local_ollama_url() -> None:
    with pytest.raises(ValidationError, match="local host"):
        LocalCodeConfig(ollama_url="https://api.openai.com/v1")

    local_ip = LocalCodeConfig(ollama_url="http://127.0.0.1:11434/")
    assert local_ip.ollama_url == "http://127.0.0.1:11434"
