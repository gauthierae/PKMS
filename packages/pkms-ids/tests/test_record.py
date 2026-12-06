"""R1 to R5: the record .pkms-ids.jsonl (sprint-14 § G)."""
from __future__ import annotations

import json

import pytest

import pkms_ids
from conftest import record_lines, snapshot, write


def test_r1_header(small_vault, run):
    run(small_vault, "--yes")
    header = record_lines(small_vault)[0]
    assert header["record"] == "pkms-ids" and header["schema"] == 1
    assert isinstance(header["created"], str) and header["index_before"] is None
    for line in record_lines(small_vault)[1:]:
        assert line["op"] in ("stamp", "foreign")


def test_r2_stamp_line_before_the_note(small_vault, run, monkeypatch):
    def fail(path, text):
        raise OSError("no space left")
    monkeypatch.setattr(pkms_ids, "write_note", fail)
    result = run(small_vault, "--yes")
    assert result.exit_code == 0
    assert (small_vault / "a.md").read_bytes() == b"# A\n"
    assert [l["op"] for l in record_lines(small_vault)[1:]].count("stamp") == 2
    monkeypatch.undo()
    undo = run(small_vault, "--undo", "--yes")
    assert "Not found: 2 ids" in undo.output


def test_r3_torn_last_line(small_vault, run):
    pristine = snapshot(small_vault)
    run(small_vault, "--yes")
    record = small_vault / ".pkms-ids.jsonl"
    with open(record, "ab") as handle:
        handle.write(b'{"op": "stamp", "id": "01JD')
    torn = record.read_bytes()
    dry = run(small_vault, "--dry-run")
    assert "ends with a torn line" in dry.output
    assert record.read_bytes() == torn
    write(small_vault, "new.md", "# new\n")
    result = run(small_vault, "--yes")
    assert result.exit_code == 0, result.output
    assert b'"id": "01JD"' not in record.read_bytes()
    raw = record.read_text(encoding="utf-8")
    assert raw.endswith("\n")
    for line in raw.splitlines():
        json.loads(line)
    (small_vault / "new.md").unlink()
    assert run(small_vault, "--undo", "--yes").exit_code == 0
    assert snapshot(small_vault) == pristine


@pytest.mark.parametrize("undo", [False, True])
def test_r4_bad_middle_line(small_vault, run, undo):
    run(small_vault, "--yes")
    record = small_vault / ".pkms-ids.jsonl"
    lines = record.read_text(encoding="utf-8").splitlines(keepends=True)
    lines.insert(2, "garbage\n")
    record.write_text("".join(lines), encoding="utf-8")
    write(small_vault, "new.md", "# new\n")
    before = snapshot(small_vault)
    result = run(small_vault, "--yes", *(["--undo"] if undo else []))
    assert result.exit_code == 2
    assert "line 3 is not a valid record line" in result.output
    assert snapshot(small_vault) == before


ULID = "01JD3Q5V8M2K7N4P6R9S0T1W2X"
HEADER = '{"record": "pkms-ids", "schema": 1, "created": "2026-11-20T00:00:00Z", "index_before": null}'
BAD_RECORDS = {
    "schema 2": '{"record": "pkms-ids", "schema": 2, "created": "x", "index_before": null}\n',
    "stamp id not a ULID": HEADER + '\n{"op": "stamp", "id": "abc", "path": "a.md", "block": "added", "eol": "\\n", "run": "x"}\n',
    "unknown op": HEADER + '\n{"op": "other", "id": "abc", "path": "a.md", "run": "x"}\n',
    "index_before a number": '{"record": "pkms-ids", "schema": 1, "created": "x", "index_before": 5}\n',
    "stamp and foreign": HEADER + f'\n{{"op": "stamp", "id": "{ULID}", "path": "a.md", "block": "added", "eol": "\\n", "run": "x"}}\n'
                         f'{{"op": "foreign", "id": "{ULID}", "path": "a.md", "source": "yaml", "run": "x"}}\n',
}


@pytest.mark.parametrize("case", sorted(BAD_RECORDS))
def test_r5_bad_shape(small_vault, run, case):
    (small_vault / ".pkms-ids.jsonl").write_text(BAD_RECORDS[case], encoding="utf-8")
    before = snapshot(small_vault)
    result = run(small_vault, "--yes")
    assert result.exit_code == 2
    if case == "stamp and foreign":
        assert "(line 2)" in result.output and "(line 3)" in result.output
    elif case == "schema 2":
        assert "has schema 2" in result.output
    else:
        assert "line" in result.output
    assert snapshot(small_vault) == before
