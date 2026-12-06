"""F1 to F9: foreign ids, duplicates and Logseq (sprint-14 § I)."""
from __future__ import annotations

import hashlib

import pytest

import pkms_ids
from conftest import LOGSEQ_UUID, MIXED, index_of, record_lines, snapshot, write

FOREIGN = [rel for rel, (_d, kind) in MIXED.items() if kind in ("foreign", "logseq")]


def _sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_f1_foreign_never_rewritten(mixed_vault, run):
    before = {rel: _sha(mixed_vault / rel) for rel in FOREIGN}
    run(mixed_vault, "--yes")
    assert {rel: _sha(mixed_vault / rel) for rel in FOREIGN} == before
    run(mixed_vault, "--undo", "--yes")
    assert {rel: _sha(mixed_vault / rel) for rel in FOREIGN} == before


def test_f2_foreign_marked_once(mixed_vault, run):
    run(mixed_vault, "--yes")
    foreign = [l for l in record_lines(mixed_vault) if l.get("op") == "foreign"]
    ids = [l["id"] for l in foreign]
    assert sorted(ids) == sorted({"8f3k2n1p0qra", "K-COMP-GRAPHIFY", "42", "dupid", LOGSEQ_UUID})
    run(mixed_vault, "--yes")
    assert len([l for l in record_lines(mixed_vault) if l.get("op") == "foreign"]) == len(ids)


def test_f3_no_second_key(mixed_vault, run):
    run(mixed_vault, "--yes")
    for p in mixed_vault.rglob("*.md"):
        if p.is_symlink():
            continue
        data = p.read_bytes()
        assert b"pkms_id" not in data
        if p.name != "twoids.md":
            assert data.count(b"\nid: ") <= 1


def test_f4_dendron_note(tmp_path, run):
    old = (b"---\nid: 4n8vx2qk5m1p9r7t3w6y0z\ntitle: Dendron\ndesc: ''\n"
           b"updated: 1636546565000\ncreated: 1636546565000\n---\nBody.\n")
    path = write(tmp_path / "v", "root.schema.md", old)
    run(tmp_path / "v", "--yes")
    assert path.read_bytes() == old
    assert index_of(tmp_path / "v") == {"4n8vx2qk5m1p9r7t3w6y0z": "root.schema.md"}


def test_f5_duplicate_foreign_ids(mixed_vault, run):
    before = {rel: _sha(mixed_vault / rel) for rel in ("dup1.md", "dup2.md")}
    result = run(mixed_vault, "--yes")
    assert result.exit_code == 0
    assert "! duplicate id dupid: dup1.md <-> dup2.md (index keeps dup1.md)" in result.output
    assert index_of(mixed_vault)["dupid"] == "dup1.md"
    assert {rel: _sha(mixed_vault / rel) for rel in before} == before
    assert run(mixed_vault, "--yes", "--strict").exit_code == 1


def test_f6_logseq_page_id(mixed_vault, run):
    old = (mixed_vault / "logseq-page.md").read_bytes()
    run(mixed_vault, "--yes")
    assert (mixed_vault / "logseq-page.md").read_bytes() == old
    line = next(l for l in record_lines(mixed_vault) if l.get("id") == LOGSEQ_UUID)
    assert line["source"] == "logseq" and line["op"] == "foreign"
    assert LOGSEQ_UUID not in index_of(mixed_vault)


def test_f7_logseq_block_id_ignored(mixed_vault, run):
    old = (mixed_vault / "logseq-noid.md").read_bytes()
    run(mixed_vault, "--yes")
    new = (mixed_vault / "logseq-noid.md").read_bytes()
    assert new.startswith(b"---\nid: ") and new.endswith(old)


@pytest.mark.parametrize("where", ["logseq/config.edn", "graph/logseq/config.edn"])
def test_f8_logseq_graph_is_not_stamped(small_vault, run, terminal, where):
    write(small_vault, where, "{}\n")
    before = snapshot(small_vault)
    result = run(small_vault, input="y\n")
    assert result.exit_code == 0
    assert "This looks like a Logseq graph. pkms-ids 0.1.0 does not stamp" in result.output
    assert "[y/N]" not in result.output
    assert snapshot(small_vault) == before


def test_f9_written_id_is_not_foreign(small_vault, run):
    run(small_vault, "--yes")
    kinds = {n.rel: n.kind for n in pkms_ids.plan_stamp(small_vault).notes}
    assert kinds == {"a.md": "own", "notes/b.md": "own", "c.md": "foreign"}
    result = run(small_vault, "--verbose")
    assert "~ 8f3k2n1p0qra  c.md" in result.output
    assert result.output.count("  = ") == 2
