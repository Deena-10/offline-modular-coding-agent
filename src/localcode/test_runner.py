"""Subprocess pytest runner, Windows/POSIX process-tree timeout, output cap, and error parser."""

from __future__ import annotations

import hashlib
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import uuid
import warnings
import xml.etree.ElementTree as ET
from pathlib import Path

from pydantic import BaseModel, Field

from localcode.audit_log import append_audit_event
from localcode.config import LocalCodeConfig
from localcode.sandbox import (
    CONTAINER_WORKDIR,
    build_docker_run_args,
    check_docker_daemon,
    check_rebuild_needed,
    docker_image_exists,
    kill_and_remove_container,
    make_container_name,
    resolve_docker_image,
)

_FILE_LINE_RE = re.compile(r"^\s*((?:[A-Za-z]:)?[^:\r\n]+\.py):(\d+)(?::\s*(.*))?$")
_TRACEBACK_FILE_RE = re.compile(r'File "([^"]+\.py)", line (\d+)')
_MODULE_NOT_FOUND_RE = re.compile(r"ModuleNotFoundError:\s*No module named ['\"]([^'\"]+)['\"]")
_HEX_ADDR_RE = re.compile(r"0x[0-9a-fA-F]+")
_WS_RE = re.compile(r"\s+")


class ErrorItem(BaseModel):
    """Single parsed test, collection, or environment error."""

    file: str
    line: int | None = None
    message: str
    test_name: str | None = None


class TestResult(BaseModel):
    """Structured outcome from running the configured test command."""

    passed: bool
    category: str  # "passed" | "syntax" | "test_failure" | "environment" | "timeout"
    errors: list[ErrorItem] = Field(default_factory=list)
    raw_tail: str = ""
    duration: float = 0.0
    error_hash: str = ""


def resolve_project_python(project_root: Path) -> str:
    """Return project .venv Python if present, otherwise current sys.executable."""
    root = project_root.resolve()
    candidates = [
        root / ".venv" / "Scripts" / "python.exe",
        root / ".venv" / "bin" / "python",
    ]
    for candidate in candidates:
        if candidate.is_file():
            return str(candidate)
    return sys.executable


def _split_command(command: str) -> list[str]:
    if not command.strip():
        raise ValueError("test_command must not be empty.")
    raw_tokens = shlex.split(command, posix=(os.name != "nt"))
    cleaned: list[str] = []
    for tok in raw_tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"}:
            cleaned.append(tok[1:-1])
        else:
            cleaned.append(tok)
    return cleaned


def build_test_command(
    config: LocalCodeConfig,
    project_root: Path,
    *,
    junit_xml_path: Path | str | None = None,
    container_name: str | None = None,
) -> list[str]:
    """Build argument list for host or Docker sandbox execution (never shell=True)."""
    root = project_root.resolve()
    tokens = _split_command(config.test_command)
    head = Path(tokens[0]).name.lower()

    if config.sandbox == "docker":
        if head in {"pytest", "pytest.exe", "py.test"}:
            inner = ["pytest", *tokens[1:]]
            is_pytest = True
        elif head in {"python", "python.exe", "python3"}:
            inner = ["python", *tokens[1:]]
            is_pytest = len(tokens) >= 3 and tokens[1] == "-m" and tokens[2] == "pytest"
        else:
            inner = list(tokens)
            is_pytest = False

        if is_pytest:
            if not any(a.startswith("--tb=") or a == "--tb" for a in inner):
                inner.append("--tb=short")
            if junit_xml_path is not None and not any(a.startswith("--junitxml") for a in inner):
                if isinstance(junit_xml_path, Path):
                    rel = junit_xml_path.resolve().relative_to(root).as_posix()
                    container_xml = f"{CONTAINER_WORKDIR}/{rel}"
                else:
                    raw_xml = str(junit_xml_path).replace("\\", "/")
                    container_xml = (
                        raw_xml
                        if raw_xml.startswith(f"{CONTAINER_WORKDIR}/")
                        else f"{CONTAINER_WORKDIR}/{raw_xml.lstrip('/')}"
                    )
                inner.append(f"--junitxml={container_xml}")

        cname = container_name or make_container_name()
        return build_docker_run_args(config, root, inner, container_name=cname)

    python_exe = resolve_project_python(root)

    if head in {"pytest", "pytest.exe", "py.test"}:
        args = [python_exe, "-m", "pytest", *tokens[1:]]
        is_pytest = True
    elif head in {"python", "python.exe", "python3"}:
        args = [python_exe, *tokens[1:]]
        is_pytest = len(tokens) >= 3 and tokens[1] == "-m" and tokens[2] == "pytest"
    else:
        args = tokens
        is_pytest = False

    if is_pytest:
        if not any(a.startswith("--tb=") or a == "--tb" for a in args):
            args.append("--tb=short")
        if junit_xml_path is not None and not any(a.startswith("--junitxml") for a in args):
            args.append(f"--junitxml={junit_xml_path}")

    return args


def cap_output(text: str, max_chars: int) -> str:
    """Cap output length, keeping both start and end when truncated."""
    if max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text

    marker = "\n... [output truncated] ...\n"
    if max_chars <= len(marker) + 10:
        return text[-max_chars:]

    budget = max_chars - len(marker)
    head_len = budget // 2
    tail_len = budget - head_len
    return f"{text[:head_len]}{marker}{text[-tail_len:]}"


def _normalize_file_path(raw_file: str, project_root: Path) -> str:
    if not raw_file:
        return ""
    cleaned = raw_file.strip()
    cleaned_posix = cleaned.replace("\\", "/")
    if cleaned_posix == CONTAINER_WORKDIR:
        return ""
    if cleaned_posix.startswith(f"{CONTAINER_WORKDIR}/"):
        return cleaned_posix[len(CONTAINER_WORKDIR) + 1 :]
    try:
        candidate = Path(cleaned)
        if candidate.is_absolute():
            rel = candidate.resolve().relative_to(project_root.resolve())
            return rel.as_posix()
    except (OSError, ValueError):
        pass
    return cleaned_posix


def _extract_location_from_traceback(tb_text: str, project_root: Path) -> tuple[str, int | None]:
    last_file = ""
    last_line: int | None = None
    for line in tb_text.splitlines():
        m1 = _FILE_LINE_RE.match(line)
        if m1:
            last_file = _normalize_file_path(m1.group(1), project_root)
            last_line = int(m1.group(2))
            continue
        m2 = _TRACEBACK_FILE_RE.search(line)
        if m2:
            last_file = _normalize_file_path(m2.group(1), project_root)
            last_line = int(m2.group(2))
    return last_file, last_line


def _parse_junit_xml(xml_path: Path, project_root: Path) -> list[ErrorItem]:
    if not xml_path.is_file() or xml_path.stat().st_size == 0:
        return []
    try:
        tree = ET.parse(xml_path)
    except ET.ParseError:
        return []

    errors: list[ErrorItem] = []
    root = tree.getroot()
    for tc in root.iter("testcase"):
        classname = tc.attrib.get("classname", "")
        name = tc.attrib.get("name", "")
        test_name = f"{classname}::{name}" if classname and name else (name or classname or None)

        for tag in ("failure", "error"):
            node = tc.find(tag)
            if node is None:
                continue
            body = node.text or ""
            attr_msg = node.attrib.get("message", "").strip()
            file_path, line_no = _extract_location_from_traceback(body, project_root)

            # Prefer explicit E-line from traceback if attr_msg is generic
            e_lines = [ln.strip()[2:].strip() for ln in body.splitlines() if ln.strip().startswith("E   ")]
            if attr_msg and attr_msg.lower() != "collection failure":
                msg = attr_msg
            elif e_lines:
                msg = e_lines[-1]
            else:
                non_empty = [ln.strip() for ln in body.splitlines() if ln.strip()]
                msg = non_empty[-1] if non_empty else f"Test {tag}"

            errors.append(
                ErrorItem(
                    file=file_path,
                    line=line_no,
                    message=msg,
                    test_name=test_name,
                )
            )
    return errors


def _parse_stdout_errors(output: str, project_root: Path) -> list[ErrorItem]:
    """Fallback parser for --tb=short / collection / environment errors."""
    lines = output.splitlines()
    errors: list[ErrorItem] = []

    current_file = ""
    current_line: int | None = None
    e_messages: list[str] = []

    for line in lines:
        m_file = _FILE_LINE_RE.match(line)
        if m_file:
            current_file = _normalize_file_path(m_file.group(1), project_root)
            current_line = int(m_file.group(2))
            tail = (m_file.group(3) or "").strip()
            if tail and any(tok in tail for tok in ("Error:", "Exception:", "SyntaxError", "IndentationError")):
                errors.append(
                    ErrorItem(file=current_file, line=current_line, message=tail, test_name=None)
                )
            continue

        m_tb = _TRACEBACK_FILE_RE.search(line)
        if m_tb:
            current_file = _normalize_file_path(m_tb.group(1), project_root)
            current_line = int(m_tb.group(2))
            continue

        stripped = line.strip()
        if stripped.startswith("E   "):
            msg = stripped[4:].strip()
            e_messages.append(msg)
            errors.append(
                ErrorItem(file=current_file, line=current_line, message=msg, test_name=None)
            )

    if not errors:
        # Handle plain Python stderr lines like `No module named pytest` or `SyntaxError: ...`
        non_empty = [ln.strip() for ln in lines if ln.strip()]
        if non_empty:
            summary = non_empty[-1]
            errors.append(ErrorItem(file=current_file, line=current_line, message=summary))

    return errors


def _is_local_module_name(mod_name: str, project_root: Path, config: LocalCodeConfig) -> bool:
    parts = mod_name.split(".")
    top = parts[0]
    if top in set(config.source_dirs) | set(config.test_dirs):
        return True
    search_roots = [project_root, *(project_root / d for d in config.source_dirs)]
    for base in search_roots:
        if (base / top).is_dir() or (base / f"{top}.py").is_file():
            return True
    return False


def _classify_failure(
    output: str,
    returncode: int,
    project_root: Path,
    config: LocalCodeConfig,
    *,
    timed_out: bool = False,
    launch_error: bool = False,
) -> str:
    if timed_out:
        return "timeout"
    if launch_error:
        return "environment"

    if "No module named pytest" in output or "No module named 'pytest'" in output:
        return "environment"

    lower_out = output.lower()
    if any(
        marker in lower_out
        for marker in (
            "cannot connect to the docker daemon",
            "error during connect",
            "unable to find image",
            "docker: error response from daemon",
            "pull access denied",
        )
    ):
        return "environment"

    if "SyntaxError:" in output or "IndentationError:" in output:
        return "syntax"

    mod_match = _MODULE_NOT_FOUND_RE.search(output)
    if mod_match:
        missing_mod = mod_match.group(1)
        if _is_local_module_name(missing_mod, project_root, config):
            return "syntax"
        return "environment"

    if "ImportError:" in output:
        return "syntax"

    if returncode == 4:
        return "environment"

    return "test_failure"


def compute_error_hash(category: str, errors: list[ErrorItem], raw_tail: str = "") -> str:
    """Compute a deterministic hash from category + file + line + normalized message."""
    if errors:
        first = errors[0]
        file_part = first.file.replace("\\", "/")
        line_part = str(first.line) if first.line is not None else ""
        msg_part = first.message
    else:
        file_part = ""
        line_part = ""
        msg_part = raw_tail.strip().splitlines()[-1] if raw_tail.strip() else ""

    norm_msg = _HEX_ADDR_RE.sub("0x...", msg_part)
    norm_msg = _WS_RE.sub(" ", norm_msg).strip()
    payload = f"{category}|{file_part}|{line_part}|{norm_msg}"
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def _kill_process_tree(proc: subprocess.Popen[str]) -> None:
    """Terminate proc and all child processes cleanly on Windows and POSIX."""
    if proc.poll() is not None:
        return
    if sys.platform == "win32":
        subprocess.run(
            ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
            capture_output=True,
            text=True,
            shell=False,
            check=False,
        )
        if proc.poll() is None:
            proc.kill()
    else:
        try:
            import signal

            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
        except OSError:
            proc.kill()


def _prepare_host_sub_env(root: Path, config: LocalCodeConfig) -> dict[str, str]:
    python_paths = [str(root)]
    for src_dir in config.source_dirs:
        candidate = (root / src_dir).resolve()
        if candidate.is_dir() and str(candidate) not in python_paths:
            python_paths.append(str(candidate))
    sub_env = os.environ.copy()
    existing_pp = sub_env.get("PYTHONPATH", "")
    sub_env["PYTHONPATH"] = os.pathsep.join(
        [*python_paths, existing_pp] if existing_pp else python_paths
    )
    return sub_env


def _execute_test_subprocess(
    cmd: list[str],
    *,
    root: Path,
    junit_path: Path,
    config: LocalCodeConfig,
    sub_env: dict[str, str] | None = None,
    container_name: str | None = None,
    warning_prefix: str = "",
) -> TestResult:
    start = time.monotonic()
    popen_kwargs: dict[str, object] = {
        "cwd": str(root),
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
        "shell": False,
    }
    if sub_env is not None:
        popen_kwargs["env"] = sub_env
    if sys.platform != "win32":
        popen_kwargs["start_new_session"] = True

    try:
        proc = subprocess.Popen(cmd, **popen_kwargs)  # type: ignore[arg-type]
    except OSError as exc:
        duration = round(time.monotonic() - start, 3)
        raw = cap_output(str(exc), config.output_cap_chars)
        errs = [ErrorItem(file="", line=None, message=str(exc))]
        return TestResult(
            passed=False,
            category="environment",
            errors=errs,
            raw_tail=raw,
            duration=duration,
            error_hash=compute_error_hash("environment", errs, raw),
        )

    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=config.timeout_seconds)
    except subprocess.TimeoutExpired as exc:
        timed_out = True
        if container_name:
            kill_and_remove_container(container_name)
        _kill_process_tree(proc)
        try:
            rem_out, rem_err = proc.communicate(timeout=5)
        except subprocess.TimeoutExpired:
            rem_out, rem_err = "", ""
        partial_out = exc.stdout if isinstance(exc.stdout, str) else (
            exc.stdout.decode("utf-8", errors="replace") if exc.stdout else ""
        )
        partial_err = exc.stderr if isinstance(exc.stderr, str) else (
            exc.stderr.decode("utf-8", errors="replace") if exc.stderr else ""
        )
        stdout = (partial_out or "") + (rem_out or "")
        stderr = (partial_err or "") + (rem_err or "")

    duration = round(time.monotonic() - start, 3)
    if config.language != "python":
        from localcode.adapters import get_adapter

        return get_adapter(config.language).parse_test_results(
            stdout,
            stderr,
            proc.returncode or 0,
            root,
            config,
            junit_xml_path=junit_path,
            timed_out=timed_out,
            duration=duration,
        )

    combined = "\n".join(part for part in (warning_prefix.strip(), stdout.strip(), stderr.strip()) if part)
    capped = cap_output(combined, config.output_cap_chars)

    if not timed_out and proc.returncode == 0:
        return TestResult(
            passed=True,
            category="passed",
            errors=[],
            raw_tail=capped,
            duration=duration,
            error_hash="",
        )

    category = _classify_failure(
        combined,
        proc.returncode or 1,
        root,
        config,
        timed_out=timed_out,
    )

    if timed_out:
        errors = [
            ErrorItem(
                file="",
                line=None,
                message=f"Test command timed out after {config.timeout_seconds}s",
            )
        ]
    else:
        errors = _parse_junit_xml(junit_path, root)
        if not errors:
            errors = _parse_stdout_errors(combined, root)

    err_hash = compute_error_hash(category, errors, capped)
    return TestResult(
        passed=False,
        category=category,
        errors=errors,
        raw_tail=capped,
        duration=duration,
        error_hash=err_hash,
    )


def run_tests(
    config: LocalCodeConfig,
    project_root: Path,
) -> TestResult:
    """Run the configured test command safely on host or in Docker sandbox."""
    root = project_root.resolve()

    if config.sandbox == "docker":
        start = time.monotonic()
        ok, daemon_msg = check_docker_daemon()
        if not ok:
            errs = [ErrorItem(file="", line=None, message=daemon_msg)]
            return TestResult(
                passed=False,
                category="environment",
                errors=errs,
                raw_tail=daemon_msg,
                duration=round(time.monotonic() - start, 3),
                error_hash=compute_error_hash("environment", errs, daemon_msg),
            )

        image_name = resolve_docker_image(config, root)
        if not docker_image_exists(image_name):
            msg = f"Docker sandbox image '{image_name}' not found. Run `localcode sandbox build`."
            errs = [ErrorItem(file="", line=None, message=msg)]
            return TestResult(
                passed=False,
                category="environment",
                errors=errs,
                raw_tail=msg,
                duration=round(time.monotonic() - start, 3),
                error_hash=compute_error_hash("environment", errs, msg),
            )

        warning_prefix = ""
        needs_rebuild, rebuild_msg = check_rebuild_needed(root, image_name, language=config.language)
        if needs_rebuild:
            warning_prefix = f"WARNING: {rebuild_msg}"
            warnings.warn(warning_prefix, RuntimeWarning, stacklevel=2)

        tmp_dir = root / ".agent" / "sandbox" / "tmp"
        tmp_dir.mkdir(parents=True, exist_ok=True)
        host_junit = tmp_dir / f"junit_{uuid.uuid4().hex[:10]}.xml"
        container_name = make_container_name()
        if config.language != "python":
            from localcode.adapters import get_adapter

            cmd = get_adapter(config.language).build_test_command(
                config,
                root,
                container_name=container_name,
            )
        else:
            cmd = build_test_command(
                config,
                root,
                junit_xml_path=host_junit,
                container_name=container_name,
            )
        append_audit_event(
            root,
            "docker_start",
            container=container_name,
            image=image_name,
            network=config.docker_network,
        )
        append_audit_event(
            root,
            "command_run",
            sandbox="docker",
            command=" ".join(cmd),
        )
        try:
            return _execute_test_subprocess(
                cmd,
                root=root,
                junit_path=host_junit,
                config=config,
                sub_env=None,
                container_name=container_name,
                warning_prefix=warning_prefix,
            )
        finally:
            if host_junit.exists():
                try:
                    host_junit.unlink()
                except OSError:
                    pass

    agent_dir = root / ".agent"
    agent_existed = agent_dir.exists()
    junit_dir = agent_dir / "sandbox" / "tmp" / f"host_{uuid.uuid4().hex[:10]}"
    junit_dir.mkdir(parents=True, exist_ok=True)
    junit_path = junit_dir / "report.xml"
    if config.language != "python":
        from localcode.adapters import get_adapter

        cmd = get_adapter(config.language).build_test_command(config, root)
    else:
        cmd = build_test_command(config, root, junit_xml_path=junit_path)
    sub_env = _prepare_host_sub_env(root, config)
    append_audit_event(
        root,
        "command_run",
        sandbox="none",
        command=" ".join(cmd),
    )
    try:
        return _execute_test_subprocess(
            cmd,
            root=root,
            junit_path=junit_path,
            config=config,
            sub_env=sub_env,
        )
    finally:
        shutil.rmtree(junit_dir, ignore_errors=True)
        if not agent_existed and agent_dir.exists():
            for empty_dir in (agent_dir / "sandbox" / "tmp", agent_dir / "sandbox", agent_dir):
                try:
                    empty_dir.rmdir()
                except OSError:
                    pass
