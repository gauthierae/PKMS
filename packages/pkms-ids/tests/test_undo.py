"""U1 to U14: the undo (sprint-14 § H)."""
from __future__ import annotations

import pytest

import pkms_ids
from conftest import index_of, record_lines, snapshot, write


def _stamp_ids(root):
    return {l["path"]: l["id"] for l in record_lines(root) if l.get("op") == "stamp"}


def test_u1_byte_identity(mixed_vault, run):
    before = snapshot(mixed_vault)
    assert run(mixed_vault, "--yes").exit_code == 0
    assert snapshot(mixed_vault) != before
    assert run(mixed_vault, "--undo", "--yes").exit_code == 0
    assert snapshot(mixed_vault) == before
    assert not (mixed_vault / ".pkms-ids.jsonl").exists()
    assert not (mixed_vault / ".pkms-index.json").exists()


def test_u2_index_restored(small_vault, run):
    old = b'{\n    "8f3k2n1p0qra": "c.md"\n}'
    (small_vault / ".pkms-index.json").write_bytes(old)
    run(small_vault, "--yes")
    assert len(index_of(small_vault)) == 3
    result = run(small_vault, "--undo", "--yes")
    assert ".pkms-index.json goes back to its state before the first pkms-ids run" in result.output
    assert "pkms-lint --fix repairs the index" in result.output
    assert (small_vault / ".pkms-index.json").read_bytes() == old


def test_u3_created_block_user_added_a_key(small_vault, run):
    run(small_vault, "--yes")
    path = small_vault / "a.md"
    text = path.read_text(encoding="utf-8")
    path.write_text(text.replace("\n---\n# A", "\ntitle: t\n---\n# A"), encoding="utf-8")
    run(small_vault, "--undo", "--yes")
    assert path.read_text(encoding="utf-8") == "---\ntitle: t\n---\n# A\n"


def test_u4_added_line_block_empty_now(tmp_path, run):
    root = tmp_path / "v"
    path = write(root, "n.md", "---\ntitle: x\n---\nB\n")
    run(root, "--yes")
    path.write_text(path.read_text(encoding="utf-8").replace("title: x\n", ""), encoding="utf-8")
    run(root, "--undo", "--yes")
    assert path.read_text(encoding="utf-8") == "---\n---\nB\n"


def test_u5_line_quoted_and_moved(small_vault, run):
    run(small_vault, "--yes")
    ulid = _stamp_ids(small_vault)["notes/b.md"]
    path = small_vault / "notes/b.md"
    path.write_text(f'---\ntitle: "x: y"\nid: "{ulid}"\n---\nB\n', encoding="utf-8")
    run(small_vault, "--undo", "--yes")
    assert path.read_text(encoding="utf-8") == '---\ntitle: "x: y"\n---\nB\n'


def test_u6_value_changed(small_vault, run):
    run(small_vault, "--yes")
    path = small_vault / "a.md"
    changed = "---\nid: mine\n---\n# A\n"
    path.write_text(changed, encoding="utf-8")
    result = run(small_vault, "--undo", "--yes")
    assert "Not found: 1 ids" in result.output
    assert path.read_text(encoding="utf-8") == changed


def test_u7_moved_note(small_vault, run):
    run(small_vault, "--yes")
    (small_vault / "sub").mkdir()
    (small_vault / "a.md").rename(small_vault / "sub/a2.md")
    run(small_vault, "--undo", "--yes")
    assert (small_vault / "sub/a2.md").read_text(encoding="utf-8") == "# A\n"


def test_u8_copied_note(small_vault, run):
    run(small_vault, "--yes")
    (small_vault / "a-copy.md").write_bytes((small_vault / "a.md").read_bytes())
    run(small_vault, "--undo", "--yes")
    assert (small_vault / "a.md").read_text(encoding="utf-8") == "# A\n"
    assert (small_vault / "a-copy.md").read_text(encoding="utf-8") == "# A\n"


def test_u9_risk_preview(small_vault, run):
    run(small_vault, "--yes")
    ids = _stamp_ids(small_vault)
    a, b = ids["a.md"], ids["notes/b.md"]
    write(small_vault, "links.md", f"[x][{a}] and [y][{b}]\n`[z][{a}]`\n\n[{a}]: a.md\n")
    write(small_vault, ".pkms-relations.jsonl", "{}\n")
    result = run(small_vault, "--undo", "--dry-run")
    assert "3 links in 1 notes use them" in result.output
    assert ".pkms-relations.jsonl exists: its edges use these ids." in result.output
    assert "Will remove the id: line from 2 notes (1 of them lose the frontmatter block" \
        in result.output
    assert "Foreign ids: 1. Never touched." in result.output


def test_u10_idempotent(small_vault, run):
    run(small_vault, "--yes")
    run(small_vault, "--undo", "--yes")
    result = run(small_vault, "--undo", "--yes")
    assert result.exit_code == 0
    assert "Nothing to undo." in result.output


def test_u11_interrupted_undo(mixed_vault, run, monkeypatch):
    before = snapshot(mixed_vault)
    run(mixed_vault, "--yes")
    real = pkms_ids.write_note
    calls = {"n": 0}

    def stop(path, text):
        calls["n"] += 1
        if calls["n"] == 4:
            raise KeyboardInterrupt
        return real(path, text)
    monkeypatch.setattr(pkms_ids, "write_note", stop)
    assert run(mixed_vault, "--undo", "--yes").exit_code == 130
    assert (mixed_vault / ".pkms-ids.jsonl").exists()
    monkeypatch.setattr(pkms_ids, "write_note", real)
    assert run(mixed_vault, "--undo", "--yes").exit_code == 0
    assert snapshot(mixed_vault) == before


def test_u12_undo_dry_run(small_vault, run):
    run(small_vault, "--yes")
    before = snapshot(small_vault)
    result = run(small_vault, "--undo", "--dry-run")
    assert result.exit_code == 0
    assert "Risk: links and tools that use these ids stop working." in result.output
    assert "[dry-run] Wrote nothing." in result.output
    assert snapshot(small_vault) == before


def test_u13_stored_vault_kept(small_vault, run, config_dir):
    run(small_vault, "--remember", "--yes")
    result = run("--undo", "--yes")
    assert result.exit_code == 0, result.output
    assert (config_dir / "vault.json").exists()
    assert result.output.strip().splitlines()[-1].startswith(
        f"The stored vault stays in {config_dir / 'vault.json'}")


def test_u14_id_line_in_another_form(small_vault, run):
    run(small_vault, "--yes")
    ids = _stamp_ids(small_vault)
    a = small_vault / "a.md"
    b = small_vault / "notes/b.md"
    a.write_text(a.read_text(encoding="utf-8").replace(ids["a.md"], ids["a.md"] + " # note"),
                 encoding="utf-8")
    b.write_text(b.read_text(encoding="utf-8").replace("id: ", '"id": '), encoding="utf-8")
    run(small_vault, "--undo", "--yes")
    assert a.read_text(encoding="utf-8") == "# A\n"
    assert b.read_text(encoding="utf-8") == '---\ntitle: "x: y"\n---\nB\n'


@pytest.mark.parametrize("eol", ["\n", "\r\n"])
def test_undo_keeps_line_ends(tmp_path, run, eol):
    root = tmp_path / "v"
    old = f"---{eol}title: x{eol}---{eol}B{eol}".encode()
    path = write(root, "n.md", old)
    created = write(root, "m.md", f"# M{eol}".encode())
    before = snapshot(root)
    run(root, "--yes")
    run(root, "--undo", "--yes")
    assert path.read_bytes() == old
    assert created.read_bytes() == f"# M{eol}".encode()
    assert snapshot(root) == before
