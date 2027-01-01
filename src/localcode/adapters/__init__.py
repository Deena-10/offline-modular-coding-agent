"""Language adapter registry and detection helpers."""

from __future__ import annotations

from pathlib import Path

from localcode.adapters.base import LanguageAdapter, LanguagePrompts
from localcode.adapters.go import GoAdapter
from localcode.adapters.java import JavaAdapter
from localcode.adapters.javascript import JavaScriptAdapter
from localcode.adapters.python import PythonAdapter
from localcode.adapters.react import ReactAdapter
from localcode.adapters.rust import RustAdapter

_ADAPTERS: dict[str, LanguageAdapter] = {
    "python": PythonAdapter(),
    "go": GoAdapter(),
    "java": JavaAdapter(),
    "javascript": JavaScriptAdapter(),
    "react": ReactAdapter(),
    "rust": RustAdapter(),
}


def get_adapter(language: str = "python") -> LanguageAdapter:
    """Return the registered LanguageAdapter for language (case-insensitive)."""
    key = (language or "python").strip().lower()
    adapter = _ADAPTERS.get(key)
    if adapter is None:
        supported = ", ".join(sorted(_ADAPTERS))
        raise ValueError(f"Unsupported language {language!r}. Supported: {supported}")
    return adapter


def adapter_availability(adapter: LanguageAdapter) -> tuple[bool, str]:
    """Return (available, reason) for an adapter."""
    fn = getattr(adapter, "is_available", None)
    if callable(fn):
        return fn()
    return True, ""


def list_adapters(*, supported_only: bool = True) -> list[LanguageAdapter]:
    """Return registered adapters, optionally filtered to supported & available ones."""
    adapters = list(_ADAPTERS.values())
    if supported_only:
        return [a for a in adapters if a.supported and adapter_availability(a)[0]]
    return adapters


def list_disabled_adapters() -> dict[str, str]:
    """Return {language: reason} for registered adapters currently unavailable (e.g., missing tree-sitter)."""
    disabled: dict[str, str] = {}
    for name, adapter in _ADAPTERS.items():
        ok, reason = adapter_availability(adapter)
        if not ok:
            disabled[name] = reason
    return disabled


def detect_project_language(project_root: Path) -> str:
    """Detect the project's primary language, defaulting to 'python'."""
    for adapter in _ADAPTERS.values():
        if adapter.supported and adapter.detect_project(project_root):
            return adapter.name
    return "python"


__all__ = [
    "GoAdapter",
    "JavaAdapter",
    "JavaScriptAdapter",
    "LanguageAdapter",
    "LanguagePrompts",
    "PythonAdapter",
    "ReactAdapter",
    "RustAdapter",
    "adapter_availability",
    "detect_project_language",
    "get_adapter",
    "list_adapters",
    "list_disabled_adapters",
]
