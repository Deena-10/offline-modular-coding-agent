"""Supply chain dependency audit and offline lockfile/URL verification."""

from __future__ import annotations

import ast
import importlib.metadata
import re
import tomllib
from dataclasses import dataclass, field
from pathlib import Path

from localcode.deps_parser import normalize_package_name

REPO_ROOT = Path(__file__).resolve().parent.parent.parent

_REQ_NAME_RE = re.compile(r"^\s*([A-Za-z0-9._-]+)")
_LOCK_PIN_RE = re.compile(r"^\s*([A-Za-z0-9._-]+)==([^\s;\\]+)")
_SHA256_HASH_RE = re.compile(r"--hash=sha256:([0-9a-fA-F]{64})")
_HTTP_URL_RE = re.compile(r"https?://[^\s\"'<>`\\)]+", re.IGNORECASE)

_IMPORT_TO_DIST: dict[str, str] = {
    "yaml": "pyyaml",
    "pydantic": "pydantic",
    "httpx": "httpx",
    "langgraph": "langgraph",
    "langchain_core": "langgraph",
    "typer": "typer",
    "rich": "rich",
    "fastapi": "fastapi",
    "starlette": "fastapi",
    "uvicorn": "uvicorn",
    "pytest": "pytest",
}


@dataclass(frozen=True)
class DependencyAuditRow:
    """Single Python or Rust dependency audit entry."""

    ecosystem: str  # "python" | "rust"
    name: str
    declared_spec: str
    locked_version: str
    hash_count: int
    in_lock: bool
    status: str  # "OK" | "MISSING_LOCK" | "MISSING_HASH" | "VERSION_MISMATCH" | "UNUSED" | "NOT_IN_LOCK"
    detail: str


@dataclass(frozen=True)
class SupplyChainAuditResult:
    """Combined Python + Rust lockfile and dependency audit report."""

    rows: list[DependencyAuditRow] = field(default_factory=list)
    flags: list[str] = field(default_factory=list)
    python_lock_exists: bool = False
    cargo_lock_exists: bool = False

    @property
    def passed(self) -> bool:
        return len(self.flags) == 0


def parse_requirements_lock(lock_path: Path) -> dict[str, tuple[str, list[str]]]:
    """Parse pip hash-pinned requirements.lock -> {norm_name: (version, [sha256_hashes])}."""
    if not lock_path.is_file():
        return {}
    entries: dict[str, tuple[str, list[str]]] = {}
    current_name: str | None = None
    current_ver = ""
    current_hashes: list[str] = []

    def _flush() -> None:
        nonlocal current_name, current_ver, current_hashes
        if current_name:
            entries[current_name] = (current_ver, list(current_hashes))
        current_name = None
        current_ver = ""
        current_hashes = []

    for raw_line in lock_path.read_text(encoding="utf-8").splitlines():
        stripped = raw_line.strip()
        if not stripped or stripped.startswith("#") or stripped.startswith("-"):
            if stripped.startswith("--hash="):
                current_hashes.extend(_SHA256_HASH_RE.findall(stripped))
            continue
        m = _LOCK_PIN_RE.match(stripped)
        if m:
            _flush()
            current_name = normalize_package_name(m.group(1))
            current_ver = m.group(2)
            current_hashes = _SHA256_HASH_RE.findall(stripped)
        elif current_name:
            current_hashes.extend(_SHA256_HASH_RE.findall(stripped))
    _flush()
    return entries


def parse_cargo_lock(lock_path: Path) -> dict[str, tuple[str, str]]:
    """Parse Cargo.lock -> {crate_name_lower: (version, checksum)}."""
    if not lock_path.is_file():
        return {}
    data = tomllib.loads(lock_path.read_text(encoding="utf-8"))
    crates: dict[str, tuple[str, str]] = {}
    for pkg in data.get("package", []):
        if not isinstance(pkg, dict):
            continue
        name = str(pkg.get("name", "")).strip().lower()
        ver = str(pkg.get("version", "")).strip()
        checksum = str(pkg.get("checksum", "")).strip()
        if name:
            crates[name] = (ver, checksum)
    return crates


def _imported_python_modules(src_dir: Path) -> set[str]:
    modules: set[str] = set()
    if not src_dir.is_dir():
        return modules
    for py_file in src_dir.rglob("*.py"):
        try:
            tree = ast.parse(py_file.read_text(encoding="utf-8", errors="replace"))
        except SyntaxError:
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    modules.add(alias.name.split(".")[0].lower())
            elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                modules.add(node.module.split(".")[0].lower())
    return modules


def audit_supply_chain(
    repo_root: Path,
    *,
    installed_packages: dict[str, str] | None = None,
) -> SupplyChainAuditResult:
    """Audit pyproject.toml + requirements.lock and desktop Cargo.toml + Cargo.lock."""
    root = repo_root.resolve()
    rows: list[DependencyAuditRow] = []
    flags: list[str] = []

    py_lock_path = root / "requirements.lock"
    py_lock = parse_requirements_lock(py_lock_path)
    if not py_lock_path.is_file():
        flags.append("Missing Python hash lockfile: requirements.lock")

    pyproject_path = root / "pyproject.toml"
    declared_py: dict[str, str] = {}
    dev_py: dict[str, str] = {}
    if pyproject_path.is_file():
        pdata = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        for req in pdata.get("project", {}).get("dependencies", []):
            m = _REQ_NAME_RE.match(str(req))
            if m:
                declared_py[normalize_package_name(m.group(1))] = str(req).strip()
        for req in pdata.get("project", {}).get("optional-dependencies", {}).get("dev", []):
            m = _REQ_NAME_RE.match(str(req))
            if m:
                dev_py[normalize_package_name(m.group(1))] = str(req).strip()

    imported_mods = _imported_python_modules(root / "src" / "localcode")
    used_dists = {_IMPORT_TO_DIST.get(mod, mod) for mod in imported_mods}

    for name, spec in sorted({**declared_py, **dev_py}.items()):
        locked = py_lock.get(name)
        is_unused = name in declared_py and name not in used_dists
        if locked is None:
            status = "MISSING_LOCK"
            flags.append(f"Python dependency '{name}' is not pinned in requirements.lock")
            rows.append(
                DependencyAuditRow("python", name, spec, "-", 0, False, status, "Missing from requirements.lock")
            )
            continue
        ver, hashes = locked
        if not hashes:
            status = "MISSING_HASH"
            flags.append(f"Python dependency '{name}=={ver}' has no --hash=sha256 in requirements.lock")
            rows.append(
                DependencyAuditRow("python", name, spec, ver, 0, True, status, "Missing sha256 hash")
            )
        elif is_unused:
            status = "UNUSED"
            flags.append(f"Declared Python dependency '{name}' appears unused in src/localcode/")
            rows.append(
                DependencyAuditRow("python", name, spec, ver, len(hashes), True, status, "Not imported in src/localcode")
            )
        else:
            rows.append(
                DependencyAuditRow("python", name, spec, ver, len(hashes), True, "OK", f"Pinned with {len(hashes)} hash(es)")
            )

    # Check installed environment packages when supplied (or read-only importlib metadata for direct deps)
    if installed_packages is None:
        env_pkgs: dict[str, str] = {}
        try:
            for dist in importlib.metadata.distributions():
                dname = normalize_package_name(dist.metadata["Name"] or "")
                if dname and dname != "localcode":
                    env_pkgs[dname] = str(dist.version)
        except OSError:
            env_pkgs = {}
    else:
        env_pkgs = {normalize_package_name(k): v for k, v in installed_packages.items()}

    for pkg_name, pkg_ver in sorted(env_pkgs.items()):
        if pkg_name in declared_py or pkg_name in dev_py or pkg_name in py_lock:
            locked = py_lock.get(pkg_name)
            if locked and locked[0] != pkg_ver:
                flags.append(
                    f"Installed Python package '{pkg_name}' version {pkg_ver} does not match lockfile {locked[0]}"
                )
        elif installed_packages is not None:
            flags.append(f"Installed Python package '{pkg_name}=={pkg_ver}' is not in requirements.lock")
            rows.append(
                DependencyAuditRow("python", pkg_name, "(installed)", pkg_ver, 0, False, "NOT_IN_LOCK", "Installed package missing from requirements.lock")
            )

    # Rust crates (desktop/src-tauri)
    cargo_toml_path = root / "desktop" / "src-tauri" / "Cargo.toml"
    cargo_lock_path = root / "desktop" / "src-tauri" / "Cargo.lock"
    cargo_lock = parse_cargo_lock(cargo_lock_path)
    if cargo_toml_path.is_file() and not cargo_lock_path.is_file():
        flags.append("Missing Rust lockfile: desktop/src-tauri/Cargo.lock")

    if cargo_toml_path.is_file():
        cdata = tomllib.loads(cargo_toml_path.read_text(encoding="utf-8"))
        pkg_name_self = str(cdata.get("package", {}).get("name", "")).strip().lower()
        for sec in ("dependencies", "build-dependencies"):
            for crate_name, spec in sorted(cdata.get(sec, {}).items()):
                cname = crate_name.strip().lower()
                locked_c = cargo_lock.get(cname)
                if locked_c is None:
                    flags.append(f"Rust crate '{crate_name}' is not in Cargo.lock")
                    rows.append(
                        DependencyAuditRow("rust", crate_name, str(spec), "-", 0, False, "MISSING_LOCK", "Not in Cargo.lock")
                    )
                else:
                    cver, csum = locked_c
                    if not csum:
                        flags.append(f"Rust crate '{crate_name} {cver}' has no checksum in Cargo.lock")
                        rows.append(
                            DependencyAuditRow("rust", crate_name, str(spec), cver, 0, True, "MISSING_HASH", "No checksum in Cargo.lock")
                        )
                    else:
                        rows.append(
                            DependencyAuditRow("rust", crate_name, str(spec), cver, 1, True, "OK", "Pinned with Cargo checksum")
                        )
        # Flag any non-local crate inside Cargo.lock missing a checksum
        for lname, (lver, lsum) in sorted(cargo_lock.items()):
            if lname == pkg_name_self:
                continue
            if not lsum:
                flags.append(f"Transitive Rust crate '{lname} {lver}' in Cargo.lock has no checksum")

    return SupplyChainAuditResult(
        rows=rows,
        flags=flags,
        python_lock_exists=py_lock_path.is_file(),
        cargo_lock_exists=cargo_lock_path.is_file(),
    )


def scan_non_loopback_urls(repo_root: Path) -> list[str]:
    """Scan frontend assets and Tauri config/Rust sources for any http(s) URL other than 127.0.0.1."""
    root = repo_root.resolve()
    targets: list[Path] = [
        root / "src" / "localcode" / "ui_static" / "index.html",
        root / "desktop" / "frontend" / "index.html",
        root / "desktop" / "src-tauri" / "tauri.conf.json",
        root / "desktop" / "src-tauri" / "capabilities" / "default.json",
        root / "desktop" / "src-tauri" / "src" / "lib.rs",
        root / "desktop" / "src-tauri" / "src" / "main.rs",
    ]
    violations: list[str] = []
    for path in targets:
        if not path.is_file():
            continue
        rel = path.relative_to(root).as_posix()
        for lineno, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), start=1):
            for match in _HTTP_URL_RE.findall(line):
                lower = match.lower()
                if lower.startswith(("http://127.0.0.1", "https://127.0.0.1")):
                    continue
                violations.append(f"{rel}:{lineno}: {match}")
    return violations
