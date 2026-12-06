"""pkms-ids: add a ULID `id:` to every note of a Markdown vault, with a full undo.

The contract is 200-po/sprints/sprint-14.md of the PKMS monorepo (sections C to K).
The file rule, the block rule, the id reader and the stored vault come from
pkms_lint, so both tools read a vault the same way.
"""
from __future__ import annotations

import json
import os
import re
import secrets
import stat
import sys
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional

import typer
import yaml
from ulid import ULID

from pkms_lint import (
    DEFINITION,
    INLINE_REF,
    discover_files,
    frontmatter_block,
    note_id_spans,
    note_ids,
    resolve_vault,
    stored_vault_file,
    strip_non_parseable,
    write_stored_vault,
)

__version__ = "0.1.0"

RECORD_NAME = ".pkms-ids.jsonl"
INDEX_NAME = ".pkms-index.json"
RELATIONS_NAME = ".pkms-relations.jsonl"
ULID_RE = re.compile(r"^[0-9A-HJKMNP-TV-Z]{26}$")
LOGSEQ_PROPERTY = re.compile(r"^([A-Za-z][\w-]*):: (.*)$")
NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)
BOM = "\ufeff"

LOGSEQ_LINE = (
    'This looks like a Logseq graph. pkms-ids 0.1.0 does not stamp a Logseq graph: Logseq reads a '
    'page "id" as a block UUID, and a ULID is not a UUID. See the README.'
)
SPLICE_FAILED = "the block cannot take an id line (flow mapping or indented keys)"


# --- Errors: one class per stop of the run (sprint-14 § K) ---------------------

class PkmsIdsError(Exception):
    """A stop of the run. `message` is the text to print, `exit_code` the code."""

    exit_code = 2

    def __init__(self, message: str) -> None:
        super().__init__(message)
        self.message = message


class LogseqGraphStop(PkmsIdsError):
    exit_code = 0


class UnsafePathError(PkmsIdsError):
    pass


class RecordError(PkmsIdsError):
    pass


class IndexFormatError(PkmsIdsError):
    pass


class SerializerGuardError(PkmsIdsError):
    def __init__(self, ulid: str, line: str) -> None:
        super().__init__(
            f"error: the YAML serializer gave an unexpected line for id {ulid}. "
            "Stopped. Nothing was written."
        )
        self.line = line


class VaultWriteError(PkmsIdsError):
    exit_code = 3


# --- Small helpers -------------------------------------------------------------

def new_ulid() -> str:
    """A fresh ULID. Tests patch this function."""
    return str(ULID())


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _esc(text: str) -> str:
    """Escape C0, DEL and C1 characters for the terminal (sprint-14 § E.4)."""
    return re.sub(r"[\x00-\x1f\x7f-\x9f]", lambda m: f"\\x{ord(m.group(0)):02x}", str(text))


def _one_line(message: str) -> str:
    return " ".join(message.split())


def _id_line(ulid: str, eol: str) -> str:
    """The id line, through the serializer. The guard is a test, not an assert."""
    line = yaml.safe_dump({"id": ulid}, sort_keys=False)
    if line != f"id: {ulid}\n":
        raise SerializerGuardError(ulid, line)
    return line.replace("\n", eol)


def _check_regular(path: Path) -> None:
    """Refuse a symbolic link (also a broken one) and a non-regular file (§ G.4)."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return
    if not stat.S_ISREG(st.st_mode):
        raise UnsafePathError(
            f"error: {_esc(path)} is a symbolic link (or not a regular file). "
            "pkms-ids does not write through it. Nothing was written."
        )


def _create_temp(folder: Path, mode: int) -> tuple[int, Path]:
    """A new temp file with a random name, O_EXCL | O_NOFOLLOW. At most 5 names."""
    for _ in range(5):
        tmp = folder / f".pkms-ids-{secrets.token_hex(8)}.tmp"
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | NOFOLLOW, mode)
        except FileExistsError:
            continue
        return fd, tmp
    raise OSError(f"no free temp name in {folder}")


def _replace_file(path: Path, data: bytes, *, keep_times: bool) -> None:
    """Write through a temp file and os.replace. Keep the mode, and the times if asked."""
    try:
        st = os.stat(path)
        mode = stat.S_IMODE(st.st_mode)
    except FileNotFoundError:
        st = None
        mode = 0o644
    fd, tmp = _create_temp(path.parent, mode)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise
    if keep_times and st is not None:
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns))


def write_note(path: Path, text: str) -> None:
    """Write one note (sprint-14 § F). Raises OSError; the note is then unchanged."""
    _replace_file(path, text.encode("utf-8"), keep_times=True)


def _index_text(index: dict[str, str]) -> str:
    ordered = dict(sorted(index.items(), key=lambda kv: (kv[1], kv[0])))
    return json.dumps(ordered, indent=2, ensure_ascii=False) + "\n"


def is_logseq_graph(vault: Path) -> bool:
    """A logseq/config.edn at the root or in a folder under it. Dot folders are skipped."""
    for folder, dirs, files in os.walk(vault):
        dirs[:] = [d for d in dirs if not d.startswith(".")]
        if Path(folder).name == "logseq" and "config.edn" in files:
            return True
    return False


# --- The record (sprint-14 § G) ------------------------------------------------

@dataclass
class Record:
    path: Path
    exists: bool = False
    header: dict | None = None
    stamps: dict[str, str] = field(default_factory=dict)    # id -> block ("added"/"created")
    foreign: set[str] = field(default_factory=set)
    torn: bool = False
    good_length: int = 0       # bytes up to the end of the last complete line
    needs_newline: bool = False


def _bad_line(path: Path, number: int, why: str) -> RecordError:
    return RecordError(
        f"error: {_esc(path)} line {number} is not a valid record line ({why}). "
        "Do not edit the record. Nothing was written."
    )


def read_record(path: Path) -> Record:
    """Read and check the record. Raises RecordError on a bad line or schema."""
    record = Record(path)
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW)
    except FileNotFoundError:
        return record
    except OSError as exc:
        raise RecordError(f"error: cannot read {_esc(path)}: {exc}. Nothing was written.") from exc
    with os.fdopen(fd, "rb") as handle:
        data = handle.read()
    record.exists = True
    try:
        text = data.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise RecordError(f"error: {_esc(path)} is not UTF-8. Nothing was written.") from exc

    lines = text.split("\n")
    last = lines.pop()          # "" when the file ends with a line end
    record.good_length = len(text.encode("utf-8")) - len(last.encode("utf-8"))
    if last:
        try:
            json.loads(last)
            lines.append(last)
            record.good_length = len(data)
            record.needs_newline = True
        except ValueError:
            record.torn = True

    stamp_line: dict[str, int] = {}
    foreign_line: dict[str, int] = {}
    for number, raw in enumerate(lines, 1):
        try:
            obj = json.loads(raw)
        except ValueError:
            raise _bad_line(path, number, "not JSON") from None
        if not isinstance(obj, dict):
            raise _bad_line(path, number, "not a JSON object")
        if number == 1:
            if obj.get("record") != "pkms-ids":
                raise _bad_line(path, number, "not a pkms-ids header")
            if obj.get("schema") != 1:
                raise RecordError(
                    f"error: {_esc(path)} has schema {_esc(json.dumps(obj.get('schema')))}. "
                    "This pkms-ids reads schema 1. Update pkms-ids. Nothing was written."
                )
            if not isinstance(obj.get("created"), str) or not (
                obj.get("index_before") is None or isinstance(obj.get("index_before"), str)
            ):
                raise _bad_line(path, number, "bad header")
            record.header = obj
            continue
        op = obj.get("op")
        if op not in ("stamp", "foreign") or not all(
            isinstance(obj.get(k), str) for k in ("id", "path", "run")
        ):
            raise _bad_line(path, number, "bad op, id, path or run")
        if op == "stamp":
            if not ULID_RE.match(obj["id"]) or obj.get("block") not in ("added", "created") \
                    or obj.get("eol") not in ("\n", "\r\n"):
                raise _bad_line(path, number, "bad stamp line")
            stamp_line.setdefault(obj["id"], number)
            record.stamps[obj["id"]] = obj["block"]
        else:
            foreign_line.setdefault(obj["id"], number)
            record.foreign.add(obj["id"])
    for key in sorted(set(stamp_line) & set(foreign_line)):
        raise RecordError(
            f"error: {_esc(path)} holds id {_esc(key)} as a stamp (line {stamp_line[key]}) "
            f"and as foreign (line {foreign_line[key]}). Do not edit the record. "
            "Nothing was written."
        )
    return record


class RecordWriter:
    """Appends to the record. Cuts a torn line and writes the header first."""

    def __init__(self, record: Record, index_before: str | None) -> None:
        self.record = record
        self.index_before = index_before
        self.fd: int | None = None

    def _open(self) -> None:
        flags = os.O_WRONLY | os.O_APPEND | os.O_CREAT | NOFOLLOW
        self.fd = os.open(self.record.path, flags, 0o644)
        if self.record.torn:
            os.ftruncate(self.fd, self.record.good_length)
        elif self.record.needs_newline:
            os.write(self.fd, b"\n")
        if self.record.header is None:
            header = {"record": "pkms-ids", "schema": 1, "created": _now(),
                      "index_before": self.index_before}
            self._write(header)
            self.record.header = header

    def _write(self, obj: dict) -> None:
        os.write(self.fd, (json.dumps(obj, ensure_ascii=False) + "\n").encode("utf-8"))
        os.fsync(self.fd)

    def append(self, obj: dict | None = None) -> None:
        if self.fd is None:
            self._open()
        if obj is not None:
            self._write(obj)

    def close(self) -> None:
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


def read_index(path: Path) -> tuple[dict[str, str] | None, str | None]:
    """(entries, raw text) of the index, or (None, None). Exit 2 on another format."""
    try:
        fd = os.open(path, os.O_RDONLY | NOFOLLOW)
    except FileNotFoundError:
        return None, None
    except OSError as exc:
        raise IndexFormatError(
            f"error: cannot read {_esc(path)}: {_one_line(str(exc))}. Nothing was written."
        ) from exc
    with os.fdopen(fd, "rb") as handle:
        data = handle.read()
    try:
        raw = data.decode("utf-8")
        entries = json.loads(raw)
    except ValueError:
        entries = None
    if not (isinstance(entries, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in entries.items()
    )):
        raise IndexFormatError(
            f"error: {_esc(path)} has an unknown index format. Update pkms-ids. "
            "Nothing was written."
        )
    return entries, raw


# --- Classification (sprint-14 § E.2) -------------------------------------------

@dataclass
class Note:
    path: Path
    rel: str
    kind: str          # link toml unreadable unparsable own foreign logseq added created
    message: str = ""
    id: str | None = None
    text: str | None = None
    eol: str = "\n"
    new_text: str | None = None


def _logseq_id(body: str) -> str | None:
    """The id:: value among the leading page-property lines, else None (§ I.3)."""
    for line in body.splitlines():
        if not line.strip() or line.lstrip().startswith("- "):
            return None
        m = LOGSEQ_PROPERTY.match(line)
        if m is None:
            return None
        if m.group(1) == "id" and m.group(2).strip():
            return m.group(2).strip()
    return None


def classify(path: Path, vault: Path, own: dict[str, str]) -> Note:
    """Classify one note. Builds nothing yet for a stamp (see plan_stamp)."""
    rel = path.relative_to(vault).as_posix()
    if path.is_symlink():
        return Note(path, rel, "link", "symbolic link")
    if not path.is_file():         # a FIFO or a device blocks the read (QA m3)
        return Note(path, rel, "link", "not a regular file")
    try:
        path.resolve().relative_to(vault)
    except (ValueError, OSError):
        return Note(path, rel, "link", "outside the vault")
    try:
        text = path.read_bytes().decode("utf-8")
    except OSError as exc:
        return Note(path, rel, "unreadable", f"cannot be read: {_one_line(str(exc))}")
    except UnicodeDecodeError:
        return Note(path, rel, "unreadable", "the file is not UTF-8")
    if re.search(r"\r(?!\n)", text):
        return Note(path, rel, "unparsable", "CR-only line ends", text=text)
    body = text[1:] if text.startswith(BOM) else text
    if body.startswith("+++"):
        return Note(path, rel, "toml", "TOML frontmatter", text=text)

    span = frontmatter_block(text)
    if span is None:
        stripped = body.lstrip(" \t\r\n")
        if stripped != body and frontmatter_block(stripped) is not None:
            return Note(path, rel, "unparsable", "frontmatter does not start on line 1", text=text)
        logseq = _logseq_id(body)
        if logseq is not None:
            return Note(path, rel, "logseq", id=logseq, text=text)
        return Note(path, rel, "created", text=text)

    block = text[span[0]:span[1]]
    try:
        data = yaml.safe_load(block)
    except Exception as exc:  # PyYAML raises YAMLError, a bad date raises ValueError
        return Note(path, rel, "unparsable", _one_line(str(exc)) or type(exc).__name__, text=text)
    if data is None:
        data = {}
    if not isinstance(data, dict):
        return Note(path, rel, "unparsable", "frontmatter is not a key: value mapping", text=text)
    spans = note_id_spans(block)
    if len(spans) > 1:
        return Note(path, rel, "unparsable", "more than one id key", text=text)
    if "id" in data:
        value = data["id"]
        if value is None or (isinstance(value, str) and not value.strip()):
            return Note(path, rel, "unparsable", "id key is present but empty", text=text)
        if isinstance(value, (list, dict)):
            return Note(path, rel, "unparsable", "id is not a single value", text=text)
    if ("id" in data) != bool(spans):
        return Note(path, rel, "unparsable", "id key not on a top-level line", text=text)
    if spans:
        value = spans[0][2]
        raw = block[spans[0][0]:spans[0][1]].split(":", 1)[1].lstrip(" \t")
        if raw[:1] in ("|", ">", "&", "*", "!"):      # QA m4: not the id value
            return Note(path, rel, "unparsable",
                        "id uses a YAML block scalar, anchor, alias or tag", text=text)
        return Note(path, rel, "own" if value in own else "foreign", id=value, text=text)
    return Note(path, rel, "added", text=text)


def _first_eol(text: str) -> str:
    end = text.find("\n")
    return "\r\n" if end > 0 and text[end - 1] == "\r" else "\n"


def build_stamp(note: Note, ulid: str) -> None:
    """Set note.new_text for an added or created note. Runs the guard and the splice check."""
    text = note.text
    if note.kind == "created":
        bom = BOM if text.startswith(BOM) else ""
        body = text[len(bom):]
        note.eol = _first_eol(body) if "\n" in body else "\n"
        note.new_text = bom + f"---{note.eol}" + _id_line(ulid, note.eol) + f"---{note.eol}" + body
        note.id = ulid
        return
    start, _end = frontmatter_block(text)
    note.eol = "\r\n" if text[:start].endswith("\r\n") else "\n"
    new_text = text[:start] + _id_line(ulid, note.eol) + text[start:]
    old = yaml.safe_load(text[slice(*frontmatter_block(text))]) or {}
    span = frontmatter_block(new_text)
    ok = False
    if span is not None:
        block = new_text[span[0]:span[1]]
        try:
            ok = yaml.safe_load(block) == {**old, "id": ulid} and note_ids(block) == [ulid]
        except Exception:
            ok = False
    if not ok:
        note.kind = "unparsable"
        note.message = SPLICE_FAILED
        return
    note.new_text = new_text
    note.id = ulid


# --- The stamp run (sprint-14 § E.1) --------------------------------------------

@dataclass
class StampResult:
    stamped: int = 0
    kept: int = 0
    manifest: dict[str, str] = field(default_factory=dict)
    duplicates: list[tuple[str, str, str]] = field(default_factory=list)
    previews: list[tuple[str, str, str]] = field(default_factory=list)   # (+|=|~, rel, id)
    unparsable: list[tuple[str, str]] = field(default_factory=list)
    previous_entries: int = 0
    foreign: int = 0
    skipped: list[tuple[str, str]] = field(default_factory=list)
    unwritable: list[tuple[str, str]] = field(default_factory=list)
    record_path: Path | None = None
    index_path: Path | None = None
    found: int = 0
    folders: list[tuple[str, int]] = field(default_factory=list)
    torn: bool = False
    will_write_notes: int = 0
    will_write_record: bool = False
    will_write_index: bool = False
    record_exists: bool = False
    index_exists: bool = False
    wrote: bool = False


@dataclass
class StampPlan:
    vault: Path
    record: Record
    index_raw: str | None
    to_stamp: list[Note]
    new_foreign: list[Note]
    notes: list[Note]
    result: StampResult


def _build_index(notes: list[Note], skip: set[str]) -> tuple[dict[str, str], list]:
    index: dict[str, str] = {}
    duplicates = []
    for note in notes:
        if note.kind not in ("own", "foreign", "added", "created") or note.rel in skip:
            continue
        if note.id is None:
            continue
        if note.id in index:
            duplicates.append((note.id, index[note.id], note.rel))
        else:
            index[note.id] = note.rel
    return index, duplicates


def plan_stamp(vault: Path) -> StampPlan:
    """Steps 2 to 7 of § E.1. Writes nothing."""
    vault = Path(vault).resolve()
    if is_logseq_graph(vault):
        raise LogseqGraphStop(LOGSEQ_LINE)
    record_path, index_path = vault / RECORD_NAME, vault / INDEX_NAME
    _check_regular(record_path)
    _check_regular(index_path)
    record = read_record(record_path)
    index_entries, index_raw = read_index(index_path)

    files = discover_files(vault)
    notes = [classify(f, vault, record.stamps) for f in files]
    for note in notes:
        if note.kind in ("added", "created"):
            build_stamp(note, new_ulid())

    result = StampResult(record_path=record_path, index_path=index_path, found=len(files),
                         torn=record.torn, record_exists=record.exists,
                         index_exists=index_raw is not None,
                         previous_entries=len(index_entries or {}))
    folders: dict[str, int] = {}
    for note in notes:
        top = note.rel.split("/", 1)[0] + "/" if "/" in note.rel else "(top level)"
        folders[top] = folders.get(top, 0) + 1
    result.folders = sorted(folders.items(), key=lambda kv: (-kv[1], kv[0]))[:5]

    to_stamp = [n for n in notes if n.kind in ("added", "created")]
    seen_foreign: set[str] = set()
    new_foreign = []
    for note in notes:
        if note.kind == "own":
            result.kept += 1
            result.previews.append(("=", note.rel, note.id))
        elif note.kind in ("foreign", "logseq"):
            result.kept += 1
            result.foreign += 1
            result.previews.append(("~", note.rel, note.id))
            if note.id not in record.foreign and note.id not in seen_foreign:
                seen_foreign.add(note.id)
                new_foreign.append(note)
        elif note.kind in ("added", "created"):
            result.previews.append(("+", note.rel, note.id))
        elif note.kind in ("link", "toml"):
            result.skipped.append((note.rel, note.message))
        else:
            result.unparsable.append((note.rel, note.message))
    result.stamped = len(to_stamp)
    result.manifest, result.duplicates = _build_index(notes, set())
    new_index = _index_text(result.manifest)
    result.will_write_notes = len(to_stamp)
    result.will_write_index = new_index != index_raw
    result.will_write_record = bool(to_stamp or new_foreign) or (
        result.will_write_index and not record.exists)
    return StampPlan(vault, record, index_raw, to_stamp, new_foreign, notes, result)


def execute_stamp(plan: StampPlan) -> StampResult:
    """Steps 9 to 11 of § E.1. Raises VaultWriteError (exit 3) on a record or index write."""
    result = plan.result
    record_path = plan.record.path
    writer = RecordWriter(plan.record, plan.index_raw)
    run = _now()
    written = 0
    try:
        for note in plan.to_stamp:
            try:
                writer.append({"op": "stamp", "id": note.id, "path": note.rel,
                               "block": note.kind, "eol": note.eol, "run": run})
            except OSError as exc:
                raise VaultWriteError(
                    f"error: could not write {_esc(record_path)}: {_one_line(str(exc))}. "
                    f"{written} notes written. Run pkms-ids again to finish, "
                    "or pkms-ids --undo to remove them."
                ) from exc
            try:
                write_note(note.path, note.new_text)
                written += 1
            except OSError as exc:
                result.unwritable.append((note.rel, _one_line(str(exc))))
        failing = record_path
        try:
            for note in plan.new_foreign:
                writer.append({"op": "foreign", "id": note.id, "path": note.rel,
                               "source": "logseq" if note.kind == "logseq" else "yaml",
                               "run": run})
            failed = {rel for rel, _ in result.unwritable}
            result.manifest, result.duplicates = _build_index(plan.notes, failed)
            new_index = _index_text(result.manifest)
            if new_index != plan.index_raw:
                writer.append()        # the header comes with the first write
                failing = plan.vault / INDEX_NAME
                _check_regular(plan.vault / INDEX_NAME)
                _replace_file(plan.vault / INDEX_NAME, new_index.encode("utf-8"),
                              keep_times=False)
        except OSError as exc:
            raise VaultWriteError(
                f"error: could not write {_esc(failing)}: {_one_line(str(exc))}. "
                f"{written} notes written. Run pkms-ids again to finish, "
                "or pkms-ids --undo to remove them."
            ) from exc
    finally:
        writer.close()
    result.stamped = written
    result.wrote = True
    for rel, _reason in result.unwritable:
        result.previews = [p for p in result.previews if p[1] != rel]
    return result


def stamp_vault(vault: Path, *, dry_run: bool) -> StampResult:
    """§ E.1 steps 2 to 11 with consent given. Prints nothing, never prompts (§ K)."""
    plan = plan_stamp(vault)
    if dry_run:
        return plan.result
    r = plan.result
    if not (r.will_write_notes or r.will_write_record or r.will_write_index):
        return r
    return execute_stamp(plan)


# --- The undo (sprint-14 § H) --------------------------------------------------

@dataclass
class UndoTarget:
    path: Path
    rel: str
    text: str
    new_text: str
    drops_block: bool


@dataclass
class UndoPlan:
    vault: Path
    record: Record
    index_exists: bool
    targets: list[UndoTarget]
    not_found: int
    links: int
    link_notes: int
    relations: bool


def _remove_ids(text: str, own: dict[str, str]) -> tuple[str, bool] | None:
    span = frontmatter_block(text)
    if span is None:
        return None
    block = text[span[0]:span[1]]
    hits = [(s, e, v) for s, e, v in note_id_spans(block) if v in own]
    if not hits:
        return None
    new_text = text
    for s, e, _v in reversed(hits):
        a, b = span[0] + s, span[0] + e
        # The last line of a block has its line end outside the block text.
        if e == len(block):
            b += 2 if new_text.startswith("\r\n", b) else 1 if new_text.startswith("\n", b) else 0
        new_text = new_text[:a] + new_text[b:]
    created = any(own[v] == "created" for _s, _e, v in hits)
    after = frontmatter_block(new_text)
    if created and after is not None and after[0] == after[1]:
        bom = BOM if new_text.startswith(BOM) else ""
        m = re.match(r"\ufeff?---[ \t]*\r?\n---[ \t]*(?:\r?\n|\Z)", new_text)
        if m is not None:
            return bom + new_text[m.end():], True
    return new_text, False


def plan_undo(vault: Path) -> UndoPlan | None:
    """Steps 1 to 3 of § H.1. None when no record exists."""
    vault = Path(vault).resolve()
    record_path, index_path = vault / RECORD_NAME, vault / INDEX_NAME
    _check_regular(record_path)
    _check_regular(index_path)
    record = read_record(record_path)
    if not record.exists:
        return None
    index_entries, index_raw = read_index(index_path)
    targets = []
    found: set[str] = set()
    links = link_notes = 0
    for path in discover_files(vault):
        if path.is_symlink() or not path.is_file():
            continue
        try:
            text = path.read_bytes().decode("utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        masked = strip_non_parseable(text)
        uses = sum(1 for m in INLINE_REF.finditer(masked) if m.group(2) in record.stamps)
        uses += sum(1 for m in DEFINITION.finditer(masked) if m.group(1) in record.stamps)
        if uses:
            links += uses
            link_notes += 1
        removed = _remove_ids(text, record.stamps)
        if removed is None:
            continue
        span = frontmatter_block(text)
        block = text[span[0]:span[1]]
        found.update(v for _s, _e, v in note_id_spans(block) if v in record.stamps)
        targets.append(UndoTarget(path, path.relative_to(vault).as_posix(), text,
                                  removed[0], removed[1]))
    return UndoPlan(vault, record, index_raw is not None, targets,
                    len(set(record.stamps) - found), links, link_notes,
                    (vault / RELATIONS_NAME).exists())


def execute_undo(plan: UndoPlan) -> list[tuple[str, str]]:
    """Steps 6 to 8 of § H.1. Returns the notes that could not be written."""
    unwritable = []
    for target in plan.targets:
        try:
            write_note(target.path, target.new_text)
        except OSError as exc:
            unwritable.append((target.rel, _one_line(str(exc))))
    if unwritable:
        return unwritable
    index_path = plan.vault / INDEX_NAME
    before = plan.record.header.get("index_before") if plan.record.header else None
    try:
        if plan.record.header is None:
            pass               # QA m2: the earlier state is unknown, so the index stays
        elif before is None:
            if plan.index_exists:
                index_path.unlink()
        else:
            _check_regular(index_path)
            _replace_file(index_path, before.encode("utf-8"), keep_times=False)
        plan.record.path.unlink()
    except OSError as exc:
        raise VaultWriteError(
            f"error: could not finish the undo: {_one_line(str(exc))}. "
            "Run pkms-ids --undo again."
        ) from exc
    return unwritable


# --- The CLI (sprint-14 § D) ---------------------------------------------------

app = typer.Typer(add_completion=False, help="Add a ULID id: to every note of a Markdown vault.")


def _interactive() -> bool:
    """The S12-9 guard: a prompt runs only when stdin and stdout are terminals."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _confirm(question: str) -> bool:
    try:
        answer = input(f"{question} [y/N]: ")
    except EOFError:
        typer.echo("")
        return False
    return answer.strip().lower() in ("y", "yes")


def _refuse_root(path: Path) -> str | None:
    if path == Path.home().resolve():
        return f"error: {_esc(path)} is your home folder. Give the folder that holds your notes."
    if path == Path(path.anchor):
        return f"error: {_esc(path)} is the file system root. Give the folder that holds your notes."
    return None


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"pkms-ids {__version__}")
        raise typer.Exit(0)


def _no_terminal(what: str) -> None:
    typer.echo(
        f"error: no terminal to ask y/N. Nothing was written. Use --yes to {what}, "
        "or --dry-run to preview.", err=True,
    )
    raise typer.Exit(2)


def _print_lists(r: StampResult) -> None:
    not_changed = len(r.unparsable) + len(r.unwritable)
    if not_changed:
        line = f"Not changed: {not_changed}."
        if r.unparsable:
            line += (" These notes have frontmatter with a format error, so they get no id"
                     " and no index entry.")
        typer.echo(line)
        for rel, message in r.unparsable:
            typer.echo(f"  ! {_esc(rel)}: {_esc(message)}")
        for rel, reason in r.unwritable:
            typer.echo(f"  ! {_esc(rel)}: could not write: {_esc(reason)}")
        if r.unparsable:
            typer.echo('  Fix: correct the line named above (put quotes around a value that holds'
                       ' ": "), then run pkms-ids again.')
        if r.unwritable:
            typer.echo("  Fix: check the folder permissions and the free space, then run"
                       " pkms-ids again.")
    if r.duplicates:
        typer.echo(f"Duplicate ids: {len(r.duplicates)} (reported, never fixed)")
        for key, first, other in r.duplicates:
            typer.echo(f"  ! duplicate id {_esc(key)}: {_esc(first)} <-> {_esc(other)}"
                       f" (index keeps {_esc(first)})")


def _print_preview(r: StampResult) -> None:
    typer.echo(f"Found {r.found} notes.")
    rows = [
        ("To stamp:", r.will_write_notes, "each gets one line: id: <ULID>"),
        ("Keep their id:", r.kept, f"{r.foreign} foreign: never changed"),
        ("Not changed:", len(r.unparsable), "listed below"),
        ("Skipped:", len(r.skipped), "symbolic links, special files and TOML frontmatter"),
    ]
    for label, count, note in rows:
        if count:
            typer.echo(f"  {label:<15}{count:>3}   ({note})")
    if r.folders:
        typer.echo("Folders: " + " · ".join(f"{_esc(name)} {n}" for name, n in r.folders))
    parts = []
    if r.will_write_notes:
        parts.append(f"{r.will_write_notes} notes")
    if r.will_write_record:
        parts.append(RECORD_NAME + ("" if r.record_exists else " (new)"))
    if r.will_write_index:
        parts.append(INDEX_NAME + ("" if r.index_exists else " (new)"))
    if parts:
        typer.echo("Will write: " + ", ".join(parts))
    if r.will_write_notes:
        typer.echo("pkms-ids --undo removes every line this run adds.")


def _print_report(r: StampResult) -> None:
    entries = len(r.manifest)
    typer.echo(f"Stamped: {r.stamped} · Kept: {r.kept} · Index: {entries} entries"
               f" ({entries - r.previous_entries:+d})")
    _print_lists(r)
    if r.record_path is not None and r.record_path.exists():
        typer.echo(f"Record: {_esc(r.record_path)}  (pkms-ids --undo reads it; do not delete it)")
    if r.index_path is not None and r.index_path.exists():
        typer.echo(f"Index:  {_esc(r.index_path)}")


def _strict_fails(r: StampResult) -> bool:
    return bool(r.unparsable or r.unwritable or r.duplicates)


def _run_stamp(vault: Path, *, dry_run: bool, yes: bool, strict: bool, verbose: bool) -> int:
    plan = plan_stamp(vault)
    r = plan.result
    if r.torn:
        typer.echo(f"warning: {RECORD_NAME} ends with a torn line (a crash during a write). "
                   "It is ignored and cut at the next write.", err=True)
    nothing = not (r.will_write_notes or r.will_write_record or r.will_write_index)
    if not nothing or dry_run:
        _print_preview(r)
    if dry_run or verbose:
        for mark, rel, key in r.previews:
            typer.echo(f"  {mark} {_esc(key)}  {_esc(rel)}")
    if nothing:
        typer.echo("")
        _print_report(r)
        return 1 if strict and _strict_fails(r) else 0
    if dry_run:
        _print_lists(r)
        typer.echo("[dry-run] Wrote nothing.")
        return 1 if strict and _strict_fails(r) else 0
    if not yes:
        if not _interactive():
            _no_terminal("stamp" if r.will_write_notes else "write the record and the index")
        question = (f"Add an id to {r.will_write_notes} notes?" if r.will_write_notes else
                    f"Write {RECORD_NAME} and {INDEX_NAME} (no note changes)?")
        if not _confirm(question):
            typer.echo("Cancelled. Nothing was written in the vault.")
            return 0
    result = execute_stamp(plan)
    typer.echo("")
    _print_report(result)
    return 1 if strict and _strict_fails(result) else 0


def _run_undo(vault: Path, *, dry_run: bool, yes: bool, verbose: bool) -> int:
    plan = plan_undo(vault)
    if plan is None:
        typer.echo(f"No record at {_esc(Path(vault) / RECORD_NAME)}. Nothing to undo.")
        return 0
    if plan.record.torn:
        typer.echo(f"warning: {RECORD_NAME} ends with a torn line (a crash during a write). "
                   "It is ignored.", err=True)
    targets = plan.targets
    dropped = sum(1 for t in targets if t.drops_block)
    typer.echo(f"Will remove the id: line from {len(targets)} notes "
               f"({dropped} of them lose the frontmatter block pkms-ids made).")
    if plan.not_found:
        typer.echo(f"Not found: {plan.not_found} ids (note deleted, moved to a dot folder, "
                   "or id changed). Nothing to do for them.")
    if plan.record.foreign:
        typer.echo(f"Foreign ids: {len(plan.record.foreign)}. Never touched.")
    if verbose:
        for t in targets:
            typer.echo(f"  - {_esc(t.rel)}")
    typer.echo("")
    typer.echo("Risk: links and tools that use these ids stop working.")
    if plan.links:
        typer.echo(f"  {plan.links} links in {plan.link_notes} notes use them ([text][ID] or"
                   " [ID]: path). They become broken links.")
    before = plan.record.header.get("index_before") if plan.record.header else None
    if plan.record.header is None:
        typer.echo(f"  {INDEX_NAME} stays: the record has no complete header, so its state"
                   " before pkms-ids is unknown.")
    elif before is None:
        typer.echo(f"  {INDEX_NAME} goes away (it did not exist before pkms-ids).")
    else:
        typer.echo(f"  {INDEX_NAME} goes back to its state before the first pkms-ids run"
                   f" ({_esc(plan.record.header.get('created'))}).")
        typer.echo("  Notes moved since then show as MANIFEST_DRIFT in pkms-lint;"
                   " pkms-lint --fix repairs the index.")
    if plan.relations:
        typer.echo(f"  {RELATIONS_NAME} exists: its edges use these ids.")
    typer.echo("  Any other tool that stored these ids (a relations file, a script, a bookmark)"
               " loses them.")
    typer.echo("pkms-ids --undo does not change your links. pkms-lint shows them after the undo.")
    if dry_run:
        typer.echo("[dry-run] Wrote nothing.")
        return 0
    if not yes:
        if not _interactive():
            _no_terminal("remove the ids")
        if not _confirm(f"Remove the id from {len(targets)} notes?"):
            typer.echo("Cancelled. Nothing was written in the vault.")
            return 0
    unwritable = execute_undo(plan)
    for rel, reason in unwritable:
        typer.echo(f"  ! {_esc(rel)}: could not write: {_esc(reason)}")
    if unwritable:
        typer.echo(f"Undo not complete: {len(unwritable)} notes could not be written. "
                   "Fix the cause and run pkms-ids --undo again.")
        return 3
    typer.echo(f"Removed the id: line from {len(targets)} notes. "
               f"{RECORD_NAME} is deleted.")
    typer.echo(f"The stored vault stays in {_esc(stored_vault_file())} (pkms-lint uses it). "
               "Delete that file to forget it.")
    return 0


@app.command()
def main(
    vault: Optional[Path] = typer.Argument(
        None, help="Vault root. Default: the stored vault."
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show what would change. Write nothing in the vault."),
    yes: bool = typer.Option(False, "-y", "--yes", help="Do not ask y/N. Needed to write with no terminal."),
    undo: bool = typer.Option(False, "--undo", help="Remove what pkms-ids wrote."),
    strict: bool = typer.Option(False, "--strict", help="Exit 1 on a note that cannot be read, parsed or written, or on a duplicate id."),
    remember: bool = typer.Option(False, "--remember", help="Store VAULT as the default vault of pkms-ids and pkms-lint."),
    verbose: bool = typer.Option(False, "--verbose", help="One line per note."),
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True, help="Print the version and exit."
    ),
) -> None:
    """Add a ULID id: to every note of a Markdown vault. --undo removes them."""
    try:
        typer.echo(f"pkms-ids {__version__}")
        root, _source = resolve_vault(vault, tool="pkms-ids", may_prompt=_interactive(),
                                      refuse=_refuse_root)
        if not root.is_dir():
            typer.echo(f"error: {_esc(root)} is not a folder.", err=True)
            raise typer.Exit(2)
        if remember and vault is not None:
            write_stored_vault(root)
            typer.echo(f"Vault stored in {_esc(stored_vault_file())} "
                       "(pkms-ids and pkms-lint use it).")
        typer.echo(f"Vault: {_esc(root)}")
        typer.echo("")
        if undo:
            code = _run_undo(root, dry_run=dry_run, yes=yes, verbose=verbose)
        else:
            code = _run_stamp(root, dry_run=dry_run, yes=yes, strict=strict, verbose=verbose)
    except PkmsIdsError as exc:
        typer.echo(exc.message, err=exc.exit_code != 0)
        raise typer.Exit(exc.exit_code)
    except KeyboardInterrupt:
        typer.echo("\nInterrupted. Each note write is atomic; the record stays valid.", err=True)
        raise typer.Exit(130)
    raise typer.Exit(code)


if __name__ == "__main__":
    app()
