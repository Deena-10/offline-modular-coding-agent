"""Append-only secret-masked project audit log inside .agent/audit.jsonl."""

from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from localcode.workspace import resolve_in_jail

_URL_CREDS_RE = re.compile(r"(https?://)([^:/@\s]+):([^@\s]+)@")
_KEY_VALUE_SECRET_RE = re.compile(
    r"(?i)(\b(?:api[_-]?key|token|secret|password|passwd|auth(?:_token)?|localcode_ui_token|x-localcode-token)\b\s*[:=]\s*[\"']?)([^\s\"',;\}]{4,})([\"']?)"
)
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)([A-Za-z0-9._\-]{6,})")
_KNOWN_TOKEN_RE = re.compile(r"\b(sk-[A-Za-z0-9_\-]{8,}|ghp_[A-Za-z0-9]{10,}|github_pat_[A-Za-z0-9_]{10,}|AKIA[0-9A-Z]{16})\b")


def mask_secrets(text: str) -> str:
    """Mask API keys, tokens, bearer headers, passwords, and embedded URL credentials."""
    masked = _URL_CREDS_RE.sub(r"\1***REDACTED***@", text)
    masked = _BEARER_RE.sub(r"\1***REDACTED***", masked)
    masked = _KEY_VALUE_SECRET_RE.sub(r"\1***REDACTED***\3", masked)
    masked = _KNOWN_TOKEN_RE.sub("***REDACTED***", masked)
    return masked


def _mask_value(val: Any) -> Any:
    if isinstance(val, str):
        return mask_secrets(val)
    if isinstance(val, dict):
        out: dict[str, Any] = {}
        for k, v in val.items():
            ks = str(k)
            if any(tok in ks.lower() for tok in ("token", "secret", "password", "api_key")):
                out[ks] = "***REDACTED***" if v else ""
            else:
                out[ks] = _mask_value(v)
        return out
    if isinstance(val, (list, tuple)):
        return [_mask_value(item) for item in val]
    return val


def append_audit_event(
    project_root: Path,
    event_type: str,
    **details: Any,
) -> Path | None:
    """Append one secret-masked audit event line to <project_root>/.agent/audit.jsonl."""
    root = project_root.resolve()
    audit_path = resolve_in_jail(root, ".agent/audit.jsonl")
    audit_path.parent.mkdir(parents=True, exist_ok=True)
    raw_record: dict[str, Any] = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "event": event_type,
        **details,
    }
    record = _mask_value(raw_record)
    line = json.dumps(record, ensure_ascii=False)
    with audit_path.open("a", encoding="utf-8") as fh:
        fh.write(line + "\n")
    return audit_path


def read_audit_events(project_root: Path, limit: int = 200) -> list[dict[str, Any]]:
    """Read up to *limit* most recent audit entries from .agent/audit.jsonl."""
    root = project_root.resolve()
    audit_path = resolve_in_jail(root, ".agent/audit.jsonl")
    if not audit_path.is_file():
        return []
    events: list[dict[str, Any]] = []
    for line in audit_path.read_text(encoding="utf-8", errors="replace").splitlines():
        raw = line.strip()
        if not raw:
            continue
        try:
            parsed = json.loads(raw)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            events.append(_mask_value(parsed))
    if limit > 0 and len(events) > limit:
        return events[-limit:]
    return events
