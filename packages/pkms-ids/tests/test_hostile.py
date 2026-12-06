"""H1 to H17: hostile titles, the serializer guard, links and names (sprint-14 § N)."""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from typer.testing import CliRunner

import pkms_ids
import pkms_lint
from conftest import record_lines, snapshot, write

HOSTILE = [
    'title: "He said \\"hi\\": #1"',
    "title: '[x] task: done'",
    'title: "a # not a comment"',
    'title: "path\\\\to\\\\file"',
    'title: "été — 日本語"',
]


@pytest.mark.parametrize("line", HOSTILE)
def test_h1_to_h5_hostile_valid_titles(tmp_path, run, line):
    old = f"---\n{line}\ntype: note\n---\nBody.\n".encode("utf-8")
    path = write(tmp_path / "v", "n.md", old)
    assert run(tmp_path / "v", "--yes").exit_code == 0
    new = path.read_bytes()
    first = old.index(b"\n") + 1
    id_line = new[first:new.index(b"\n", first) + 1]
    assert new == old[:first] + id_line + old[first:]
    ulid = id_line.decode()[4:-1]
    old_map = yaml.safe_load(old.decode().split("---\n")[1])
    new_text = new.decode()
    span = pkms_ids.frontmatter_block(new_text)
    assert yaml.safe_load(new_text[span[0]:span[1]]) == {**old_map, "id": ulid}


@pytest.mark.parametrize("line", ["title: a: b", "title: [unclosed"])
def test_h6_h7_invalid_titles_never_change(tmp_path, run, line):
    old = f"---\n{line}\n---\nBody.\n".encode()
    path = write(tmp_path / "v", "n.md", old)
    for _ in range(2):
        result = run(tmp_path / "v", "--yes")
        assert "! n.md: " in result.output
        assert path.read_bytes() == old
    assert b"id:" not in path.read_bytes()


def _guard_vault(root: Path) -> None:
    for name in "abcd":
        write(root, f"{name}.md", f"# {name}\n")


def test_h8_serializer_guard_stops_before_any_write(tmp_path, run, monkeypatch):
    root = tmp_path / "v"
    _guard_vault(root)
    values = iter(["01JD3Q5V8M2K7N4P6R9S0T1W2A", "01JD3Q5V8M2K7N4P6R9S0T1W2B", "yes",
                   "01JD3Q5V8M2K7N4P6R9S0T1W2D"])
    monkeypatch.setattr(pkms_ids, "new_ulid", lambda: next(values))
    before = snapshot(root)
    result = run(root, "--yes")
    assert result.exit_code == 2
    assert "unexpected line for id yes. Stopped. Nothing was written." in result.output
    assert snapshot(root) == before
    assert not (root / ".pkms-ids.jsonl").exists()


def test_h8_guard_holds_under_python_O(tmp_path):
    root = tmp_path / "v"
    _guard_vault(root)
    before = snapshot(root)
    script = (
        "import itertools, pkms_ids, sys\n"
        "from typer.testing import CliRunner\n"
        "v = iter(['01JD3Q5V8M2K7N4P6R9S0T1W2A', '01JD3Q5V8M2K7N4P6R9S0T1W2B', 'yes', 'x'])\n"
        "pkms_ids.new_ulid = lambda: next(v)\n"
        f"r = CliRunner().invoke(pkms_ids.app, [{str(root)!r}, '--yes'])\n"
        "print(r.exit_code)\n"
    )
    env = dict(os.environ, PKMS_CONFIG_DIR=str(tmp_path / "cfg"))
    out = subprocess.run([sys.executable, "-O", "-c", script], capture_output=True,
                         text=True, env=env, timeout=60)
    assert out.stdout.strip().splitlines()[-1] == "2", out.stderr
    assert snapshot(root) == before


@pytest.mark.parametrize("broken", [False, True])
@pytest.mark.parametrize("undo", [False, True])
def test_h9_record_is_a_link(tmp_path, run, broken, undo):
    root = tmp_path / "v"
    write(root, "a.md", "# A\n")
    target = tmp_path / "bash_aliases"
    if not broken:
        target.write_text("alias ll='ls -l'\n", encoding="utf-8")
    (root / ".pkms-ids.jsonl").symlink_to(target)
    result = run(root, "--yes", *(["--undo"] if undo else []))
    assert result.exit_code == 2
    assert "is a symbolic link (or not a regular file)" in result.output
    if broken:
        assert not target.exists()
    else:
        assert target.read_text(encoding="utf-8") == "alias ll='ls -l'\n"
    assert (root / "a.md").read_bytes() == b"# A\n"


@pytest.mark.parametrize("tool", ["stamp", "undo", "lint-fix"])
def test_h10_index_is_a_link(tmp_path, run, tool):
    root = tmp_path / "v"
    write(root, "a.md", "---\nid: 01JD3Q5V8M2K7N4P6R9S0T1W2X\n---\n# A\n")
    target = tmp_path / "elsewhere.json"
    target.write_text('{"01JD3Q5V8M2K7N4P6R9S0T1W2X": "gone.md"}\n', encoding="utf-8")
    (root / ".pkms-index.json").symlink_to(target)
    if tool == "lint-fix":
        result = CliRunner().invoke(pkms_lint.app, [str(root), "--fix"])
    else:
        result = run(root, "--yes", *(["--undo"] if tool == "undo" else []))
    assert result.exit_code == 2
    assert target.read_text(encoding="utf-8") == '{"01JD3Q5V8M2K7N4P6R9S0T1W2X": "gone.md"}\n'


def test_h11_temp_name_held_by_a_link(tmp_path, run, monkeypatch):
    root = tmp_path / "v"
    write(root, "a.md", "# A\n")
    target = tmp_path / "victim.txt"
    target.write_text("keep\n", encoding="utf-8")
    (root / ".pkms-ids-aaaaaaaaaaaaaaaa.tmp").symlink_to(target)
    names = iter(["aaaaaaaaaaaaaaaa"] + [f"{i:016x}" for i in range(1, 50)])
    monkeypatch.setattr(pkms_ids.secrets, "token_hex", lambda n: next(names))
    assert run(root, "--yes").exit_code == 0
    assert target.read_text(encoding="utf-8") == "keep\n"
    assert (root / "a.md").read_text(encoding="utf-8").startswith("---\nid: ")


def test_h12_shell_name(tmp_path, run, monkeypatch):
    root = tmp_path / "v"
    write(root, "$(touch x).md", "# A\n")
    monkeypatch.chdir(tmp_path)
    assert run(root, "--yes").exit_code == 0
    assert (root / "$(touch x).md").read_text(encoding="utf-8").startswith("---\nid: ")
    assert record_lines(root)[1]["path"] == "$(touch x).md"
    assert not (tmp_path / "x").exists() and not (root / "x").exists()


@pytest.mark.parametrize("block", ["{title: x}", "  title: x\n  tags: y"])
def test_h13_h14_splice_check(tmp_path, run, block):
    old = f"---\n{block}\n---\nBody.\n".encode()
    path = write(tmp_path / "v", "n.md", old)
    result = run(tmp_path / "v", "--yes")
    assert "the block cannot take an id line (flow mapping or indented keys)" in result.output
    assert path.read_bytes() == old
    assert json.loads((tmp_path / "v/.pkms-index.json").read_text()) == {}


@pytest.mark.parametrize("block", ["? id\n: X", "{id: X}"])
def test_h15_id_not_on_a_top_level_line(tmp_path, run, block):
    old = f"---\n{block}\n---\nBody.\n".encode()
    path = write(tmp_path / "v", "n.md", old)
    result = run(tmp_path / "v", "--yes")
    assert "id key not on a top-level line" in result.output
    assert path.read_bytes() == old


def test_h16_id_line_inside_a_quoted_value(tmp_path, run):
    old = b'---\nnote: "a\nid: X\nb"\n---\nBody.\n'
    path = write(tmp_path / "v", "n.md", old)
    result = run(tmp_path / "v", "--yes")
    assert "id key not on a top-level line" in result.output
    assert path.read_bytes() == old
    assert "X" not in json.loads((tmp_path / "v/.pkms-index.json").read_text())


@pytest.mark.skipif(sys.platform == "win32", reason="Windows refuses control characters in a file name")
def test_h17_control_characters_escaped(tmp_path, run):
    root = tmp_path / "v"
    name = "a\x1b]0;pwned\x07.md"
    write(root, name, "# A\n")
    result = run(root, "--yes", "--verbose")
    assert result.exit_code == 0
    assert "\x1b" not in result.output and "\x07" not in result.output
    assert "a\\x1b]0;pwned\\x07.md" in result.output
    assert record_lines(root)[1]["path"] == name
