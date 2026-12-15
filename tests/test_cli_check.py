"""Tests for localcode.cli and environment checks."""

from __future__ import annotations

from typer.testing import CliRunner

from localcode import __version__
from localcode.cli import app, inspect_ollama_env
from localcode.llm.client import RunningModelInfo

runner = CliRunner()


def test_cli_help_and_version() -> None:
    help_res = runner.invoke(app, ["--help"])
    assert help_res.exit_code == 0
    assert "check" in help_res.stdout

    ver_res = runner.invoke(app, ["--version"])
    assert ver_res.exit_code == 0
    assert __version__ in ver_res.stdout


def test_inspect_ollama_env_process_and_user_registry() -> None:
    results_ok = inspect_ollama_env(
        environ={"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"},
        user_env_reader=lambda _: None,
    )
    assert all(r.passed for r in results_ok)

    results_user_fallback = inspect_ollama_env(
        environ={},
        user_env_reader=lambda k: {"OLLAMA_FLASH_ATTENTION": "1", "OLLAMA_KV_CACHE_TYPE": "q8_0"}.get(k),
    )
    assert all(r.passed for r in results_user_fallback)
    assert "Windows User env" in results_user_fallback[0].detail

    results_missing = inspect_ollama_env(environ={}, user_env_reader=lambda _: None)
    assert all(not r.passed for r in results_missing)

    results_wrong = inspect_ollama_env(
        environ={"OLLAMA_FLASH_ATTENTION": "0", "OLLAMA_KV_CACHE_TYPE": "f16"},
        user_env_reader=lambda _: None,
    )
    assert all(not r.passed for r in results_wrong)


def _make_fake_client(size_vram: int) -> type:
    class FakeClient:
        def __init__(self, *_: object, **__: object) -> None:
            pass

        def __enter__(self) -> FakeClient:
            return self

        def __exit__(self, *_: object) -> None:
            pass

        def check_health(self) -> dict[str, str]:
            return {"version": "0.40.19"}

        def has_model(self, *_: object) -> bool:
            return True

        def chat(self, *_: object, **__: object) -> str:
            return "OK"

        def get_running_models(self) -> list[RunningModelInfo]:
            return [
                RunningModelInfo(
                    name="qwen2.5-coder:7b",
                    size=5000,
                    size_vram=size_vram,
                    context_length=6144,
                )
            ]

        def chat_structured(self, _msgs: object, schema_model: type, **__: object) -> object:
            return schema_model(status="ready", ok=True)

    return FakeClient


def test_check_command_passes_when_mocked_ok(monkeypatch: object) -> None:
    from localcode import cli

    monkeypatch.setattr(cli, "OllamaClient", _make_fake_client(5000))  # type: ignore[attr-defined]
    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "1")
    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")

    res = runner.invoke(app, ["check"])
    assert res.exit_code == 0
    assert "100.0% GPU" in res.stdout


def test_check_command_warns_when_gpu_at_least_70_percent(monkeypatch: object) -> None:
    from localcode import cli

    monkeypatch.setattr(cli, "OllamaClient", _make_fake_client(4000))  # type: ignore[attr-defined]
    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "1")
    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")

    res = runner.invoke(app, ["check"])
    assert res.exit_code == 0
    assert "WARNING" in res.stdout
    assert "80.0% GPU" in res.stdout


def test_check_command_fails_when_gpu_below_70_percent(monkeypatch: object) -> None:
    from localcode import cli

    monkeypatch.setattr(cli, "OllamaClient", _make_fake_client(3000))  # type: ignore[attr-defined]
    monkeypatch.setenv("OLLAMA_FLASH_ATTENTION", "1")
    monkeypatch.setenv("OLLAMA_KV_CACHE_TYPE", "q8_0")

    res = runner.invoke(app, ["check"])
    assert res.exit_code == 1
    assert "FAIL" in res.stdout
    assert "60.0% GPU" in res.stdout
    assert "close other GPU apps" in res.stdout
    assert "lower num_ctx to 6144" not in res.stdout
