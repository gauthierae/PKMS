"""I4 to I29: the stamp run (sprint-14 § D, § E, § F)."""
from __future__ import annotations

import json
import os
import re
import stat
import sys
from pathlib import Path

import pytest
import yaml

import pkms_ids
from conftest import IN_INDEX, MIXED, index_of, record_lines, snapshot, write

ULID = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")


def _id_after_open(path: Path) -> str:
    lines = path.read_bytes().decode("utf-8").lstrip("\ufeff").splitlines()
    assert lines[0] == "---"
    assert lines[1].startswith("id: ")
    return lines[1][4:]


# --- I4: each row of § E.2 -------------------------------------------------------

@pytest.mark.parametrize("rel", sorted(MIXED))
def test_i4_each_row(mixed_vault, run, rel):
    data, kind = MIXED[rel]
    plan = pkms_ids.plan_stamp(mixed_vault)
    classes = {n.rel: n.kind for n in plan.notes}
    assert classes[rel] == kind
    assert run(mixed_vault, "--yes").exit_code == 0
    after = (mixed_vault / rel).read_bytes()
    assert (after != data) == (kind in ("added", "created"))
    in_index = rel in index_of(mixed_vault).values()
    # dup2.md shares its id with dup1.md: the first file keeps the entry.
    assert in_index == (kind in IN_INDEX and rel != "dup2.md")


def test_i4_symlink_is_skipped(mixed_vault, run):
    plan = pkms_ids.plan_stamp(mixed_vault)
    assert {n.rel: n.kind for n in plan.notes}["link.md"] == "link"
    target = mixed_vault.parent / "outside.md"
    before = target.read_bytes()
    run(mixed_vault, "--yes")
    assert target.read_bytes() == before
    assert "link.md" not in index_of(mixed_vault).values()


def test_i4_empty_block_gets_one_block(tmp_path, run):
    write(tmp_path / "v", "e.md", "---\n---\n")
    assert run(tmp_path / "v", "--yes").exit_code == 0
    text = (tmp_path / "v/e.md").read_text(encoding="utf-8")
    assert re.fullmatch(r"---\nid: [0-9A-Z]{26}\n---\n", text)


# --- I5 to I11: the write rules ------------------------------------------------

def test_i5_added_splice(tmp_path, run):
    old = b"---\ntitle: x\ntags: [a, b]\n---\n\nBody.\n"
    path = write(tmp_path / "v", "n.md", old)
    run(tmp_path / "v", "--yes")
    new = path.read_bytes()
    first = old.index(b"\n") + 1
    ulid = _id_after_open(path)
    assert new == old[:first] + f"id: {ulid}\n".encode() + old[first:]


def test_i6_created_block(tmp_path, run):
    old = b"# Title\n\n---\n\nAfter a rule.\n"
    path = write(tmp_path / "v", "n.md", old)
    run(tmp_path / "v", "--yes")
    ulid = _id_after_open(path)
    assert path.read_bytes() == f"---\nid: {ulid}\n---\n".encode() + old


@pytest.mark.parametrize("old", [
    b"---\r\ntitle: c\r\n---\r\nbody\r\n",
    b"# crlf\r\nline\r\n",
])
def test_i7_crlf_kept(tmp_path, run, old):
    path = write(tmp_path / "v", "n.md", old)
    run(tmp_path / "v", "--yes")
    new = path.read_bytes()
    assert new.count(b"\n") == new.count(b"\r\n")
    assert new.endswith(old) or old.split(b"\r\n", 1)[1] in new


def test_i8_bom_kept(tmp_path, run):
    old = "\ufeff---\ntitle: b\n---\nbody\n".encode("utf-8")
    path = write(tmp_path / "v", "n.md", old)
    run(tmp_path / "v", "--yes")
    new = path.read_bytes()
    assert new.startswith("\ufeff---\nid: ".encode("utf-8"))
    created = write(tmp_path / "w", "m.md", "\ufeff# no block\n")
    run(tmp_path / "w", "--yes")
    assert created.read_bytes().startswith("\ufeff---\nid: ".encode("utf-8"))
    assert created.read_bytes().endswith("\ufeff# no block\n".encode("utf-8")[3:])


@pytest.mark.parametrize("old", [b"", b"no final line end"])
def test_i9_empty_or_no_final_line_end(tmp_path, run, old):
    path = write(tmp_path / "v", "n.md", old)
    run(tmp_path / "v", "--yes")
    new = path.read_bytes()
    ulid = _id_after_open(path)
    assert new == f"---\nid: {ulid}\n---\n".encode() + old
    span = pkms_ids.frontmatter_block(new.decode())
    assert yaml.safe_load(new.decode()[span[0]:span[1]]) == {"id": ulid}


@pytest.mark.skipif(sys.platform == "win32", reason="Windows keeps no POSIX mode bits")
def test_i10_mode_kept(tmp_path, run):
    path = write(tmp_path / "v", "n.md", "# A\n")
    os.chmod(path, 0o640)
    before = path.stat()
    run(tmp_path / "v", "--yes")
    after = path.stat()
    assert stat.S_IMODE(after.st_mode) == 0o640
    assert after.st_size > before.st_size


def test_i10_mtime_kept(tmp_path, run):
    path = write(tmp_path / "v", "n.md", "# A\n")
    os.utime(path, ns=(1_600_000_000_000_000_000, 1_600_000_000_000_000_000))
    before = path.stat()
    run(tmp_path / "v", "--yes")
    after = path.stat()
    assert after.st_mtime_ns == before.st_mtime_ns
    assert after.st_size > before.st_size


def test_i11_no_temp_file_remains(mixed_vault, run):
    run(mixed_vault, "--yes")
    assert not [p for p in mixed_vault.rglob("*") if p.name.endswith(".tmp")]


def test_i11_failed_replace_leaves_note_unchanged(tmp_path, run, monkeypatch):
    path = write(tmp_path / "v", "n.md", "# A\n")

    real = os.replace

    def boom(src, dst):
        if str(dst).endswith("n.md"):
            raise OSError("forced failure")
        return real(src, dst)
    monkeypatch.setattr(pkms_ids.os, "replace", boom)
    result = run(tmp_path / "v", "--yes")
    assert path.read_bytes() == b"# A\n"
    assert "could not write: forced failure" in result.output
    assert not [p for p in (tmp_path / "v").iterdir() if p.name.endswith(".tmp")]


# --- I12 to I23: the run and its output ---------------------------------------

def test_i12_second_run_writes_nothing(small_vault, run):
    run(small_vault, "--yes")
    index_time = (small_vault / ".pkms-index.json").stat().st_mtime_ns
    before = snapshot(small_vault)
    result = run(small_vault)              # no --yes, no terminal: asks nothing
    assert result.exit_code == 0, result.output
    assert "[y/N]" not in result.output
    assert "Stamped: 0" in result.output
    assert snapshot(small_vault) == before
    assert (small_vault / ".pkms-index.json").stat().st_mtime_ns == index_time


def test_i13_index_format(mixed_vault, run):
    run(mixed_vault, "--yes")
    raw = (mixed_vault / ".pkms-index.json").read_text(encoding="utf-8")
    index = json.loads(raw)
    assert list(index.values()) == sorted(index.values())
    assert raw == json.dumps(index, indent=2, ensure_ascii=False) + "\n"
    assert index["8f3k2n1p0qra"] == "foreign1.md"
    assert "logseq-page.md" not in index.values()
    assert "badyaml.md" not in index.values()


def test_i14_index_delta(small_vault, run):
    first = run(small_vault, "--yes")
    assert "Index: 3 entries (+3)" in first.output
    (small_vault / "a.md").unlink()
    second = run(small_vault, "--yes")
    assert "Index: 2 entries (-1)" in second.output


def test_i15_summary_line_is_the_private_format(small_vault, run):
    result = run(small_vault, "--yes")
    assert "Stamped: 2 · Kept: 1 · Index: 3 entries (+3)" in result.output


def test_i16_unparsable_list(mixed_vault, run):
    result = run(mixed_vault, "--yes")
    assert "Not changed:" in result.output
    for rel in ("badyaml.md", "list.md", "twoids.md", "emptyid.md", "listid.md",
                "mismatch.md", "late.md", "cronly.md", "latin1.md"):
        assert f"! {rel}: " in result.output
    assert "more than one id key" in result.output
    assert "Fix: correct the line named above" in result.output


def test_i17_d_ids_001_exit_codes(mixed_vault, run):
    assert run(mixed_vault, "--yes").exit_code == 0
    assert (mixed_vault / "noid.md").read_text(encoding="utf-8").startswith("---\nid: ")


def test_i17_strict_exits_one_and_still_stamps(mixed_vault, run):
    assert run(mixed_vault, "--yes", "--strict").exit_code == 1
    assert (mixed_vault / "noid.md").read_text(encoding="utf-8").startswith("---\nid: ")


def test_i18_strict_on_dry_run(mixed_vault, run):
    before = snapshot(mixed_vault)
    assert run(mixed_vault, "--dry-run", "--strict").exit_code == 1
    assert snapshot(mixed_vault) == before


def test_i19_dry_run(mixed_vault, run):
    before = snapshot(mixed_vault)
    result = run(mixed_vault, "--dry-run")
    assert result.exit_code == 0
    assert "[dry-run] Wrote nothing." in result.output
    assert "+ " in result.output and "~ 8f3k2n1p0qra  foreign1.md" in result.output
    assert snapshot(mixed_vault) == before
    assert not (mixed_vault / ".pkms-ids.jsonl").exists()
    assert not (mixed_vault / ".pkms-index.json").exists()


def test_i20_answer_n(small_vault, run, terminal):
    before = snapshot(small_vault)
    result = run(small_vault, input="n\n")
    assert "Add an id to 2 notes? [y/N]:" in result.output
    assert "Cancelled. Nothing was written in the vault." in result.output
    assert result.exit_code == 0
    assert snapshot(small_vault) == before


def test_i21_answer_y(small_vault, run, terminal):
    result = run(small_vault, input="y\n")
    assert result.exit_code == 0, result.output
    assert (small_vault / ".pkms-ids.jsonl").exists()
    assert (small_vault / ".pkms-index.json").exists()
    assert _id_after_open(small_vault / "a.md")


def test_i22_yes_does_not_ask(small_vault, run, terminal):
    result = run(small_vault, "--yes")
    assert "[y/N]" not in result.output
    assert result.exit_code == 0
    assert _id_after_open(small_vault / "notes/b.md")


def test_i23_folder_line(tmp_path, run):
    root = tmp_path / "v"
    for folder, n in (("a", 1), ("b", 2), ("c", 3), ("d", 4), ("e", 5), ("f", 6)):
        for i in range(n):
            write(root, f"{folder}/{i}.md", "# x\n")
    write(root, "top.md", "# x\n")
    result = run(root, "--dry-run")
    line = next(l for l in result.output.splitlines() if l.startswith("Folders: "))
    assert line == "Folders: f/ 6 · e/ 5 · d/ 4 · c/ 3 · b/ 2"


def test_i24_home_folder_refused(tmp_path, run, monkeypatch):
    home = tmp_path / "home"
    write(home, "README.md", "# a project readme\n")
    monkeypatch.setattr(Path, "home", lambda: home)
    before = snapshot(home)
    result = run(home, "--yes")
    assert result.exit_code == 2
    assert "is your home folder" in result.output
    assert snapshot(home) == before


def test_i25_vault_is_a_file(tmp_path, run):
    path = write(tmp_path, "file.md", "# x\n")
    assert run(path, "--yes").exit_code == 2


# --- I26: every note has an id, no record yet (round 2: B1) -------------------

@pytest.fixture
def all_ids(tmp_path):
    root = tmp_path / "d"
    write(root, "d.md", "---\nid: abc\n---\nD\n")
    write(root, "e.md", "---\nid: def\n---\nE\n")
    return root


def test_i26a_dry_run(all_ids, run):
    before = snapshot(all_ids)
    result = run(all_ids, "--dry-run")
    assert result.exit_code == 0
    assert snapshot(all_ids) == before


def test_i26b_no_terminal(all_ids, run):
    before = snapshot(all_ids)
    result = run(all_ids)
    assert result.exit_code == 2
    assert ("error: no terminal to ask y/N. Nothing was written. Use --yes to write the record"
            " and the index, or --dry-run to preview.") in result.output
    assert snapshot(all_ids) == before


def test_i26c_terminal_answer_n(all_ids, run, terminal):
    before = snapshot(all_ids)
    result = run(all_ids, input="n\n")
    assert "Write .pkms-ids.jsonl and .pkms-index.json (no note changes)? [y/N]:" in result.output
    assert snapshot(all_ids) == before


def test_i26d_yes_then_i26e_second_run(all_ids, run):
    notes = {p: p.read_bytes() for p in all_ids.glob("*.md")}
    assert run(all_ids, "--yes").exit_code == 0
    assert [l["op"] for l in record_lines(all_ids)[1:]] == ["foreign", "foreign"]
    assert index_of(all_ids) == {"abc": "d.md", "def": "e.md"}
    assert {p: p.read_bytes() for p in notes} == notes
    before = snapshot(all_ids)
    second = run(all_ids)
    assert second.exit_code == 0 and "[y/N]" not in second.output
    assert snapshot(all_ids) == before


# --- I27: id values read as text (round 2: M1; round 3: m2) -------------------

ID_TEXTS = [
    ("id: 0123", "0123"), ("id: 12:30", "12:30"), ("id: yes", "yes"),
    ("id: my note", "my note"), ('"id": X', "X"), ("id: 'q'", "q"),
    ('id: "abc" # note', "abc"), ('id: "a # b"', "a # b"),
]


@pytest.mark.parametrize("line,key", ID_TEXTS)
def test_i27_id_values_read_as_text(tmp_path, run, line, key):
    old = f"---\n{line}\n---\nbody\n".encode()
    path = write(tmp_path / "v", "n.md", old)
    assert run(tmp_path / "v", "--yes").exit_code == 0
    assert path.read_bytes() == old
    assert index_of(tmp_path / "v") == {key: "n.md"}


# --- I28: a note that cannot be written (round 3: M1) ------------------------

@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
@pytest.mark.skipif(sys.platform == "win32", reason="Windows ignores the read-only mode of a folder")
def test_i28_read_only_folder(tmp_path, run):
    root = tmp_path / "v"
    write(root, "a.md", "# A\n")
    locked = write(root, "ro/b.md", "# B\n")
    os.chmod(root / "ro", 0o555)
    try:
        result = run(root, "--yes")
        assert result.exit_code == 0, result.output
        assert "! ro/b.md: could not write: " in result.output
        assert locked.read_bytes() == b"# B\n"
        assert "ro/b.md" not in index_of(root).values()
        assert "ro/b.md" in [l.get("path") for l in record_lines(root)]
        assert _id_after_open(root / "a.md")
        assert run(root, "--yes", "--strict").exit_code == 1
        undo = run(root, "--undo", "--yes")
        # Each of the two runs left one stamp line for the note it could not write.
        assert "Not found: 2 ids" in undo.output
    finally:
        os.chmod(root / "ro", 0o755)


def test_i28_record_write_fails_exit_3(tmp_path, run, monkeypatch):
    root = tmp_path / "v"
    for name in "abcd":
        write(root, f"{name}.md", f"# {name}\n")
    real = pkms_ids.RecordWriter.append
    calls = {"n": 0}

    def flaky(self, obj=None):
        calls["n"] += 1
        if calls["n"] == 3:
            raise OSError("disk full")
        return real(self, obj)
    monkeypatch.setattr(pkms_ids.RecordWriter, "append", flaky)
    result = run(root, "--yes")
    assert result.exit_code == 3
    assert ".pkms-ids.jsonl" in result.output and "2 notes" in result.output
    lines = record_lines(root)               # the record parses
    assert [l["op"] for l in lines[1:]] == ["stamp", "stamp"]
    monkeypatch.setattr(pkms_ids.RecordWriter, "append", real)
    assert run(root, "--yes").exit_code == 0
    assert all(_id_after_open(root / f"{n}.md") for n in "abcd")


# --- I29: unknown index format (round 3: m6) ---------------------------------

@pytest.mark.parametrize("index", ['{"schema": 1, "notes": {}}', '{"a": 1}', "[1, 2]"])
@pytest.mark.parametrize("undo", [False, True])
def test_i29_unknown_index_format(small_vault, run, index, undo):
    if undo:
        run(small_vault, "--yes")
    (small_vault / ".pkms-index.json").write_text(index, encoding="utf-8")
    before = snapshot(small_vault)
    result = run(small_vault, "--yes", *(["--undo"] if undo else []))
    assert result.exit_code == 2
    assert "has an unknown index format. Update pkms-ids. Nothing was written." in result.output
    assert snapshot(small_vault) == before
