"""On-disk fixture vaults for pkms-ids (sprint-14 § N).

Every test builds a real vault under tmp_path and asserts on the bytes on disk.
Every test sets PKMS_CONFIG_DIR, so no test reads or writes the real vault.json.
Each fixture checks its own contract before a test runs.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

import pkms_ids

LOGSEQ_UUID = "6512a1b0-1c2d-4e5f-8a9b-0c1d2e3f4a5b"

# rel -> (bytes, expected class after the plan). The class names are those of
# pkms_ids.Note.kind; sprint-14 § E.2 gives the row of each one.
MIXED: dict[str, tuple[bytes, str]] = {
    "latin1.md": (b"caf\xe9\n", "unreadable"),                              # row 2
    "cronly.md": (b"---\rtitle: x\r---\rbody\r", "unparsable"),              # row 2a
    "toml.md": (b"+++\ntitle = 'x'\n+++\nbody\n", "toml"),                   # row 3
    "late.md": (b"\n\n---\ntitle: x\n---\nbody\n", "unparsable"),            # row 4
    "badyaml.md": (b"---\ntitle: a: b\n---\nbody\n", "unparsable"),          # row 5
    "list.md": (b"---\n- a\n- b\n---\nbody\n", "unparsable"),                # row 6
    "twoids.md": (b"---\nid: A1\nid: A2\n---\nbody\n", "unparsable"),        # row 7
    "emptyid.md": (b"---\nid:\ntitle: x\n---\nbody\n", "unparsable"),        # row 8
    "listid.md": (b"---\nid: [a, b]\n---\nbody\n", "unparsable"),            # row 9
    "mismatch.md": (b"---\n{id: X9}\n---\nbody\n", "unparsable"),            # row 9a
    "foreign1.md": (b"---\nid: 8f3k2n1p0qra\n---\nC\n", "foreign"),          # row 11
    "graphify.md": (b"---\nid: K-COMP-GRAPHIFY\ntitle: g\n---\nG\n", "foreign"),
    "num.md": (b"---\nid: 42\n---\nN\n", "foreign"),
    "dup1.md": (b"---\nid: dupid\n---\nD1\n", "foreign"),
    "dup2.md": (b"---\nid: dupid\n---\nD2\n", "foreign"),
    "noid.md": (b"---\ntitle: x\n---\nbody\n", "added"),                     # row 12
    "emptyblock.md": (b"---\n---\n", "added"),                               # row 12
    "closeeof.md": (b"---\ntitle: z\n---", "added"),
    "crlf-block.md": (b"---\r\ntitle: c\r\n---\r\nbody\r\n", "added"),
    "logseq-page.md": (f"id:: {LOGSEQ_UUID}\ntitle:: Foo\n\n- bullet\n".encode(), "logseq"),
    "logseq-noid.md": (f"title:: Bar\n\n- bullet\n  id:: {LOGSEQ_UUID}\n".encode(), "created"),
    "noblock.md": (b"# No block\n\nBody.\n", "created"),                     # row 14
    "crlf-noblock.md": (b"# crlf\r\nline\r\n", "created"),
    "bom.md": ("\ufeff# bom\n".encode("utf-8"), "created"),
    "empty.md": (b"", "created"),
    "nofinal.md": (b"no final line end", "created"),
    "bak/real.md": (b"# A real folder named bak\n", "created"),
}
EXCLUDED = {
    ".trash/t.md": b"# deleted\n",
    "logseq/bak/b.md": b"# backup\n",
    "node_modules/n.md": b"# module\n",
}
IN_INDEX = {"own", "foreign", "added", "created"}


def write(root: Path, rel: str, data: bytes | str) -> Path:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data.encode("utf-8") if isinstance(data, str) else data)
    return path


def snapshot(root: Path) -> dict[str, str]:
    """sha256 of every file under root, dot files too. Links are listed by target text."""
    out = {}
    for p in sorted(root.rglob("*")):
        rel = p.relative_to(root).as_posix()
        if p.is_symlink():
            out[rel] = "link:" + str(p.readlink())
        elif p.is_file():
            out[rel] = hashlib.sha256(p.read_bytes()).hexdigest()
    return out


def record_lines(root: Path) -> list[dict]:
    return [json.loads(line) for line in
            (root / ".pkms-ids.jsonl").read_text(encoding="utf-8").splitlines()]


def index_of(root: Path) -> dict[str, str]:
    return json.loads((root / ".pkms-index.json").read_text(encoding="utf-8"))


@pytest.fixture(autouse=True)
def config_dir(tmp_path: Path, monkeypatch) -> Path:
    folder = tmp_path / "config"
    monkeypatch.setenv("PKMS_CONFIG_DIR", str(folder))
    monkeypatch.setattr(pkms_ids, "_interactive", lambda: False)
    return folder


@pytest.fixture
def terminal(monkeypatch):
    """The prompt helper reports a terminal. Input comes from CliRunner."""
    monkeypatch.setattr(pkms_ids, "_interactive", lambda: True)


@pytest.fixture
def run():
    runner = CliRunner()

    def invoke(*args, input: str | None = None):
        return runner.invoke(pkms_ids.app, [str(a) for a in args], input=input)
    return invoke


@pytest.fixture
def mixed_vault(tmp_path: Path) -> Path:
    """One file for each row of § E.2, plus the edge files of § N."""
    root = tmp_path / "mixed"
    for rel, (data, _kind) in MIXED.items():
        write(root, rel, data)
    for rel, data in EXCLUDED.items():
        write(root, rel, data)
    outside = write(tmp_path, "outside.md", b"# outside the vault\n")
    (root / "link.md").symlink_to(outside)
    expected = set(MIXED) | set(EXCLUDED) | {"link.md"}
    found = {p.relative_to(root).as_posix() for p in root.rglob("*")
             if p.is_file() or p.is_symlink()}
    assert found == expected, f"fixture mismatch: {found ^ expected}"
    return root


@pytest.fixture
def small_vault(tmp_path: Path) -> Path:
    """One note to add to, one to create a block in, one foreign id."""
    root = tmp_path / "small"
    write(root, "a.md", "# A\n")
    write(root, "notes/b.md", '---\ntitle: "x: y"\n---\nB\n')
    write(root, "c.md", "---\nid: 8f3k2n1p0qra\n---\nC\n")
    assert len(list(root.rglob("*.md"))) == 3
    return root
