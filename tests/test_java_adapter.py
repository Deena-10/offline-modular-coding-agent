"""Tests for Phase 13.2 Java (Maven) LanguageAdapter (unit + real Docker sandbox)."""

from __future__ import annotations

from pathlib import Path

import pytest

from localcode.adapters import LanguageAdapter, get_adapter
from localcode.adapters.java import JavaAdapter, parse_pom_xml
from localcode.config import LocalCodeConfig
from localcode.sandbox import (
    build_sandbox_image,
    check_docker_daemon,
    remove_labeled_sandbox_image,
)
from localcode.test_guard import safe_make_workspace, safe_rmtree
from localcode.test_runner import run_tests
from localcode.workspace import init_project

_DOCKER_OK, _DOCKER_REASON = check_docker_daemon()

_SAMPLE_POM = """<project xmlns="http://maven.apache.org/POM/4.0.0">
  <modelVersion>4.0.0</modelVersion>
  <groupId>com.bench</groupId>
  <artifactId>demo</artifactId>
  <version>1.0.0</version>
  <properties>
    <maven.compiler.source>22</maven.compiler.source>
    <maven.compiler.target>22</maven.compiler.target>
    <project.build.sourceEncoding>UTF-8</project.build.sourceEncoding>
  </properties>
  <dependencies>
    <dependency>
      <groupId>org.junit.jupiter</groupId>
      <artifactId>junit-jupiter</artifactId>
      <version>5.11.0</version>
      <scope>test</scope>
    </dependency>
  </dependencies>
</project>
"""


def test_java_adapter_protocol_and_pom_parsing(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "pom.xml").write_text(_SAMPLE_POM, encoding="utf-8")

    adapter = get_adapter("java")
    assert isinstance(adapter, LanguageAdapter)
    assert isinstance(adapter, JavaAdapter)
    assert adapter.detect_project(tmp_path) is True

    info = parse_pom_xml(tmp_path)
    assert info["group_id"] == "com.bench"
    assert info["java_version"] == "22"
    assert info["test_framework"] == "junit5"
    assert [d.name for d in info["dependencies"]] == ["org.junit.jupiter:junit-jupiter"]
    assert len(adapter.manifest_hash(tmp_path)) == 64

    assert "FROM openjdk:22-jdk" in adapter.generate_base_dockerfile()
    df_proj = adapter.generate_project_dockerfile(tmp_path)
    assert f"FROM {adapter.base_image_name}" in df_proj
    assert "dependency:go-offline" in df_proj


def test_java_import_validator_and_tree_sitter_incremental(tmp_path: Path) -> None:
    init_project(tmp_path, add_gitignore=True)
    (tmp_path / "pom.xml").write_text(_SAMPLE_POM, encoding="utf-8")
    src_dir = tmp_path / "src" / "main" / "java" / "com" / "bench"
    src_dir.mkdir(parents=True)
    calc_java = src_dir / "Calc.java"
    calc_java.write_text(
        "package com.bench;\n\n"
        "import java.util.List;\n\n"
        "public class Calc {\n"
        "    public static int add(int a, int b) { return a + b; }\n"
        "}\n",
        encoding="utf-8",
    )

    adapter = get_adapter("java")
    cfg = LocalCodeConfig(language="java")

    res1 = adapter.update_context_map(tmp_path)
    assert res1.reparsed_files == ["src/main/java/com/bench/Calc.java"]
    entry = res1.context_map["src/main/java/com/bench/Calc.java"]
    assert entry["module"] == "com.bench"
    assert entry["classes"][0]["name"] == "Calc"
    assert any("add(int a, int b)" in m for m in entry["classes"][0]["methods"])

    res2 = adapter.update_context_map(tmp_path)
    assert res2.reparsed_files == []
    assert res2.skipped_files == ["src/main/java/com/bench/Calc.java"]

    ok_val = adapter.validate_imports(calc_java.read_text(encoding="utf-8"), tmp_path, cfg)
    assert ok_val.valid is True

    bad_val = adapter.validate_imports(
        "package com.bench;\nimport com.undeclared.Magic;\npublic class X {}\n",
        tmp_path,
        cfg,
    )
    assert bad_val.valid is False
    assert bad_val.missing_dependencies == ["com.undeclared.Magic"]


def test_java_surefire_and_javac_output_parsing(tmp_path: Path) -> None:
    adapter = get_adapter("java")
    cfg = LocalCodeConfig(language="java")

    # Compilation error
    javac_out = (
        "[ERROR] COMPILATION ERROR :\n"
        "[ERROR] /app/src/main/java/com/bench/Calc.java:[7,16] cannot find symbol\n"
    )
    res_syn = adapter.parse_test_results(javac_out, "", 1, tmp_path, cfg)
    assert res_syn.category == "syntax"
    assert res_syn.errors[0].file == "src/main/java/com/bench/Calc.java"
    assert res_syn.errors[0].line == 7

    # Surefire XML test failure
    sr_dir = tmp_path / "target" / "surefire-reports"
    sr_dir.mkdir(parents=True)
    test_file = tmp_path / "src" / "test" / "java" / "com" / "bench"
    test_file.mkdir(parents=True)
    (test_file / "CalcTest.java").write_text("// test", encoding="utf-8")
    (sr_dir / "TEST-com.bench.CalcTest.xml").write_text(
        '<testsuite name="com.bench.CalcTest" tests="1" failures="1">'
        '<testcase name="testAdd" classname="com.bench.CalcTest">'
        '<failure message="expected: &lt;5&gt; but was: &lt;4&gt;">'
        'at com.bench.CalcTest.testAdd(CalcTest.java:11)\n'
        '</failure></testcase></testsuite>',
        encoding="utf-8",
    )
    res_fail1 = adapter.parse_test_results("There are test failures.", "", 1, tmp_path, cfg)
    res_fail2 = adapter.parse_test_results("There are test failures.", "", 1, tmp_path, cfg)
    assert res_fail1.category == "test_failure"
    assert res_fail1.errors[0].file == "src/test/java/com/bench/CalcTest.java"
    assert res_fail1.errors[0].line == 11
    assert res_fail1.error_hash == res_fail2.error_hash

    res_env = adapter.parse_test_results(
        "[ERROR] Cannot access central in offline mode", "", 1, tmp_path, cfg
    )
    assert res_env.category == "environment"

    res_to = adapter.parse_test_results("", "", 1, tmp_path, cfg, timed_out=True)
    assert res_to.category == "timeout"


def test_java_docker_real_sandbox_openjdk22_maven() -> None:
    if not _DOCKER_OK:
        pytest.skip(f"Docker daemon is not running: {_DOCKER_REASON}")

    ws = safe_make_workspace(prefix="java_p13_")
    image_name = ""
    try:
        init_project(ws, add_gitignore=True, default_sandbox="docker")
        (ws / "pom.xml").write_text(_SAMPLE_POM, encoding="utf-8")
        src_dir = ws / "src" / "main" / "java" / "com" / "bench"
        tst_dir = ws / "src" / "test" / "java" / "com" / "bench"
        src_dir.mkdir(parents=True)
        tst_dir.mkdir(parents=True)
        (src_dir / "Calc.java").write_text(
            "package com.bench;\npublic class Calc { public static int add(int a, int b) { return a + b; } }\n",
            encoding="utf-8",
        )
        (tst_dir / "CalcTest.java").write_text(
            "package com.bench;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
            "public class CalcTest { @Test void testAdd() { assertEquals(5, Calc.add(2, 3)); } }\n",
            encoding="utf-8",
        )
        cfg = LocalCodeConfig(language="java", sandbox="docker")
        bres = build_sandbox_image(ws, cfg)
        image_name = bres.image_name

        res_ok = run_tests(cfg, ws)
        assert res_ok.passed is True, res_ok.raw_tail

        (tst_dir / "CalcTest.java").write_text(
            "package com.bench;\nimport org.junit.jupiter.api.Test;\nimport static org.junit.jupiter.api.Assertions.*;\n"
            "public class CalcTest { @Test void testFail() { assertEquals(99, Calc.add(2, 3)); } }\n",
            encoding="utf-8",
        )
        res_fail = run_tests(cfg, ws)
        assert res_fail.passed is False
        assert res_fail.category == "test_failure"
        assert res_fail.errors[0].file == "src/test/java/com/bench/CalcTest.java"
    finally:
        if image_name:
            remove_labeled_sandbox_image(image_name)
        safe_rmtree(ws)
