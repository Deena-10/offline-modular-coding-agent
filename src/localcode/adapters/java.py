"""Java (Maven) LanguageAdapter: pom.xml parser, tree-sitter-java, Surefire/javac parser, offline Docker."""

from __future__ import annotations

import hashlib
import json
import re
import xml.etree.ElementTree as ET
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

from localcode.adapters.base import LanguagePrompts
from localcode.config import DEFAULT_EXCLUDE, LocalCodeConfig
from localcode.deps_parser import DeclaredDependency
from localcode.import_validator import ImportValidationResult, ImportViolation, SyntaxErrorInfo
from localcode.sandbox import build_docker_run_args
from localcode.symbol_indexer import IndexUpdateResult, compute_file_hash, load_context_map
from localcode.test_runner import ErrorItem, TestResult, cap_output, compute_error_hash
from localcode.workspace import resolve_in_jail

JAVA_BASE_IMAGE = "localcode-base-java:22-maven"
_DOCKER_PROJECT_LABEL = "localcode.project"

# Maven [ERROR] /app/src/main/java/Foo.java:[12,5] message  OR  javac /app/.../Foo.java:12: error: ...
_MVN_ERR_BRACKET_RE = re.compile(r"\[ERROR\]\s+((?:/app/)?[^:\r\n]+\.java):\[(\d+),\d+\]\s*(.+)")
_JAVAC_ERR_COLON_RE = re.compile(r"^\s*(?:(?:/app/)?([^:\r\n]+\.java)):(\d+):\s*(?:error:\s*)?(.+)$")

CODER_SYSTEM_PROMPT_JAVA = """HARD RULES:
1. Write ONLY the single requested Java file (` ```java ` fenced block, one public class matching the filename).
2. Start with the exact `package <pkg>;` matching the folder under `src/main/java/`.
3. Use ONLY `java.*`/`javax.*`, dependencies declared in `pom.xml`, project classes in SIGNATURES, or ALLOWED IMPORTS.
4. Implement every interface, acceptance criterion, and example cleanly.
5. Output ONLY one fenced ```java code block. No explanations or prose.

Example output:
```java
package com.bench;

public class Calculator {
    public static int add(int a, int b) {
        return a + b;
    }
}
```

REMINDER: One public class matching the filename. Output only ```java code."""

TESTER_SYSTEM_PROMPT_JAVA = """HARD RULES:
1. Write JUnit 5 (`org.junit.jupiter.api.*`) unit tests for ONE `*Test.java` file covering every item in EXAMPLES and ACCEPTANCE CRITERIA.
2. Start with the exact `package <pkg>;` matching the folder under `src/test/java/`.
3. Use ONLY `java.*`, JUnit 5 (`@Test`, `Assertions.*`), `pom.xml` dependencies, project classes in SIGNATURES, and ALLOWED IMPORTS.
4. Write explicit `@Test` methods for every concrete input/output pair in EXAMPLES.
5. Output ONLY one fenced ```java code block. No explanations or prose.

Example output:
```java
package com.bench;

import org.junit.jupiter.api.Test;
import static org.junit.jupiter.api.Assertions.*;

public class CalculatorTest {
    @Test
    void testAdd() {
        assertEquals(5, Calculator.add(2, 3));
    }
}
```

REMINDER: Use JUnit 5 (`org.junit.jupiter.api.Test`). Output only ```java code."""

FIXER_SYSTEM_PROMPT_JAVA = """HARD RULES:
1. Fix ONLY the small import, symbol, or syntax error reported below.
2. Make an actual code change: SEARCH and REPLACE must NOT be identical.
3. Output ONLY optional `FILE: <path>` plus Aider-style SEARCH/REPLACE blocks.

REMINDER: Use only allowed imports. Output only SEARCH/REPLACE blocks."""

FIXER_ESCALATE_SYSTEM_PROMPT_JAVA = """HARD RULES:
1. Write a clean, fresh implementation of the failing Java file from scratch using the spec, EXAMPLES, error, and failing test below.
2. Do NOT repeat the mistakes listed in FAILED APPROACHES.
3. Keep the exact `package <pkg>;` and public class name matching the filename.
4. Default to regenerating the production `.java` file. ONLY if the failing test contradicts ACCEPTANCE CRITERIA or EXAMPLES, put `FILE: <test_file_path>` on line 1 and rewrite the failing test without skipping or removing assertions.
5. Output ONLY optional `FILE: ...` plus one fenced ```java code block. No prose.

REMINDER: Output only ```java code."""


def _make_java_parser() -> Any:
    try:
        import tree_sitter
        import tree_sitter_java
    except ImportError as exc:
        raise RuntimeError(
            f"Java adapter requires tree-sitter and tree-sitter-java ({exc}). "
            "Use D:\\Local Code Agent\\.venv\\Scripts\\python.exe."
        ) from exc
    return tree_sitter.Parser(tree_sitter.Language(tree_sitter_java.language()))


def _strip_ns(tag: str) -> str:
    return tag.split("}", maxsplit=1)[-1]


def parse_pom_xml(project_root: Path) -> dict[str, Any]:
    """Parse pom.xml returning group_id, artifact_id, java_version, test_framework, and dependencies."""
    root = project_root.resolve()
    pom_path = resolve_in_jail(root, "pom.xml")
    if not pom_path.is_file():
        return {
            "group_id": "",
            "artifact_id": "",
            "java_version": "",
            "test_framework": "",
            "dependencies": [],
        }

    tree = ET.parse(pom_path)
    xml_root = tree.getroot()

    def _find_text(parent: ET.Element, name: str) -> str:
        for child in parent:
            if _strip_ns(child.tag) == name and child.text:
                return child.text.strip()
        return ""

    group_id = _find_text(xml_root, "groupId")
    artifact_id = _find_text(xml_root, "artifactId")
    java_version = ""
    for child in xml_root:
        if _strip_ns(child.tag) == "properties":
            for prop in child:
                pname = _strip_ns(prop.tag)
                if pname in {"maven.compiler.release", "maven.compiler.source", "java.version"} and prop.text:
                    java_version = prop.text.strip()
                    break

    deps: list[DeclaredDependency] = []
    test_framework = ""
    for child in xml_root:
        if _strip_ns(child.tag) == "dependencies":
            for dep_el in child:
                if _strip_ns(dep_el.tag) != "dependency":
                    continue
                g = _find_text(dep_el, "groupId")
                a = _find_text(dep_el, "artifactId")
                v = _find_text(dep_el, "version")
                if g and a:
                    deps.append(DeclaredDependency(name=f"{g}:{a}", version_spec=v))
                    if "junit-jupiter" in a:
                        test_framework = "junit5"
                    elif a == "junit" and not test_framework:
                        test_framework = "junit4"

    return {
        "group_id": group_id,
        "artifact_id": artifact_id,
        "java_version": java_version,
        "test_framework": test_framework,
        "dependencies": deps,
    }


def _node_text(node: Any, src_bytes: bytes) -> str:
    return src_bytes[node.start_byte : node.end_byte].decode("utf-8", errors="replace")


def index_java_file(
    file_path: Path,
    project_root: Path,
    *,
    content_hash: str | None = None,
) -> dict[str, Any]:
    """Extract package, imports, classes, constructors, and methods using tree-sitter-java."""
    root = project_root.resolve()
    resolved = resolve_in_jail(root, file_path)
    src_bytes = resolved.read_bytes()
    file_hash = content_hash or hashlib.sha256(src_bytes).hexdigest()

    parser = _make_java_parser()
    tree = parser.parse(src_bytes)
    root_node = tree.root_node

    pkg_name = ""
    imports: list[str] = []
    classes: list[dict[str, Any]] = []

    for child in root_node.children:
        if child.type == "package_declaration":
            raw = _node_text(child, src_bytes).replace("package", "", 1).strip().rstrip(";").strip()
            pkg_name = raw
        elif child.type == "import_declaration":
            raw = _node_text(child, src_bytes).replace("import", "", 1).strip()
            if raw.startswith("static "):
                raw = raw[len("static ") :].strip()
            raw = raw.rstrip(";").strip()
            if raw:
                imports.append(raw)
        elif child.type in {"class_declaration", "interface_declaration", "record_declaration", "enum_declaration"}:
            name_node = child.child_by_field_name("name")
            cname = _node_text(name_node, src_bytes) if name_node else "Unknown"
            methods: list[str] = []
            body = child.child_by_field_name("body")
            if body is not None:
                for member in body.children:
                    if member.type in {"method_declaration", "constructor_declaration"}:
                        m_body = member.child_by_field_name("body")
                        sig_end = m_body.start_byte if m_body is not None else member.end_byte
                        sig = src_bytes[member.start_byte : sig_end].decode("utf-8", errors="replace").strip().rstrip(";").strip()
                        if sig:
                            methods.append(sig)
            classes.append({"name": cname, "bases": [], "fields": [], "methods": methods})

    return {
        "module": pkg_name or resolved.stem,
        "hash": file_hash,
        "classes": classes,
        "functions": [],
        "constants": [],
        "imports": sorted(set(imports)),
    }


def _discover_java_source_files(project_root: Path, exclude: Sequence[str]) -> list[Path]:
    root = project_root.resolve()
    excluded = set(exclude)
    found: list[Path] = []
    for path in sorted(root.rglob("*.java")):
        if not path.is_file():
            continue
        rel = path.relative_to(root)
        rel_posix = rel.as_posix()
        if any(part in excluded for part in rel.parts):
            continue
        if rel_posix.startswith("src/test/") or path.name.endswith("Test.java"):
            continue
        found.append(path)
    return found


def _translate_java_path(raw_path: str, project_root: Path) -> str:
    cleaned = raw_path.strip().replace("\\", "/")
    if cleaned.startswith("/app/"):
        return cleaned[len("/app/") :]
    root_posix = project_root.resolve().as_posix().rstrip("/") + "/"
    if cleaned.lower().startswith(root_posix.lower()):
        return cleaned[len(root_posix) :]
    return cleaned


def _parse_surefire_reports(project_root: Path) -> list[ErrorItem]:
    reports_dir = project_root / "target" / "surefire-reports"
    if not reports_dir.is_dir():
        return []
    errors: list[ErrorItem] = []
    for xml_file in sorted(reports_dir.glob("TEST-*.xml")):
        try:
            tree = ET.parse(xml_file)
        except ET.ParseError:
            continue
        suite = tree.getroot()
        for tc in suite.findall(".//testcase"):
            test_name = tc.attrib.get("name", "")
            cls_name = tc.attrib.get("classname", "")
            for tag in ("failure", "error"):
                el = tc.find(tag)
                if el is None:
                    continue
                msg = el.attrib.get("message", "").strip() or (el.text or "").strip().splitlines()[0]
                text_body = el.text or ""
                line_no: int | None = None
                file_rel = ""
                if cls_name:
                    simple = cls_name.rsplit(".", maxsplit=1)[-1]
                    m = re.search(rf"{re.escape(simple)}\.java:(\d+)", text_body)
                    if m:
                        line_no = int(m.group(1))
                    candidate = f"src/test/java/{cls_name.replace('.', '/')}.java"
                    if (project_root / candidate).is_file():
                        file_rel = candidate
                errors.append(
                    ErrorItem(
                        file=file_rel,
                        line=line_no,
                        message=msg[:300],
                        test_name=test_name or cls_name,
                    )
                )
    return errors


class JavaAdapter:
    """Adapter #3: Java with Maven (pom.xml, tree-sitter-java, Surefire/javac parser, mvn -o Docker)."""

    name: str = "java"
    display_name: str = "Java"
    supported: bool = True
    experimental: bool = False
    base_image_name: str = JAVA_BASE_IMAGE
    source_extension: str = ".java"
    default_source_dirs: tuple[str, ...] = ("src/main/java", "src")
    default_test_dirs: tuple[str, ...] = ("src/test/java", "tests")

    def is_available(self) -> tuple[bool, str]:
        try:
            import tree_sitter  # noqa: F401
            import tree_sitter_java  # noqa: F401
            return True, ""
        except ImportError as exc:
            return False, f"Missing {exc.name or 'tree_sitter_java'}; use .venv Python."

    def detect_project(self, project_root: Path) -> bool:
        root = project_root.resolve()
        return (root / "pom.xml").is_file() or any(root.rglob("*.java"))

    def parse_dependencies(self, project_root: Path) -> list[DeclaredDependency]:
        return list(parse_pom_xml(project_root)["dependencies"])

    def manifest_hash(self, project_root: Path) -> str:
        pom = resolve_in_jail(project_root, "pom.xml")
        if not pom.is_file():
            return "none"
        return hashlib.sha256(pom.read_bytes()).hexdigest()

    def generate_base_dockerfile(self) -> str:
        return (
            "FROM openjdk:22-jdk\n"
            'LABEL localcode.base="java"\n'
            "RUN curl -fsSL https://archive.apache.org/dist/maven/maven-3/3.9.9/binaries/apache-maven-3.9.9-bin.tar.gz "
            "| tar -xz -C /opt && ln -s /opt/apache-maven-3.9.9/bin/mvn /usr/local/bin/mvn\n"
            "WORKDIR /app\n"
        )

    def generate_project_dockerfile(self, project_root: Path) -> str:
        root = project_root.resolve()
        proj_label = re.sub(r"[^A-Za-z0-9._-]+", "-", root.name).strip("-") or "project"
        label_line = f'LABEL {_DOCKER_PROJECT_LABEL}="{proj_label}"\n'
        pom = resolve_in_jail(root, "pom.xml")
        if pom.is_file():
            return (
                f"FROM {self.base_image_name}\n"
                f"{label_line}"
                "WORKDIR /app\n"
                "COPY pom.xml .\n"
                "RUN mkdir -p src/test/java && echo 'public class _WarmupTest {}' > src/test/java/_WarmupTest.java "
                "&& mvn -B -Dmaven.repo.local=/opt/m2/repository dependency:go-offline "
                "&& (mvn -B -Dmaven.repo.local=/opt/m2/repository test || true) "
                "&& rm -rf src target\n"
            )
        return (
            f"FROM {self.base_image_name}\n"
            f"{label_line}"
            "WORKDIR /app\n"
        )

    def build_test_command(
        self,
        config: LocalCodeConfig,
        project_root: Path,
        *,
        junit_xml_path: Path | None = None,
        container_name: str | None = None,
    ) -> list[str]:
        if config.sandbox == "docker":
            return build_docker_run_args(
                config,
                project_root,
                ["mvn", "-o", "-B", "-Dmaven.repo.local=/opt/m2/repository", "test"],
                container_name=container_name or "localcode-java",
                extra_env={"MAVEN_OPTS": "-Duser.home=/app/.agent/sandbox/tmp"},
            )
        return ["mvn", "-o", "-B", "test"]

    def parse_test_results(
        self,
        stdout: str,
        stderr: str,
        returncode: int,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        junit_xml_path: Path | None = None,
        timed_out: bool = False,
        duration: float = 0.0,
    ) -> TestResult:
        root = project_root.resolve()
        combined = f"{stdout}\n{stderr}".strip()
        capped = cap_output(combined, config.output_cap_chars)
        if not timed_out and returncode == 0:
            return TestResult(
                passed=True,
                category="passed",
                errors=[],
                raw_tail=capped,
                duration=duration,
                error_hash="",
            )

        if timed_out:
            errs = [
                ErrorItem(
                    file="",
                    line=None,
                    message=f"Test command timed out after {config.timeout_seconds}s",
                )
            ]
            return TestResult(
                passed=False,
                category="timeout",
                errors=errs,
                raw_tail=capped,
                duration=duration,
                error_hash=compute_error_hash("timeout", errs, capped),
            )

        errors = _parse_surefire_reports(root)
        compile_errors: list[ErrorItem] = []
        for line in combined.splitlines():
            m1 = _MVN_ERR_BRACKET_RE.search(line)
            if m1:
                compile_errors.append(
                    ErrorItem(
                        file=_translate_java_path(m1.group(1), root),
                        line=int(m1.group(2)),
                        message=m1.group(3).strip(),
                    )
                )
                continue
            m2 = _JAVAC_ERR_COLON_RE.match(line)
            if m2:
                compile_errors.append(
                    ErrorItem(
                        file=_translate_java_path(m2.group(1), root),
                        line=int(m2.group(2)),
                        message=m2.group(3).strip(),
                    )
                )

        lower = combined.lower()
        if (
            "offline mode" in lower
            or "not cached in the local repository" in lower
            or "the goal you specified requires a project to execute" in lower
            or "no pom in this directory" in lower
            or "docker daemon not reachable" in lower
        ):
            category = "environment"
            all_errs = errors or compile_errors
        elif "compilation error" in lower or (compile_errors and not errors):
            category = "syntax"
            all_errs = compile_errors
        elif errors or "there are test failures" in lower:
            category = "test_failure"
            all_errs = errors or compile_errors
        else:
            category = "syntax" if compile_errors else "test_failure"
            all_errs = compile_errors or errors

        if not all_errs:
            tail = [ln.strip() for ln in combined.splitlines() if ln.strip()][-3:]
            all_errs = [ErrorItem(file="", line=None, message=" | ".join(tail) or "mvn test failed")]

        err_hash = compute_error_hash(category, all_errs, capped)
        return TestResult(
            passed=False,
            category=category,
            errors=all_errs,
            raw_tail=capped,
            duration=duration,
            error_hash=err_hash,
        )

    def index_file(
        self,
        file_path: Path,
        project_root: Path,
        *,
        source_dirs: Sequence[str] | None = None,
    ) -> dict[str, Any]:
        return index_java_file(file_path, project_root)

    def update_context_map(
        self,
        project_root: Path,
        *,
        files: Sequence[Path | str] | None = None,
        source_dirs: Sequence[str] | None = None,
        exclude: Sequence[str] | None = None,
    ) -> IndexUpdateResult:
        root = project_root.resolve()
        ex = exclude if exclude is not None else DEFAULT_EXCLUDE
        context_map = load_context_map(root)

        if files is None:
            targets = _discover_java_source_files(root, ex)
        else:
            targets = [resolve_in_jail(root, f) for f in files if str(f).endswith(".java")]

        reparsed: list[str] = []
        skipped: list[str] = []
        for path in targets:
            if not path.is_file():
                continue
            rel_key = path.relative_to(root).as_posix()
            cur_hash = compute_file_hash(path)
            existing = context_map.get(rel_key)
            if isinstance(existing, dict) and existing.get("hash") == cur_hash:
                skipped.append(rel_key)
                continue
            context_map[rel_key] = index_java_file(path, root, content_hash=cur_hash)
            reparsed.append(rel_key)

        cm_path = resolve_in_jail(root, ".agent/context_map.json")
        if reparsed or not cm_path.is_file():
            cm_path.parent.mkdir(parents=True, exist_ok=True)
            cm_path.write_text(json.dumps(context_map, indent=2) + "\n", encoding="utf-8")

        return IndexUpdateResult(
            context_map=context_map,
            reparsed_files=reparsed,
            skipped_files=skipped,
            removed_files=[],
        )

    def validate_imports(
        self,
        source: str,
        project_root: Path,
        config: LocalCodeConfig,
        *,
        allowed_imports: Sequence[str] = (),
        context_map: Mapping[str, Any] | None = None,
        target_rel_path: str | None = None,
    ) -> ImportValidationResult:
        src_bytes = source.encode("utf-8")
        tree = _make_java_parser().parse(src_bytes)
        if tree.root_node.has_error:
            return ImportValidationResult(
                valid=False,
                syntax_error=SyntaxErrorInfo(line=1, message="Java syntax error detected by tree-sitter-java."),
            )

        pom_info = parse_pom_xml(project_root)
        group_id = str(pom_info.get("group_id", ""))
        dep_groups = {d.name.split(":", maxsplit=1)[0] for d in pom_info.get("dependencies", [])}
        allowed_set = {a.strip().rstrip(";") for a in allowed_imports if a and a.strip()}

        cm = context_map if context_map is not None else load_context_map(project_root)
        project_pkgs: set[str] = set()
        for entry in cm.values():
            if isinstance(entry, dict) and isinstance(entry.get("module"), str) and entry["module"]:
                project_pkgs.add(entry["module"])
                for cls in entry.get("classes", []):
                    if isinstance(cls, dict) and cls.get("name"):
                        project_pkgs.add(f"{entry['module']}.{cls['name']}")

        violations: list[ImportViolation] = []
        missing_deps: list[str] = []

        for child in tree.root_node.children:
            if child.type != "import_declaration":
                continue
            raw = _node_text(child, src_bytes).replace("import", "", 1).strip()
            if raw.startswith("static "):
                raw = raw[len("static ") :].strip()
            imp = raw.rstrip(";").strip()
            line_no = child.start_point[0] + 1
            if imp.startswith(("java.", "javax.")):
                continue
            if group_id and (imp == group_id or imp.startswith(group_id + ".")):
                continue
            if any(imp == p or imp.startswith(p + ".") for p in project_pkgs):
                continue
            if any(imp.startswith(g + ".") for g in dep_groups):
                continue
            if any(imp == a or imp.startswith(a.rstrip("*") + ".") or (a.endswith(".*") and imp.startswith(a[:-1])) for a in allowed_set):
                continue
            violations.append(
                ImportViolation(
                    module=imp,
                    line=line_no,
                    kind="disallowed_import",
                    message=f"Disallowed or undeclared Java import '{imp}' (not in java.*/javax.*, pom.xml, context_map, or Allowed imports).",
                )
            )
            if imp not in missing_deps:
                missing_deps.append(imp)

        return ImportValidationResult(
            valid=not violations,
            violations=violations,
            missing_dependencies=missing_deps,
        )

    def get_prompts(self) -> LanguagePrompts:
        return LanguagePrompts(
            coder_system=CODER_SYSTEM_PROMPT_JAVA,
            tester_system=TESTER_SYSTEM_PROMPT_JAVA,
            fixer_system=FIXER_SYSTEM_PROMPT_JAVA,
            fixer_escalate_system=FIXER_ESCALATE_SYSTEM_PROMPT_JAVA,
        )

    def spec_template(self, module_id: str = "01_example") -> str:
        title = module_id.replace("_", " ").title()
        return (
            f"# Module: {title}\n"
            "Language: java\n"
            "## Goal\n"
            "One or two clear sentences describing what this Java class provides.\n"
            "## Files\n"
            "- create: src/main/java/com/bench/Example.java\n"
            "- tests: src/test/java/com/bench/ExampleTest.java\n"
            "## Allowed imports\n"
            "- java.util.*\n"
            "## Interfaces\n"
            "- public static String trimOrThrow(String value)\n"
            "## Depends on\n"
            "- (none)\n"
            "## Acceptance criteria\n"
            "- trimOrThrow trims surrounding whitespace and throws IllegalArgumentException on null or blank input\n"
            "## Examples\n"
            '- trimOrThrow("  hi  ") -> "hi"\n'
            '- trimOrThrow("world") -> "world"\n'
            '- trimOrThrow("   ") -> throws IllegalArgumentException\n'
        )
