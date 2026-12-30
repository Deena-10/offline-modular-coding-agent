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


def list_adapters(*, supported_only: bool = True) -> list[LanguageAdapter]:
    """Return registered adapters, optionally filtered to supported ones."""
    adapters = list(_ADAPTERS.values())
    if supported_only:
        return [a for a in adapters if a.supported]
    return adapters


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
    "detect_project_language",
    "get_adapter",
    "list_adapters",
]
