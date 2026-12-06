"""T1 to T10: no terminal and the stored vault (sprint-14 § C, R1, R5)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

import pkms_ids
import pkms_lint
from conftest import snapshot, write

REAL_INTERACTIVE = pkms_ids._interactive


def _stored(config_dir: Path) -> dict:
    return json.loads((config_dir / "vault.json").read_text(encoding="utf-8"))


def test_t1_no_vault_no_terminal_subprocess(tmp_path):
    env = dict(os.environ, PKMS_CONFIG_DIR=str(tmp_path / "cfg"))
    out = subprocess.run([sys.executable, "-c", "import pkms_ids; pkms_ids.app()"],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         env=env, cwd=tmp_path, timeout=10)
    assert out.returncode == 2
    assert "error: no vault given and no vault stored." in out.stderr
    assert "Run `pkms-ids` once in a terminal, or pass the vault path: pkms-ids ~/notes" in out.stderr


def test_t2_write_needs_consent(small_vault, run):
    before = snapshot(small_vault)
    result = run(small_vault)
    assert result.exit_code == 2
    assert ("error: no terminal to ask y/N. Nothing was written. Use --yes to stamp, "
            "or --dry-run to preview.") in result.output
    assert snapshot(small_vault) == before


def test_t3_stdout_piped(small_vault, run, monkeypatch):
    class Fake:
        def __init__(self, tty):
            self.tty = tty

        def isatty(self):
            return self.tty
    monkeypatch.setattr(sys, "stdin", Fake(True))
    monkeypatch.setattr(sys, "stdout", Fake(False))
    assert REAL_INTERACTIVE() is False
    assert pkms_lint._interactive() is False
    monkeypatch.undo()
    monkeypatch.setattr(pkms_ids, "_interactive", lambda: False)
    assert run(small_vault).exit_code == 2


def test_t4_first_run_on_a_terminal(small_vault, run, terminal, config_dir):
    result = run(input=f"{small_vault}\ny\n")
    assert "No vault is stored yet. Type the path of your notes folder:" in result.output
    assert f"Vault stored in {config_dir / 'vault.json'} (pkms-ids and pkms-lint use it)." \
        in result.output
    assert _stored(config_dir) == {"schema": 1, "vault": str(small_vault.resolve())}
    assert result.exit_code == 0, result.output


def test_t5_explicit_vault_wins(tmp_path, run, config_dir):
    a = tmp_path / "A"
    write(a, "a.md", "# A\n")
    b = tmp_path / "B"
    write(b, "b.md", "# B\n")
    pkms_lint.write_stored_vault(a)
    run(b, "--yes")
    assert (a / "a.md").read_bytes() == b"# A\n"
    assert (b / "b.md").read_text(encoding="utf-8").startswith("---\nid: ")
    assert _stored(config_dir)["vault"] == str(a.resolve())


def test_t6_remember(small_vault, run, config_dir):
    run(small_vault, "--remember", "--dry-run")
    assert _stored(config_dir)["vault"] == str(small_vault.resolve())


def test_t7_stored_vault_gone_terminal(tmp_path, small_vault, run, terminal, config_dir):
    pkms_lint.write_stored_vault(tmp_path / "gone")
    result = run(input=f"{small_vault}\nn\n")
    assert f"The stored vault {tmp_path / 'gone'} does not exist." in result.output
    assert _stored(config_dir)["vault"] == str(small_vault.resolve())


def test_t7_stored_vault_gone_no_terminal(tmp_path, run):
    pkms_lint.write_stored_vault(tmp_path / "gone")
    result = run()
    assert result.exit_code == 2
    assert str(tmp_path / "gone") in result.output


@pytest.mark.parametrize("content", [
    "not json", '{"schema": 2, "vault": "/x"}', '{"schema": 1, "vault": 5}',
])
def test_t8_vault_json_bad(run, config_dir, content):
    config_dir.mkdir()
    (config_dir / "vault.json").write_text(content, encoding="utf-8")
    result = run()
    assert result.exit_code == 2
    assert "vault.json does not parse" in result.output
    assert "Fix or delete this file." in result.output
    assert (config_dir / "vault.json").read_text(encoding="utf-8") == content


@pytest.mark.parametrize("answers", ["nowhere1\nnowhere2\nnowhere3\n", "\n", "", "HOME\n"])
def test_t9_wrong_answers(tmp_path, run, terminal, config_dir, monkeypatch, answers):
    home = tmp_path / "home"
    home.mkdir()
    monkeypatch.setattr(Path, "home", lambda: home)
    monkeypatch.chdir(tmp_path)
    answers = answers.replace("HOME", str(home))
    result = run(input=answers)
    assert result.exit_code == 2
    assert isinstance(result.exception, SystemExit)
    assert "Traceback" not in result.output
    assert not (config_dir / "vault.json").exists()


def test_t10_ctrl_c_at_the_prompt(tmp_path, run, terminal, config_dir, monkeypatch):
    def interrupt(prompt=""):
        raise KeyboardInterrupt
    monkeypatch.setattr("builtins.input", interrupt)
    result = run()
    assert result.exit_code == 130
    assert "Traceback" not in result.output
    assert not (config_dir / "vault.json").exists()
