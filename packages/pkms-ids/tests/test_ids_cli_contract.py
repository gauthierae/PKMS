"""I1 to I3 and the package guards (sprint-14 § A, § D)."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pkms_lint

import pkms_ids
from conftest import EXCLUDED, snapshot

PACKAGE = Path(pkms_ids.__file__).parent


def test_i1_version(run):
    result = run("--version")
    assert result.exit_code == 0
    assert result.stdout.strip() == "pkms-ids 0.1.0"


def test_version_matches_pyproject():
    assert 'version = "0.1.0"' in (PACKAGE / "pyproject.toml").read_text(encoding="utf-8")


def test_i2_source_never_imports_pkms():
    for line in (PACKAGE / "pkms_ids.py").read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        assert stripped != "import pkms"
        assert not stripped.startswith(("import pkms ", "from pkms ", "from pkms.", "import pkms."))


def test_i2_importing_pkms_ids_never_pulls_in_pkms():
    result = subprocess.run(
        [sys.executable, "-c", "import pkms_ids, sys; print('pkms' in sys.modules)"],
        capture_output=True, text=True, check=True,
    )
    assert result.stdout.strip() == "False"


def test_pkms_lint_never_imports_pkms_ids():
    source = Path(pkms_lint.__file__).read_text(encoding="utf-8")
    assert "pkms_ids" not in source


def test_dependencies_are_the_spec_list():
    text = (PACKAGE / "pyproject.toml").read_text(encoding="utf-8")
    for dep in ('"pkms-lint>=0.5,<0.6"', '"typer>=0.12"', '"PyYAML>=6.0"', '"python-ulid>=2.0"'):
        assert dep in text
    assert "python-frontmatter" not in text
    assert 'requires-python = ">=3.11"' in text


def test_licence_is_mit():
    assert (PACKAGE / "LICENSE").read_text(encoding="utf-8").startswith("MIT License")


def test_no_init_in_tests():
    assert not (PACKAGE / "tests" / "__init__.py").exists()


def test_i3_file_rule_is_the_pkms_lint_one(mixed_vault, run):
    assert pkms_ids.discover_files is pkms_lint.discover_files
    before = snapshot(mixed_vault)
    assert run(mixed_vault, "--yes").exit_code == 0
    after = snapshot(mixed_vault)
    for rel in EXCLUDED:
        assert after[rel] == before[rel]
    assert after["bak/real.md"] != before["bak/real.md"]
    assert (mixed_vault / "bak/real.md").read_text(encoding="utf-8").startswith("---\nid: ")
