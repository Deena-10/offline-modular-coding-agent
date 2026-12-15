"""Local Ollama HTTP client with single-request serialization, retries, and structured output."""

from __future__ import annotations

import json
import threading
import time
from pathlib import Path
from typing import Any, TypeVar
from urllib.parse import urlparse

import httpx
from pydantic import BaseModel, ValidationError

from localcode.config import LocalCodeConfig

T = TypeVar("T", bound=BaseModel)

_LOCAL_HOSTS: frozenset[str] = frozenset({"localhost", "127.0.0.1", "::1"})


class OllamaError(RuntimeError):
    """Base exception for Ollama client failures."""


class OllamaConnectionError(OllamaError):
    """Raised when Ollama cannot be reached."""


class OllamaTimeoutError(OllamaError):
    """Raised when an Ollama HTTP request times out."""


class OllamaResponseError(OllamaError):
    """Raised when Ollama returns an unexpected HTTP status or payload."""


class OllamaStructuredOutputError(OllamaError):
    """Raised when structured output fails Pydantic validation after retries."""


class RunningModelInfo(BaseModel):
    """Status of a currently loaded model from Ollama /api/ps."""

    name: str
    size: int = 0
    size_vram: int = 0
    context_length: int | None = None

    @property
    def gpu_percent(self) -> float:
        """Percentage of the loaded model residing in VRAM."""
        if self.size <= 0:
            return 0.0
        return round((self.size_vram / self.size) * 100.0, 1)

    @property
    def is_full_gpu(self) -> bool:
        """True when 100% of the model is loaded on GPU."""
        return self.size > 0 and self.size_vram >= self.size


class OllamaClient:
    """Synchronous HTTP client for the local Ollama server."""

    def __init__(
        self,
        config: LocalCodeConfig | None = None,
        *,
        http_client: httpx.Client | None = None,
        max_http_retries: int = 2,
        retry_backoff_seconds: float = 0.5,
    ) -> None:
        self.config = config or LocalCodeConfig()
        parsed = urlparse(self.config.ollama_url)
        if parsed.hostname not in _LOCAL_HOSTS:
            raise ValueError(
                f"Refusing non-local Ollama URL {self.config.ollama_url!r}; only localhost is allowed."
            )
        self.base_url = self.config.ollama_url.rstrip("/")
        self.max_http_retries = max_http_retries
        self.retry_backoff_seconds = retry_backoff_seconds
        self._owns_client = http_client is None
        self._client = http_client or httpx.Client(
            base_url=self.base_url,
            timeout=httpx.Timeout(self.config.request_timeout_seconds, connect=5.0),
        )
        self._lock = threading.Lock()

    def close(self) -> None:
        """Close the underlying httpx.Client if owned by this instance."""
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> OllamaClient:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(self, method: str, path: str, *, json_body: dict[str, Any] | None = None) -> dict[str, Any]:
        """Send one serialized HTTP request to Ollama with bounded retries."""
        last_error: Exception | None = None
        with self._lock:
            for attempt in range(self.max_http_retries + 1):
                try:
                    response = self._client.request(method, path, json=json_body)
                except httpx.TimeoutException as exc:
                    last_error = exc
                    if attempt < self.max_http_retries:
                        time.sleep(self.retry_backoff_seconds * (attempt + 1))
                        continue
                    raise OllamaTimeoutError(
                        f"Timed out calling Ollama {method} {path} after {self.config.request_timeout_seconds}s"
                    ) from exc
                except httpx.TransportError as exc:
                    last_error = exc
                    if attempt < self.max_http_retries:
                        time.sleep(self.retry_backoff_seconds * (attempt + 1))
                        continue
                    raise OllamaConnectionError(
                        f"Could not connect to Ollama at {self.base_url}: {exc}"
                    ) from exc

                if response.status_code >= 500 and attempt < self.max_http_retries:
                    last_error = OllamaResponseError(
                        f"Ollama returned HTTP {response.status_code}: {response.text}"
                    )
                    time.sleep(self.retry_backoff_seconds * (attempt + 1))
                    continue

                if response.status_code >= 400:
                    raise OllamaResponseError(
                        f"Ollama returned HTTP {response.status_code} for {path}: {response.text}"
                    )

                try:
                    data = response.json()
                except ValueError as exc:
                    raise OllamaResponseError(f"Invalid JSON from Ollama {path}: {exc}") from exc

                if not isinstance(data, dict):
                    raise OllamaResponseError(f"Expected JSON object from Ollama {path}, got {type(data).__name__}")
                return data

        raise OllamaConnectionError(f"Failed calling Ollama {method} {path}: {last_error}")

    def check_health(self) -> dict[str, Any]:
        """Verify Ollama is running and return version metadata."""
        return self._request("GET", "/api/version")

    def list_models(self) -> list[dict[str, Any]]:
        """List locally installed models from /api/tags."""
        payload = self._request("GET", "/api/tags")
        models = payload.get("models", [])
        if not isinstance(models, list):
            raise OllamaResponseError("Expected 'models' list from /api/tags")
        return models

    def has_model(self, model_name: str | None = None) -> bool:
        """Return True if the configured (or specified) model exists locally."""
        target = model_name or self.config.model
        installed_names = {
            str(entry.get("name", "")) for entry in self.list_models() if isinstance(entry, dict)
        }
        if target in installed_names:
            return True
        if ":" not in target and f"{target}:latest" in installed_names:
            return True
        return False

    def get_running_models(self) -> list[RunningModelInfo]:
        """Query /api/ps to inspect loaded models and VRAM placement."""
        payload = self._request("GET", "/api/ps")
        raw_models = payload.get("models", [])
        if not isinstance(raw_models, list):
            raise OllamaResponseError("Expected 'models' list from /api/ps")
        return [RunningModelInfo.model_validate(item) for item in raw_models if isinstance(item, dict)]

    def chat(
        self,
        messages: list[dict[str, str]],
        *,
        temperature: float | None = None,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        format_schema: dict[str, Any] | str | None = None,
        log_path: Path | None = None,
    ) -> str:
        """Run a non-streaming /api/chat completion and return assistant message text."""
        options: dict[str, Any] = {
            "num_ctx": num_ctx if num_ctx is not None else self.config.num_ctx,
            "temperature": temperature if temperature is not None else self.config.temperature_code,
        }
        if num_predict is not None:
            options["num_predict"] = num_predict

        body: dict[str, Any] = {
            "model": self.config.model,
            "messages": messages,
            "stream": False,
            "keep_alive": self.config.keep_alive,
            "options": options,
        }
        if format_schema is not None:
            body["format"] = format_schema

        payload = self._request("POST", "/api/chat", json_body=body)
        message = payload.get("message")
        if not isinstance(message, dict) or not isinstance(message.get("content"), str):
            raise OllamaResponseError(f"Unexpected /api/chat response shape: {payload!r}")

        content: str = message["content"]
        if log_path is not None:
            _write_interaction_log(log_path, messages, content)
        return content

    def chat_structured(
        self,
        messages: list[dict[str, str]],
        schema_model: type[T],
        *,
        num_ctx: int | None = None,
        num_predict: int | None = None,
        max_validation_retries: int = 2,
        log_path: Path | None = None,
    ) -> T:
        """Run /api/chat with JSON schema enforcement and Pydantic validation retries."""
        schema = schema_model.model_json_schema()
        conversation = [dict(msg) for msg in messages]
        last_error = ""

        for attempt in range(max_validation_retries + 1):
            step_log = _step_log_path(log_path, attempt) if log_path is not None else None
            raw = self.chat(
                conversation,
                temperature=self.config.temperature_json,
                num_ctx=num_ctx,
                num_predict=num_predict,
                format_schema=schema,
                log_path=step_log,
            )
            try:
                return schema_model.model_validate_json(raw)
            except (ValidationError, json.JSONDecodeError) as exc:
                last_error = str(exc)
                if attempt >= max_validation_retries:
                    break
                conversation.append({"role": "assistant", "content": raw})
                conversation.append(
                    {
                        "role": "user",
                        "content": (
                            f"Your JSON output failed schema validation:\n{last_error}\n"
                            "Return only valid JSON matching the schema."
                        ),
                    }
                )

        raise OllamaStructuredOutputError(
            f"Structured output for {schema_model.__name__} failed after "
            f"{max_validation_retries + 1} attempts: {last_error}"
        )


def _step_log_path(base_path: Path, attempt: int) -> Path:
    if attempt == 0:
        return base_path
    return base_path.with_name(f"{base_path.stem}_retry{attempt}{base_path.suffix}")


def _write_interaction_log(log_path: Path, messages: list[dict[str, str]], response: str) -> None:
    log_path.parent.mkdir(parents=True, exist_ok=True)
    lines: list[str] = ["=== PROMPT ==="]
    for msg in messages:
        role = msg.get("role", "unknown")
        content = msg.get("content", "")
        lines.append(f"[{role}]\n{content}")
    lines.append("\n=== RESPONSE ===")
    lines.append(response)
    log_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
