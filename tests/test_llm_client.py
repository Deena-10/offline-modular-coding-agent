"""Unit tests for localcode.llm.client using httpx.MockTransport."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from pydantic import BaseModel

from localcode.config import LocalCodeConfig
from localcode.llm.client import (
    OllamaClient,
    OllamaConnectionError,
    OllamaStructuredOutputError,
    OllamaTimeoutError,
)


class SampleSchema(BaseModel):
    answer: int
    ok: bool


def _make_client(handler: object, *, max_http_retries: int = 1) -> OllamaClient:
    transport = httpx.MockTransport(handler)  # type: ignore[arg-type]
    http_client = httpx.Client(base_url="http://localhost:11434", transport=transport)
    return OllamaClient(
        LocalCodeConfig(),
        http_client=http_client,
        max_http_retries=max_http_retries,
        retry_backoff_seconds=0.0,
    )


def test_health_tags_and_ps() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/api/version":
            return httpx.Response(200, json={"version": "0.40.19"})
        if request.url.path == "/api/tags":
            return httpx.Response(
                200,
                json={"models": [{"name": "qwen2.5-coder:7b"}, {"name": "llama3:latest"}]},
            )
        if request.url.path == "/api/ps":
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "qwen2.5-coder:7b",
                            "size": 5000,
                            "size_vram": 5000,
                            "context_length": 8192,
                        },
                        {
                            "name": "split-model:7b",
                            "size": 5000,
                            "size_vram": 3500,
                            "context_length": 8192,
                        },
                    ]
                },
            )
        return httpx.Response(404)

    with _make_client(handler) as client:
        assert client.check_health() == {"version": "0.40.19"}
        assert client.has_model("qwen2.5-coder:7b") is True
        assert client.has_model("llama3") is True
        assert client.has_model("missing:7b") is False

        running = client.get_running_models()
        assert len(running) == 2
        assert running[0].is_full_gpu is True
        assert running[0].gpu_percent == 100.0
        assert running[1].is_full_gpu is False
        assert running[1].gpu_percent == 70.0


def test_chat_sends_options_and_writes_log(tmp_path: Path) -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["body"] = json.loads(request.content.decode("utf-8"))
        return httpx.Response(200, json={"message": {"role": "assistant", "content": "OK"}})

    log_file = tmp_path / "logs" / "step1.txt"
    with _make_client(handler) as client:
        reply = client.chat(
            [{"role": "user", "content": "Reply with OK."}],
            num_predict=16,
            log_path=log_file,
        )

    assert reply == "OK"
    body = captured["body"]
    assert isinstance(body, dict)
    assert body["model"] == "qwen2.5-coder:7b"
    assert body["stream"] is False
    assert body["keep_alive"] == "30m"
    assert body["options"] == {"num_ctx": 6144, "temperature": 0.1, "num_predict": 16}

    log_text = log_file.read_text(encoding="utf-8")
    assert "Reply with OK." in log_text
    assert "OK" in log_text


def test_chat_structured_retries_on_validation_error() -> None:
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        body = json.loads(request.content.decode("utf-8"))
        assert body["options"]["temperature"] == 0.0
        assert "properties" in body["format"]
        if calls == 1:
            return httpx.Response(200, json={"message": {"content": '{"answer": "bad", "ok": true}'}})
        return httpx.Response(200, json={"message": {"content": '{"answer": 42, "ok": true}'}})

    with _make_client(handler) as client:
        result = client.chat_structured(
            [{"role": "user", "content": "Give answer 42"}],
            SampleSchema,
            max_validation_retries=2,
        )

    assert calls == 2
    assert result == SampleSchema(answer=42, ok=True)


def test_chat_structured_raises_after_retry_exhaustion() -> None:
    def handler(_: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json={"message": {"content": "not json"}})

    with _make_client(handler) as client:
        with pytest.raises(OllamaStructuredOutputError, match="failed after 3 attempts"):
            client.chat_structured(
                [{"role": "user", "content": "Give json"}],
                SampleSchema,
                max_validation_retries=2,
            )


def test_http_500_retries_and_timeout_raises() -> None:
    calls = 0

    def flaky_handler(_: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(500, text="temporary error")
        return httpx.Response(200, json={"version": "0.40.19"})

    with _make_client(flaky_handler, max_http_retries=1) as client:
        assert client.check_health()["version"] == "0.40.19"
    assert calls == 2

    def timeout_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    with _make_client(timeout_handler, max_http_retries=0) as client:
        with pytest.raises(OllamaTimeoutError):
            client.check_health()

    def connect_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("refused", request=request)

    with _make_client(connect_handler, max_http_retries=0) as client:
        with pytest.raises(OllamaConnectionError):
            client.check_health()
