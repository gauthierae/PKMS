"""Phase 5 fixes of sprint 14: QA code review findings m2 to m5."""
from __future__ import annotations

import os
import re
import subprocess
import sys

import pytest

import pkms_ids
from conftest import index_of, snapshot, write


def test_m2_undo_keeps_the_index_when_the_header_is_torn(small_vault, run):
    """A record with no complete header: the index stays and the torn line is reported."""
    index = small_vault / ".pkms-index.json"
    index.write_text('{\n  "8f3k2n1p0qra": "c.md"\n}\n', encoding="utf-8")
    before = index.read_bytes()
    (small_vault / ".pkms-ids.jsonl").write_bytes(b'{"record": "pkms-')
    result = run(small_vault, "--undo", "--yes")
    assert result.exit_code == 0, result.output
    assert "ends with a torn line" in result.output
    assert ".pkms-index.json stays" in result.output
    assert "did not exist before" not in result.output
    assert index.read_bytes() == before


@pytest.mark.skipif(not hasattr(os, "mkfifo"), reason="no FIFO on this platform")
@pytest.mark.parametrize("undo", [False, True])
def test_m3_a_fifo_note_is_skipped(small_vault, run, tmp_path, undo):
    """A FIFO named x.md does not block the stamp run or the undo."""
    if undo:
        assert run(small_vault, "--yes").exit_code == 0
    os.mkfifo(small_vault / "x.md")
    env = dict(os.environ, PKMS_CONFIG_DIR=str(tmp_path / "cfg"))
    args = [str(small_vault), "--yes", *(["--undo"] if undo else [])]
    out = subprocess.run([sys.executable, "-c", "import pkms_ids; pkms_ids.app()", *args],
                         stdin=subprocess.DEVNULL, capture_output=True, text=True,
                         env=env, timeout=20)
    assert out.returncode == 0, out.stdout + out.stderr
    if not undo:
        assert re.search(r"Skipped:\s+1\s+\(symbolic links, special files", out.stdout)


@pytest.mark.parametrize("value", ["|\n  abc", ">-\n  abc", "&a X", "!!str X"])
def test_m4_yaml_indicator_is_unparsable(small_vault, run, value):
    """The id reader takes source text, so an indicator is never stored as the id."""
    write(small_vault, "y.md", f"---\nid: {value}\n---\nY\n")
    before = (small_vault / "y.md").read_bytes()
    result = run(small_vault, "--yes")
    assert result.exit_code == 0, result.output
    assert "block scalar, anchor, alias or tag" in result.output
    assert (small_vault / "y.md").read_bytes() == before
    assert "y.md" not in index_of(small_vault).values()


def test_m5_unreadable_index_exits_2(small_vault, run, monkeypatch):
    """An OSError other than 'not found' on the index read gives exit 2, no traceback."""
    (small_vault / ".pkms-index.json").write_text("{}\n", encoding="utf-8")
    real_open = os.open

    def fake_open(path, flags, *a):
        if str(path).endswith(".pkms-index.json") and not flags & os.O_WRONLY:
            raise PermissionError(13, "Permission denied")
        return real_open(path, flags, *a)
    monkeypatch.setattr(pkms_ids.os, "open", fake_open)
    before = snapshot(small_vault)
    result = run(small_vault, "--yes")
    assert result.exit_code == 2
    assert "cannot read" in result.output and ".pkms-index.json" in result.output
    assert snapshot(small_vault) == before


def test_m5_index_write_failure_names_the_index(small_vault, run, monkeypatch):
    """The exit 3 message names the file that failed."""
    real = pkms_ids._replace_file

    def fail(path, data, *, keep_times):
        if path.name == ".pkms-index.json":
            raise OSError("no space left")
        return real(path, data, keep_times=keep_times)
    monkeypatch.setattr(pkms_ids, "_replace_file", fail)
    result = run(small_vault, "--yes")
    assert result.exit_code == 3
    assert ".pkms-index.json" in result.output
