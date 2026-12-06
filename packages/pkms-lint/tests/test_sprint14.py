"""L1 to L22: pkms-lint 0.5.0 (sprint-14 § B, § C, § J)."""
from __future__ import annotations

import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pkms_lint
from pkms_lint import app

A = "01HZY0PMKQ7X4N8V2R6TBWJ3CD"
B = "01HZY0PMKQ7X4N8V2R6TBWJ3CE"


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "config"
    monkeypatch.setenv("PKMS_CONFIG_DIR", str(folder))
    monkeypatch.setattr(pkms_lint, "_interactive", lambda: False)
    return folder


def lint(*args):
    return CliRunner().invoke(app, [str(a) for a in args])


def _write(root: Path, rel: str, text: str | bytes) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(text.encode("utf-8") if isinstance(text, str) else text)
    return p


@pytest.fixture
def drift_vault(tmp_path: Path) -> Path:
    """b.md moved to sub/b.md; the index still names b.md. A link to it is correct."""
    root = tmp_path / "drift"
    _write(root, "a.md", f"---\nid: {A}\n---\nSee [b][{B}].\n\n[{B}]: sub/b.md\n")
    _write(root, "sub/b.md", f"---\nid: {B}\n---\nB\n")
    _write(root, ".pkms-index.json", json.dumps({A: "a.md", B: "b.md"}, indent=2) + "\n")
    return root


def test_l1_version():
    assert lint("--version").stdout.strip() == "pkms-lint 0.5.0"


def test_l2_stored_vault(tmp_path):
    root = _write(tmp_path / "v", "n.md", "[[x]]\n").parent
    pkms_lint.write_stored_vault(root)
    result = lint()
    assert f"pkms-lint 0.5.0 — 1 files — vault: stored — index:" in result.output


def test_l3_nothing_stored_no_terminal_subprocess(tmp_path):
    env = {"PKMS_CONFIG_DIR": str(tmp_path / "cfg"), "PATH": "/usr/bin:/bin",
           "PYTHONPATH": ":".join(sys.path)}
    out = subprocess.run([sys.executable, "-c", "import pkms_lint; pkms_lint.app()"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         env=env, timeout=10)
    assert out.returncode == 2
    assert "no vault given and no vault stored" in out.stderr
    assert "Run `pkms-lint` once in a terminal" in out.stderr


def test_l4_json_never_prompts(monkeypatch):
    monkeypatch.setattr(pkms_lint, "_interactive", lambda: True)

    def no_prompt(prompt=""):
        raise AssertionError("prompted")
    monkeypatch.setattr("builtins.input", no_prompt)
    assert lint("--json").exit_code == 2


def test_l5_vault_given(tmp_path, config_dir):
    root = _write(tmp_path / "v", "n.md", "x\n").parent
    result = lint(root)
    assert result.output.splitlines()[0] == (
        "pkms-lint 0.5.0 — 1 files — index: built by scan (no .pkms-index.json)")
    assert not (config_dir / "vault.json").exists()


def test_l6_library_contract():
    sig = inspect.signature
    assert list(sig(pkms_lint.discover_files).parameters) == ["vault"]
    assert list(sig(pkms_lint.frontmatter_block).parameters) == ["text"]
    assert list(sig(pkms_lint.note_id_spans).parameters) == ["block"]
    assert list(sig(pkms_lint.note_ids).parameters) == ["block"]
    assert list(sig(pkms_lint.strip_non_parseable).parameters) == ["text"]
    assert list(sig(pkms_lint.stored_vault_file).parameters) == []
    assert list(sig(pkms_lint.read_stored_vault).parameters) == []
    assert list(sig(pkms_lint.write_stored_vault).parameters) == ["vault"]
    params = sig(pkms_lint.resolve_vault).parameters
    assert list(params) == ["arg", "tool", "may_prompt", "refuse"]
    assert params["refuse"].default is None
    assert params["tool"].kind is inspect.Parameter.KEYWORD_ONLY
    assert pkms_lint.INLINE_REF.pattern and pkms_lint.DEFINITION.pattern
    assert pkms_lint.note_id_spans("id: X\ntitle: y\n") == [(0, 6, "X")]


def test_l7_crlf_frontmatter(tmp_path):
    root = _write(tmp_path / "v", "n.md", f"---\r\nid: {A}\r\n---\r\nBody\r\n").parent
    result = lint(root)
    assert "no frontmatter block" not in result.output
    assert "no id: field" not in result.output


def test_l8_block_closes_at_end_of_file(tmp_path):
    root = _write(tmp_path / "v", "n.md", "---\nid: X\n---").parent
    result = lint(root, "--json")
    doc = json.loads(result.stdout)
    assert doc["notes_without_frontmatter"] == 0 and doc["notes_without_id"] == 0


def test_l9_drift_moved_note(drift_vault):
    result = lint(drift_vault, "--json")
    assert result.exit_code == 1
    finding = json.loads(result.stdout)["findings"][0]
    assert finding["failure"] == "MANIFEST_DRIFT"
    assert finding["new_path"] == "sub/b.md" and finding["old_path"] == "b.md"


def test_l10_drift_no_file(tmp_path):
    root = tmp_path / "v"
    _write(root, "a.md", f"---\nid: {A}\n---\n[x][{B}]\n")
    _write(root, ".pkms-index.json", json.dumps({A: "a.md", B: "gone.md"}))
    doc = json.loads(lint(root, "--json").stdout)
    drift = [f for f in doc["findings"] if f["failure"] == "MANIFEST_DRIFT"]
    assert drift[0]["new_path"] is None and drift[0]["file"] == "gone.md"
    assert any(f["failure"] == "UNKNOWN_ID" and f["key"] == B for f in doc["findings"])


def test_l11_the_backlog_case(drift_vault):
    before = (drift_vault / "a.md").read_bytes()
    doc = json.loads(lint(drift_vault, "--json").stdout)
    assert not [f for f in doc["findings"] if f["failure"] == "STALE_PATH"]
    lint(drift_vault, "--fix")
    assert (drift_vault / "a.md").read_bytes() == before


def test_l12_fix_repairs_the_manifest(drift_vault):
    index = json.loads((drift_vault / ".pkms-index.json").read_text())
    index["01HZY0PMKQ7X4N8V2R6TBWJ3CF"] = "dead.md"
    (drift_vault / ".pkms-index.json").write_text(json.dumps(index))
    doc = json.loads(lint(drift_vault, "--fix", "--json").stdout)
    assert all(f["fixed"] for f in doc["findings"] if f["failure"] == "MANIFEST_DRIFT")
    raw = (drift_vault / ".pkms-index.json").read_text(encoding="utf-8")
    assert json.loads(raw) == {A: "a.md", B: "sub/b.md"}
    assert raw.endswith("\n") and raw.startswith("{\n  ")


def test_l12_summary_counts_drift_fixes(drift_vault):
    """QA m1: 2 drift fixes and 1 UNKNOWN_ID give "(2 fixed, 1 skipped)", never a negative."""
    dead = "01HZY0PMKQ7X4N8V2R6TBWJ3CF"
    index = json.loads((drift_vault / ".pkms-index.json").read_text())
    index[dead] = "dead.md"
    (drift_vault / ".pkms-index.json").write_text(json.dumps(index))
    _write(drift_vault, "c.md", f"See [d][{dead}].\n")
    result = lint(drift_vault, "--fix")
    assert "2 MANIFEST_DRIFT  (2 fixed, 1 skipped)" in result.output


def test_l13_fix_dry_run(drift_vault):
    before = (drift_vault / ".pkms-index.json").read_bytes()
    lint(drift_vault, "--fix", "--dry-run")
    assert (drift_vault / ".pkms-index.json").read_bytes() == before


def test_posix_backslash_index_entry_is_drift(drift_vault):
    """An index path with a Windows separator is drift. --fix stores the POSIX path."""
    index = {A: "a.md", B: "sub\\b.md"}
    (drift_vault / ".pkms-index.json").write_text(json.dumps(index), encoding="utf-8")
    doc = json.loads(lint(drift_vault, "--json").stdout)
    drift = [f for f in doc["findings"] if f["failure"] == "MANIFEST_DRIFT"]
    assert [(f["old_path"], f["new_path"]) for f in drift] == [("sub\\b.md", "sub/b.md")]
    assert not [f for f in doc["findings"] if f["failure"] == "STALE_PATH"]
    lint(drift_vault, "--fix")
    raw = (drift_vault / ".pkms-index.json").read_text(encoding="utf-8")
    assert json.loads(raw) == {A: "a.md", B: "sub/b.md"}


def test_posix_fix_writes_posix_link_path(tmp_path):
    """A repaired link path uses "/" (CI run 45822041135)."""
    root = tmp_path / "v"
    _write(root, "x/a.md", f"---\nid: {A}\n---\nSee [b][{B}].\n\n[{B}]: b.md\n")
    _write(root, "sub/deep/b.md", f"---\nid: {B}\n---\nB\n")
    lint(root, "--fix")
    text = (root / "x/a.md").read_text(encoding="utf-8")
    assert f"[{B}]: ../sub/deep/b.md" in text
    assert "\\" not in text


def test_l14_scan_source_never_drifts(tmp_path):
    root = _write(tmp_path / "v", "a.md", f"---\nid: {A}\n---\n").parent
    doc = json.loads(lint(root, "--json").stdout)
    assert doc["manifest_source"] == "scan" and doc["counts"]["MANIFEST_DRIFT"] == 0


def test_l15_json(drift_vault):
    doc = json.loads(lint(drift_vault, "--json").stdout)
    assert doc["schema"] == 1
    assert "MANIFEST_DRIFT" in doc["counts"]
    assert sum(doc["counts"].values()) == len(doc["findings"])
    finding = doc["findings"][0]
    assert finding["kind"] == "manifest" and len(finding) == 11


def test_l16_clean_index(tmp_path):
    root = tmp_path / "v"
    _write(root, "a.md", f"---\nid: {A}\n---\nA\n")
    _write(root, ".pkms-index.json", json.dumps({A: "a.md"}))
    result = lint(root)
    assert result.exit_code == 0
    assert "MANIFEST_DRIFT" not in result.output
    assert json.loads(lint(root, "--json").stdout)["counts"]["MANIFEST_DRIFT"] == 0


def test_l17_bom_note(tmp_path):
    root = tmp_path / "v"
    _write(root, "a.md", "\ufeff---\nid: " + A + "\n---\n# A\n")
    _write(root, ".pkms-index.json", json.dumps({A: "a.md"}))
    result = lint(root)
    assert result.exit_code == 0 and "MANIFEST_DRIFT" not in result.output


@pytest.mark.parametrize("excluded", [".trash/a.md", "logseq/bak/a.md"])
def test_l18_excluded_folder(tmp_path, excluded):
    root = tmp_path / "v"
    _write(root, excluded, f"---\nid: {A}\n---\n")
    _write(root, ".pkms-index.json", json.dumps({A: excluded}))
    doc = json.loads(lint(root, "--json").stdout)
    assert doc["findings"][0]["failure"] == "MANIFEST_DRIFT"
    assert doc["findings"][0]["new_path"] is None


def test_l19_id_values_as_text(tmp_path):
    root = tmp_path / "v"
    lines = {"a.md": "id: 0123", "b.md": "id: 12:30", "c.md": "id: yes", "d.md": "id: my note",
             "e.md": '"id": X', "f.md": "id: 'q'", "g.md": 'id: "abc" # note',
             "h.md": 'id: "a # b"'}
    keys = ["0123", "12:30", "yes", "my note", "X", "q", "abc", "a # b"]
    for (rel, line) in lines.items():
        _write(root, rel, f"---\n{line}\n---\n")
    _write(root, ".pkms-index.json", json.dumps(dict(zip(keys, lines))))
    result = lint(root)
    assert "MANIFEST_DRIFT" not in result.output and result.exit_code == 0


def test_l20_fix_and_a_linked_index(tmp_path):
    root = tmp_path / "v"
    _write(root, "a.md", f"---\nid: {A}\n---\n")
    target = _write(tmp_path, "elsewhere.json", json.dumps({A: "old.md"}))
    (root / ".pkms-index.json").symlink_to(target)
    result = lint(root, "--fix")
    assert result.exit_code == 2
    assert target.read_text() == json.dumps({A: "old.md"})


@pytest.mark.parametrize("index", ['{"schema": 1, "notes": {"x": "a.md"}}', '{"k": 5}'])
@pytest.mark.parametrize("fix", [False, True])
def test_l21_unknown_index_format(tmp_path, index, fix):
    root = tmp_path / "v"
    _write(root, "a.md", "x\n")
    _write(root, ".pkms-index.json", index)
    result = lint(root, *(["--fix"] if fix else []))
    assert result.exit_code == 2
    assert "has an unknown index format. Update pkms-lint." in result.output
    assert result.exception is None or isinstance(result.exception, SystemExit)
    assert (root / ".pkms-index.json").read_text() == index


def test_l22_empty_block():
    assert pkms_lint.frontmatter_block("---\n---\n") == (4, 4)
    assert pkms_lint.strip_non_parseable("---\n---\nbody\n") == " " * 8 + "body\n"


def test_l22_empty_block_counts_as_a_block(tmp_path):
    root = _write(tmp_path / "v", "n.md", "---\n---\nbody\n").parent
    doc = json.loads(lint(root, "--json").stdout)
    assert doc["notes_without_frontmatter"] == 0 and doc["notes_without_id"] == 1


def test_block_rule_cases():
    fb = pkms_lint.frontmatter_block
    assert fb("---\n\n---\n") is not None
    assert fb("\ufeff---\r\nid: X\r\n---\r\n") is not None
    assert fb("---  \nid: X\n---\t\n") is not None
    assert fb("---\nid: X\n") is None
    assert fb("\n---\nid: X\n---\n") is None


def test_t_stored_vault_bad_shape_exits_2(tmp_path, config_dir):
    config_dir.mkdir()
    (config_dir / "vault.json").write_text('{"schema": 2, "vault": "/x"}')
    result = lint()
    assert result.exit_code == 2 and "Fix or delete this file." in result.output
