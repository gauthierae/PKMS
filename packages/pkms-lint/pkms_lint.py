from __future__ import annotations

import json
import os
import posixpath
import re
import secrets
import stat
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Optional

import typer

INLINE_REF   = re.compile(r'\[([^\]]+)\]\[([^\]]+)\]')
DEFINITION   = re.compile(
    r'^\[([^\]]+)\]:\s+(?:<([^>]+)>|(\S+))(?:\s+"([^"]*)")?',
    re.MULTILINE,
)
# One block rule for pkms-lint and pkms-ids (sprint-14 § B.1). An optional BOM,
# LF or CRLF, a close on the last line with no line end, and an empty block.
FRONTMATTER  = re.compile(
    r"^\ufeff?---[ \t]*\r?\n(?:(.*?)\r?\n)??---[ \t]*(?:\r?\n|\Z)", re.DOTALL
)
# A top-level id line. The value is the source text of the scalar (§ B.1).
ID_KEY_LINE  = re.compile(r"^(?:id|\"id\"|'id')[ \t]*:[ \t]*(.*?)[ \t]*\r?$", re.MULTILINE)
ID_PATTERN   = re.compile(r'^[A-Z]-\d{4}$')
ULID_PATTERN = re.compile(r'^[0-9A-HJKMNP-TV-Z]{26}$')

FENCE        = re.compile(r'```.*?```', re.DOTALL)
INLINE_CODE  = re.compile(r'`[^`\n]+`')
OBS_COMMENT  = re.compile(r'%%.*?%%', re.DOTALL)
HTML_COMMENT = re.compile(r'<!--.*?-->', re.DOTALL)
WIKILINK     = re.compile(r'(!?)\[\[([^\[\]]+)\]\]')
# A Logseq block reference. It is detected and never resolved: no product in
# the suite models a block as an addressable unit.
BLOCK_REF    = re.compile(r'\(\(([0-9a-fA-F-]{20,})\)\)')
# A real extension, not any dot in a name. PurePosixPath("v1.2 notes").suffix
# is ".2 notes", which would skip a note as if it were an asset.
ASSET_EXT    = re.compile(r'\.[A-Za-z0-9]{1,5}$')
WIN_DRIVE    = re.compile(r'^[A-Za-z]:[\\/]')

STALE_PATH         = "STALE_PATH"
MISSING_DEF        = "MISSING_DEF"
UNKNOWN_ID         = "UNKNOWN_ID"
UNDEFINED_REF      = "UNDEFINED_REF"
BROKEN_WIKILINK    = "BROKEN_WIKILINK"
AMBIGUOUS_WIKILINK = "AMBIGUOUS_WIKILINK"

# Notices are informational. They never enter findings[] or counts, and they
# never change the exit code. README § Exit codes is a shipped contract.
CASE_MISMATCH      = "CASE_MISMATCH"
UNSUPPORTED_SYNTAX = "UNSUPPORTED_SYNTAX"


@dataclass
class Issue:
    failure: str
    key: str
    file: Path
    old: str | None
    new: str | None
    kind: str = "ref"
    line: int | None = None
    candidates: list[str] = field(default_factory=list)
    suggestions: list[str] = field(default_factory=list)
    embed: bool = False


@dataclass
class Notice:
    """Informational output. Never a finding, never part of the exit code."""
    kind: str
    key: str
    file: Path
    line: int
    candidates: list[str] = field(default_factory=list)
    detail: str | None = None


def strip_non_parseable(text: str) -> str:
    """Blank every region a link cannot live in.

    Each region becomes spaces of the same length, so an offset into this
    string still indexes the original text and line numbers stay true.
    """
    def blank(match: re.Match[str]) -> str:
        return " " * len(match.group(0))

    for pattern in (FRONTMATTER, FENCE, INLINE_CODE, OBS_COMMENT, HTML_COMMENT):
        text = pattern.sub(blank, text)
    return text


# --- Library contract, stable within 0.5.x (sprint-14 § B.1) -----------------

def frontmatter_block(text: str) -> tuple[int, int] | None:
    """The offsets of the text between the two `---` lines, or None.

    An empty block gives (o, o), where o is the offset after the opening line.
    """
    m = FRONTMATTER.match(text)
    if m is None:
        return None
    if m.group(1) is None:
        opening = re.match(r"\ufeff?---[ \t]*\r?\n", text)
        return (opening.end(), opening.end())
    return (m.start(1), m.end(1))


def _id_value(raw: str) -> str:
    """The source text of an id scalar: one comment and one pair of quotes removed."""
    if raw[:1] in ("'", '"'):
        q = raw[0]
        for i in range(1, len(raw)):
            if raw[i] == q and re.fullmatch(r"[ \t]*(?:#.*)?", raw[i + 1:]):
                raw = raw[: i + 1]
                break
    else:
        comment = re.search(r"[ \t]#", raw)
        if comment:
            raw = raw[: comment.start()].rstrip(" \t")
    if len(raw) >= 2 and raw[0] == raw[-1] and raw[0] in ("'", '"'):
        raw = raw[1:-1]
    return raw


def note_id_spans(block: str) -> list[tuple[int, int, str]]:
    """Each top-level id line: (line start, end after its line end, id value)."""
    spans = []
    for m in ID_KEY_LINE.finditer(block):
        end = m.end()
        if block.startswith("\n", end):
            end += 1
        spans.append((m.start(), end, _id_value(m.group(1))))
    return spans


def note_ids(block: str) -> list[str]:
    """The id values of note_id_spans(block), in file order."""
    return [value for _, _, value in note_id_spans(block)]


def _block_text(text: str) -> str | None:
    span = frontmatter_block(text)
    return None if span is None else text[span[0]:span[1]]


def _escape(text: str) -> str:
    """Escape C0, DEL and C1 characters for a terminal (sprint-14 § E.4)."""
    return re.sub(
        r"[\x00-\x1f\x7f-\x9f]", lambda m: f"\\x{ord(m.group(0)):02x}", text
    )


@dataclass
class IdStats:
    no_frontmatter: int = 0
    no_id: int = 0
    duplicates: int = 0
    duplicate_detail: list[tuple[str, str, str]] = field(default_factory=list)


def _is_pkms_id(key: str) -> bool:
    return bool(ID_PATTERN.match(key) or ULID_PATTERN.match(key))


def discover_files(vault: Path) -> list[Path]:
    files = []
    for f in vault.rglob("*.md"):
        parts = f.relative_to(vault).parts
        if any(p.startswith(".") for p in parts) or "node_modules" in parts:
            continue
        # Logseq backs up every edited note under logseq/bak/, a folder with no
        # dot. Match the pair, so a user folder named bak/ keeps its notes.
        if any(a == "logseq" and b == "bak" for a, b in zip(parts, parts[1:])):
            continue
        files.append(f)
    return sorted(files)


def build_manifest(vault: Path, md_files: list[Path]) -> tuple[dict[str, str], IdStats]:
    manifest: dict[str, str] = {}
    stats = IdStats()
    for f in md_files:
        rel = f.relative_to(vault).as_posix()
        try:
            text = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        block = _block_text(text)
        if block is None:
            stats.no_frontmatter += 1
            continue
        found = [value for value in note_ids(block) if value]
        if not found:
            stats.no_id += 1
            continue
        key = found[0]
        if key in manifest:
            stats.duplicates += 1
            stats.duplicate_detail.append((key, rel, manifest[key]))
            continue
        manifest[key] = rel
    return manifest, stats


def _encode_path(rel: str) -> str:
    return f"<{rel}>" if " " in rel else rel


def _canon_relpath(target: Path, from_file: Path) -> str:
    # A link path is POSIX on each platform: Windows relpath gives a backslash.
    return _encode_path(Path(os.path.relpath(target, from_file.parent)).as_posix())


def scan_file(file: Path, vault: Path, manifest: dict[str, str]) -> list[Issue]:
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    # The same mask the wikilink parse uses. A [a][b] inside a code span is
    # not a link in CommonMark, so it must not be a finding here either.
    body = strip_non_parseable(text)
    # Keep the first occurrence of each key so every finding carries a line.
    # Masking preserves offsets, so the count runs against the original text.
    inline_keys: dict[str, int] = {}
    for m in INLINE_REF.finditer(body):
        inline_keys.setdefault(m.group(2), text[: m.start()].count("\n") + 1)
    defined: dict[str, tuple[str, str | None]] = {
        m.group(1): (m.group(2) or m.group(3), m.group(4))
        for m in DEFINITION.finditer(body)
    }
    issues: list[Issue] = []
    for key in sorted(inline_keys):
        line = inline_keys[key]
        if not _is_pkms_id(key):
            # A non-PKMS key with a definition is legal Markdown, so it stays
            # silent. Without one it points at nothing and was invisible before.
            if key not in defined:
                issues.append(Issue(UNDEFINED_REF, key, file, None, None, line=line))
            continue
        if key not in manifest:
            issues.append(Issue(UNKNOWN_ID, key, file, None, None, line=line))
        elif key not in defined:
            new_path = _canon_relpath(vault / manifest[key], file)
            issues.append(Issue(MISSING_DEF, key, file, None, new_path, line=line))
        else:
            def_path, _ = defined[key]
            try:
                resolved = (file.parent / def_path).resolve()
                vault_rel = resolved.relative_to(vault.resolve()).as_posix()
            except (ValueError, OSError):
                vault_rel = ""
            if vault_rel != manifest[key]:
                new_path = _canon_relpath(vault / manifest[key], file)
                issues.append(Issue(STALE_PATH, key, file, def_path, new_path, line=line))
    return issues


def _stem(rel: str) -> str:
    """Case-preserving. The resolution match: Archive.md and archive.md are two files."""
    name = rel.rsplit("/", 1)[-1]
    return name[:-3] if name.endswith(".md") else name


def _stem_fold(rel: str) -> str:
    """Case-folded. The suggestion engine and the case-only notice use it."""
    return _stem(rel).lower()


def _escapes_vault(target: str) -> bool:
    """Port of safeResolveUnderVault. An escaping target is never resolved."""
    if target.startswith("/") or WIN_DRIVE.match(target):
        return True
    normalized = posixpath.normpath(target)
    return normalized == ".." or normalized.startswith("../")


def _edit_distance(a: str, b: str) -> int:
    if a == b:
        return 0
    previous = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        current = [i]
        for j, cb in enumerate(b, 1):
            cost = 0 if ca == cb else 1
            current.append(min(previous[j] + 1, current[j - 1] + 1, previous[j - 1] + cost))
        previous = current
    return previous[len(b)]


def suggest_names(target: str, rel_paths: list[str], limit: int = 3) -> list[str]:
    stem = _stem_fold(target)
    if not stem:
        return []
    threshold = max(3, len(stem) // 2)
    scored = []
    for rel in rel_paths:
        candidate = _stem_fold(rel)
        # The distance cannot fall under the threshold when the lengths differ
        # by more than it, so skip the O(n*m) comparison entirely.
        if abs(len(candidate) - len(stem)) > threshold:
            continue
        distance = _edit_distance(stem, candidate)
        if 0 < distance <= threshold:
            scored.append((distance, rel))
    scored.sort()
    return [rel for _, rel in scored[:limit]]


def scan_wikilinks(
    file: Path, vault: Path, rel_paths: list[str]
) -> tuple[list[Issue], list[Notice], int]:
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return [], [], 0
    masked = strip_non_parseable(text)
    issues: list[Issue] = []
    notices: list[Notice] = []
    assets_skipped = 0
    for match in WIKILINK.finditer(masked):
        embed = match.group(1) == "!"
        inner = match.group(2)
        # An alias is display text only; a fragment is a heading or a block id.
        # Neither is validated in 0.3.x.
        target = inner.split("|", 1)[0].split("#", 1)[0].strip()
        if not target:
            continue
        if ASSET_EXT.search(target) and not target.lower().endswith(".md"):
            assets_skipped += 1
            continue
        line = text[: match.start()].count("\n") + 1
        if _escapes_vault(target):
            issues.append(Issue(BROKEN_WIKILINK, target, file, None, None,
                                kind="wikilink", line=line, embed=embed))
            continue
        normalized = target[:-3] if target.endswith(".md") else target
        exact = [r for r in rel_paths if (r[:-3] if r.endswith(".md") else r) == normalized]
        if exact:
            continue
        # Case-sensitive: a case-sensitive resolver never confuses two files
        # whose names differ only in case (D-INTEROP-004).
        matches = sorted(r for r in rel_paths if _stem(r) == _stem(normalized))
        if len(matches) == 1:
            continue
        if matches:
            issues.append(Issue(AMBIGUOUS_WIKILINK, target, file, None, None,
                                kind="wikilink", line=line, candidates=matches, embed=embed))
            continue
        folded = sorted(r for r in rel_paths if _stem_fold(r) == _stem_fold(normalized))
        if len(folded) == 1:
            # One file differs only in case. The notice replaces the finding;
            # both together would raise the exit code through the back door.
            notices.append(Notice(CASE_MISMATCH, target, file, line, candidates=folded))
        elif folded:
            # A case-insensitive resolver has two or more candidates. That
            # ambiguity is real: surface every candidate, never guess.
            issues.append(Issue(AMBIGUOUS_WIKILINK, target, file, None, None,
                                kind="wikilink", line=line, candidates=folded, embed=embed))
        else:
            issues.append(Issue(BROKEN_WIKILINK, target, file, None, None,
                                kind="wikilink", line=line,
                                suggestions=suggest_names(normalized, rel_paths), embed=embed))
    return issues, notices, assets_skipped


def scan_block_refs(file: Path, vault: Path) -> list[Notice]:
    """Detect Logseq ((uuid)) block references. Resolve nothing."""
    try:
        text = file.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError):
        return []
    # The wikilink mask: a ((uuid)) in a code span is documentation.
    masked = strip_non_parseable(text)
    return [
        Notice(UNSUPPORTED_SYNTAX, m.group(1), file, text[: m.start()].count("\n") + 1)
        for m in BLOCK_REF.finditer(masked)
    ]


def _apply_fixes(issues: list[Issue], text: str) -> str:
    for issue in [i for i in issues if i.failure == STALE_PATH]:
        title = None
        for m in DEFINITION.finditer(text):
            if m.group(1) == issue.key:
                title = m.group(4)
                break
        replacement = f'[{issue.key}]: {issue.new}'
        if title:
            replacement += f' "{title}"'
        text = re.compile(
            rf'^\[{re.escape(issue.key)}\]:.*$', re.MULTILINE
        ).sub(replacement, text, count=1)

    for issue in [i for i in issues if i.failure == MISSING_DEF]:
        if not text.endswith('\n'):
            text += '\n'
        text += f'[{issue.key}]: {issue.new}\n'

    return text


_NOFOLLOW = getattr(os, "O_NOFOLLOW", 0)


def _atomic_write(file: Path, text: str) -> None:
    """Temp file with a random name, O_EXCL | O_NOFOLLOW, then os.replace (§ G.4)."""
    data = text.encode("utf-8")
    for _ in range(5):
        tmp = file.with_name(f".pkms-lint-{secrets.token_hex(8)}.tmp")
        try:
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | _NOFOLLOW, 0o644)
        except FileExistsError:
            continue
        break
    else:
        raise OSError(f"no free temp name next to {file}")
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        os.replace(tmp, file)
    except BaseException:
        tmp.unlink(missing_ok=True)
        raise


def _is_unsafe(path: Path) -> bool:
    """True for a symbolic link or anything that is not a regular file."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return False
    return not stat.S_ISREG(st.st_mode)


# --- The stored vault (sprint-14 § C). Library contract, stable within 0.5.x ---

class StoredVaultError(Exception):
    """vault.json exists and does not parse, or has a bad shape."""


def stored_vault_file() -> Path:
    """The path of vault.json. The file can be absent."""
    if os.environ.get("PKMS_CONFIG_DIR"):
        folder = Path(os.environ["PKMS_CONFIG_DIR"])
    elif os.name == "nt" and os.environ.get("APPDATA"):
        folder = Path(os.environ["APPDATA"]) / "pkms"
    elif os.environ.get("XDG_CONFIG_HOME"):
        folder = Path(os.environ["XDG_CONFIG_HOME"]) / "pkms"
    else:
        folder = Path.home() / ".config" / "pkms"
    return folder / "vault.json"


def read_stored_vault() -> Path | None:
    """The stored vault, or None when vault.json is absent."""
    path = stored_vault_file()
    try:
        raw = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    except (OSError, UnicodeDecodeError) as exc:
        raise StoredVaultError(str(exc)) from exc
    try:
        data = json.loads(raw)
    except ValueError as exc:
        raise StoredVaultError(str(exc)) from exc
    if not (isinstance(data, dict) and data.get("schema") == 1
            and isinstance(data.get("vault"), str)):
        raise StoredVaultError('expected {"schema": 1, "vault": "<path>"}')
    return Path(data["vault"])


def write_stored_vault(vault: Path) -> None:
    """Store the vault as an absolute, resolved path. The write is atomic."""
    path = stored_vault_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    resolved = vault.expanduser().resolve()
    _atomic_write(path, json.dumps({"schema": 1, "vault": str(resolved)}) + "\n")


def _interactive() -> bool:
    """The S12-9 guard. A prompt never runs without it (§ C.1)."""
    return sys.stdin.isatty() and sys.stdout.isatty()


def _stop(message: str) -> None:
    typer.echo(message, err=True)
    raise typer.Exit(2)


def _ask(prompt: str) -> str | None:
    """One line from the user. None at end of input. Ctrl-C goes to the caller."""
    try:
        return input(prompt)
    except EOFError:
        typer.echo("")
        return None


def resolve_vault(
    arg: Path | None,
    *,
    tool: str,
    may_prompt: bool,
    refuse: Callable[[Path], str | None] | None = None,
) -> tuple[Path, str]:
    """Return (vault, source). Source is "argument", "stored" or "asked".

    Stops with exit 2 (typer.Exit) when no vault resolves. A path that refuse()
    rejects is never stored.
    """
    def refused(path: Path) -> str | None:
        return refuse(path) if refuse is not None else None

    if arg is not None:
        vault = arg.expanduser().resolve()
        message = refused(vault)
        if message:
            _stop(message)
        return vault, "argument"

    file = stored_vault_file()
    try:
        stored = read_stored_vault()
    except StoredVaultError as exc:
        _stop(f"error: {file} does not parse ({exc}). Fix or delete this file.")
    gone = None
    if stored is not None:
        if stored.is_dir():
            message = refused(stored)
            if message:
                _stop(message)
            return stored, "stored"
        gone = f"The stored vault {_escape(str(stored))} does not exist."

    if not may_prompt:
        if gone:
            _stop(f"error: {gone}")
        _stop(
            "error: no vault given and no vault stored.\n"
            f"       Run `{tool}` once in a terminal, or pass the vault path: {tool} ~/notes"
        )
    if gone:
        typer.echo(gone)
    for _ in range(3):
        answer = _ask("No vault is stored yet. Type the path of your notes folder: ")
        if answer is None or not answer.strip():
            _stop("error: no vault given. Nothing was stored.")
        candidate = Path(answer.strip()).expanduser().resolve()
        if not candidate.is_dir():
            typer.echo(f"{_escape(str(candidate))} is not a folder.")
            continue
        message = refused(candidate)
        if message:
            typer.echo(message)
            continue
        write_stored_vault(candidate)
        typer.echo(f"Vault stored in {file} (pkms-ids and pkms-lint use it).")
        return candidate, "asked"
    _stop("error: three wrong answers. Nothing was stored.")
    raise AssertionError("unreachable")


def _read_index(path: Path, tool: str) -> dict[str, str]:
    """A JSON object of strings, else exit 2 (sprint-14 § J.3, round 3: m6)."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        data = None
    if not (isinstance(data, dict) and all(
        isinstance(k, str) and isinstance(v, str) for k, v in data.items()
    )):
        _stop(f"error: {path} has an unknown index format. Update {tool}.")
    return data


MANIFEST_DRIFT = "MANIFEST_DRIFT"


def manifest_drift(
    vault: Path, md_files: list[Path], mdata: dict[str, str]
) -> list[Issue]:
    """Each manifest entry whose file does not carry its id (sprint-14 § J.3)."""
    path_ids: dict[str, list[str]] = {}
    id_paths: dict[str, list[str]] = {}
    for f in md_files:
        rel = f.relative_to(vault).as_posix()
        try:
            block = _block_text(f.read_text(encoding="utf-8"))
        except (OSError, UnicodeDecodeError):
            continue
        ids = note_ids(block) if block is not None else []
        path_ids[rel] = ids
        if len(ids) == 1 and ids[0]:
            id_paths.setdefault(ids[0], []).append(rel)
    drift = []
    for key, path in mdata.items():
        if path_ids.get(path) == [key]:
            continue
        found = id_paths.get(key, [])
        new_path = found[0] if len(found) == 1 else None
        drift.append(Issue(MANIFEST_DRIFT, key, vault / path, path, new_path, kind="manifest"))
    return drift


def _index_text(mdata: dict[str, str]) -> str:
    """The index format of sprint-14 § E.3: sorted path order, indent 2."""
    ordered = dict(sorted(mdata.items(), key=lambda kv: (kv[1], kv[0])))
    return json.dumps(ordered, indent=2, ensure_ascii=False) + "\n"


__version__ = "0.5.0"

app = typer.Typer(help="Find broken links in a Markdown vault.")


def _version_callback(value: bool) -> None:
    if value:
        typer.echo(f"pkms-lint {__version__}")
        raise typer.Exit(0)


@app.command()
def main(
    vault: Optional[Path] = typer.Argument(
        None, help="Vault root directory (default: the stored vault)"
    ),
    manifest: Optional[Path] = typer.Option(
        None, "--manifest", help="Manifest path (default: <vault>/.pkms-index.json)"
    ),
    fix: bool = typer.Option(False, "--fix", help="Repair STALE_PATH and MISSING_DEF issues"),
    dry_run: bool = typer.Option(
        False, "--dry-run", help="Show what would change; write nothing"
    ),
    json_out: bool = typer.Option(False, "--json", help="JSON output"),
    show_duplicates: bool = typer.Option(
        False, "--show-duplicates", help="Print one warning line per duplicate id"
    ),
    version: bool = typer.Option(
        False, "--version", callback=_version_callback, is_eager=True,
        help="Print the version and exit"
    ),
) -> None:
    vault, vault_source = resolve_vault(
        vault, tool="pkms-lint", may_prompt=_interactive() and not json_out
    )
    if not vault.is_dir():
        typer.echo(f"Error: vault '{vault}' is not a directory", err=True)
        raise typer.Exit(2)

    md_files = discover_files(vault)
    scanned, stats = build_manifest(vault, md_files)

    mdata: dict[str, str]
    manifest_file: Path | None = None
    if manifest is not None:
        manifest_file = manifest.absolute()
        manifest_path = manifest.resolve()
        if not manifest_path.is_file():
            typer.echo(f"Error: manifest '{manifest_path}' not found", err=True)
            raise typer.Exit(2)
        mdata = _read_index(manifest_path, "pkms-lint")
        manifest_source = "explicit"
        index_label = f"index: {manifest_path}"
        manifest_name = str(manifest_path)
    elif (vault / ".pkms-index.json").is_file():
        manifest_file = vault / ".pkms-index.json"
        mdata = _read_index(manifest_file, "pkms-lint")
        manifest_source = "file"
        index_label = "index: .pkms-index.json"
        manifest_name = ".pkms-index.json"
    else:
        mdata = scanned
        manifest_source = "scan"
        index_label = "index: built by scan (no .pkms-index.json)"
        manifest_name = ""
    # --fix may rewrite the manifest: never through a link (sprint-14 § G.4 item 5).
    if fix and manifest_file is not None and _is_unsafe(manifest_file):
        _stop(
            f"error: {manifest_file} is a symbolic link (or not a regular file). "
            "pkms-lint does not write through it. Nothing was written."
        )

    drift: list[Issue] = []
    if manifest_source != "scan":
        drift = manifest_drift(vault, md_files, mdata)
        # The disk wins for the rest of the run, also without --fix.
        for issue in drift:
            if issue.new is None:
                del mdata[issue.key]
            else:
                mdata[issue.key] = issue.new

    if not json_out:
        source_label = "" if vault_source == "argument" else f"vault: {vault_source} — "
        typer.echo(
            f"pkms-lint {__version__} — {len(md_files)} files — {source_label}{index_label}"
        )

    rel_paths = [f.relative_to(vault).as_posix() for f in md_files]
    all_issues: list[Issue] = []
    all_notices: list[Notice] = []
    assets_skipped = 0
    for f in md_files:
        all_issues.extend(scan_file(f, vault, mdata))
        wiki, wiki_notices, skipped_here = scan_wikilinks(f, vault, rel_paths)
        all_issues.extend(wiki)
        all_notices.extend(wiki_notices)
        all_notices.extend(scan_block_refs(f, vault))
        assets_skipped += skipped_here

    all_issues.sort(key=lambda i: (
        i.file.relative_to(vault).as_posix(), i.line or 0, i.failure, i.key
    ))
    all_notices.sort(key=lambda n: (
        n.file.relative_to(vault).as_posix(), n.line, n.kind, n.key
    ))
    by_file: dict[Path, list[Issue]] = {}
    for issue in all_issues:
        by_file.setdefault(issue.file, []).append(issue)

    fixed: set[tuple[Path, str]] = set()
    if fix and not dry_run:
        for file, issues in by_file.items():
            fixable = [i for i in issues if i.failure in (STALE_PATH, MISSING_DEF)]
            if not fixable:
                continue
            text = file.read_text(encoding="utf-8")
            new_text = _apply_fixes(fixable, text)
            if new_text != text:
                _atomic_write(file, new_text)
                for i in fixable:
                    fixed.add((i.file, i.key))
        # A moved entry gets its new path; an entry on no file is removed.
        if drift and manifest_file is not None:
            _atomic_write(manifest_file, _index_text(mdata))
            for i in drift:
                fixed.add((i.file, i.key))

    counts = {
        STALE_PATH: 0, MISSING_DEF: 0, UNKNOWN_ID: 0,
        UNDEFINED_REF: 0, BROKEN_WIKILINK: 0, AMBIGUOUS_WIKILINK: 0,
        MANIFEST_DRIFT: len(drift),
    }
    for issue in all_issues:
        counts[issue.failure] += 1

    def rel_of(issue: Issue) -> str:
        return issue.old if issue.kind == "manifest" else issue.file.relative_to(vault).as_posix()

    if json_out:
        findings = [
            {
                "file": rel_of(issue),
                "kind": issue.kind,
                "key": issue.key,
                "failure": issue.failure,
                "line": issue.line,
                "old_path": issue.old,
                "new_path": issue.new,
                "candidates": issue.candidates,
                "suggestions": issue.suggestions,
                "embed": issue.embed,
                "fixed": (issue.file, issue.key) in fixed,
            }
            for issue in drift + all_issues
        ]
        typer.echo(json.dumps({
            "tool": "pkms-lint",
            "version": __version__,
            "schema": 1,
            "vault": str(vault),
            "manifest_source": manifest_source,
            "files_scanned": len(md_files),
            "assets_skipped": assets_skipped,
            "notes_without_frontmatter": stats.no_frontmatter,
            "notes_without_id": stats.no_id,
            "duplicate_ids": stats.duplicates,
            "counts": counts,
            "findings": findings,
            "notices": [
                {
                    "notice": n.kind,
                    "file": n.file.relative_to(vault).as_posix(),
                    "line": n.line,
                    "key": n.key,
                    "candidates": n.candidates,
                    "detail": n.detail,
                }
                for n in all_notices
            ],
        }, indent=2))
    else:
        if by_file or drift:
            typer.echo("")
        if drift:
            typer.echo(_escape(manifest_name))
            for issue in drift:
                target = f"disk: {_escape(issue.new)}" if issue.new else "on no file"
                tag = "  [fixed]" if (issue.file, issue.key) in fixed else ""
                typer.echo(
                    f"  MANIFEST_DRIFT  {_escape(issue.key)}  index: {_escape(issue.old)}"
                    f"  →  {target}{tag}"
                )
        for file, issues in by_file.items():
            typer.echo(file.relative_to(vault).as_posix())
            for issue in issues:
                was_fixed = (issue.file, issue.key) in fixed
                tag = "  [fixed]" if was_fixed else ""
                if issue.failure == STALE_PATH:
                    typer.echo(f"  STALE_PATH   {issue.key}  old: {issue.old}  →  new: {issue.new}{tag}")
                elif issue.failure == MISSING_DEF:
                    typer.echo(f"  MISSING_DEF  {issue.key}  inject: {issue.new}{tag}")
                elif issue.failure == UNDEFINED_REF:
                    typer.echo(f"  UNDEFINED_REF  {issue.key}  no definition, no manifest entry")
                elif issue.failure == BROKEN_WIKILINK:
                    hint = (
                        f"  did you mean: {', '.join(issue.suggestions)}"
                        if issue.suggestions else ""
                    )
                    typer.echo(f"  {issue.line}  BROKEN_WIKILINK      {issue.key}{hint}")
                elif issue.failure == AMBIGUOUS_WIKILINK:
                    typer.echo(
                        f"  {issue.line}  AMBIGUOUS_WIKILINK   {issue.key}"
                        f"  matches: {', '.join(issue.candidates)}"
                    )
                else:
                    typer.echo(f"  UNKNOWN_ID   {issue.key}  not in manifest")

    if not json_out:
        fixed_count = len(fixed)
        # A drift fix is in `fixed` too, so drift counts as fixable (QA m1).
        fixable_total = counts[STALE_PATH] + counts[MISSING_DEF] + counts[MANIFEST_DRIFT]
        skipped = (
            fixable_total - fixed_count + counts[UNKNOWN_ID] + counts[UNDEFINED_REF]
        )
        summary = (
            f"\nSummary: {counts[STALE_PATH]} STALE_PATH · "
            f"{counts[MISSING_DEF]} MISSING_DEF · "
            f"{counts[UNKNOWN_ID]} UNKNOWN_ID · "
            f"{counts[UNDEFINED_REF]} UNDEFINED_REF ·\n"
            f"         {counts[BROKEN_WIKILINK]} BROKEN_WIKILINK · "
            f"{counts[AMBIGUOUS_WIKILINK]} AMBIGUOUS_WIKILINK"
        )
        if drift:
            summary += f" · {len(drift)} MANIFEST_DRIFT"
        if fix or dry_run:
            summary += f"  ({fixed_count} fixed, {skipped} skipped)"
        typer.echo(summary)
        if assets_skipped:
            typer.echo(
                f"{assets_skipped} asset embeds not checked "
                f"(pkms-lint indexes Markdown only)."
            )
        _report_notices(all_notices, vault)
        _report_id_stats(stats, show_duplicates)

    # The exit code reads findings alone. Never add all_notices here:
    # a notice that fails a CI job breaks the README § Exit codes contract.
    if all_issues or drift:
        raise typer.Exit(1)


def _report_notices(notices: list[Notice], vault: Path) -> None:
    if not notices:
        return
    typer.echo("")
    typer.echo("Notices (informational — these never change the exit code):")
    current = None
    for n in notices:
        rel = n.file.relative_to(vault).as_posix()
        if rel != current:
            typer.echo(f"  {rel}")
            current = rel
        if n.kind == CASE_MISMATCH:
            typer.echo(
                f"    {n.line}  CASE_MISMATCH        {n.key}"
                f"  differs only in case from: {', '.join(n.candidates)}"
            )
        else:
            typer.echo(
                f"    {n.line}  UNSUPPORTED_SYNTAX   (({n.key}))"
                f"  Logseq block reference — detected, not resolved"
            )


def _report_id_stats(stats: IdStats, show_duplicates: bool) -> None:
    lines = []
    if stats.no_frontmatter:
        noun = "note carries" if stats.no_frontmatter == 1 else "notes carry"
        lines.append(f"{stats.no_frontmatter} {noun} no frontmatter block.")
    if stats.no_id:
        noun = "note carries" if stats.no_id == 1 else "notes carry"
        lines.append(f"{stats.no_id} {noun} frontmatter with no id: field.")
    if stats.duplicates:
        noun = "duplicate id" if stats.duplicates == 1 else "duplicate ids"
        lines.append(
            f"{stats.duplicates} {noun} (first file in sorted order kept)."
        )
    if not lines:
        return
    typer.echo("")
    for line in lines:
        typer.echo(line)

    if not stats.duplicates:
        return
    listing = show_duplicates
    # A prompt on a pipe or in CI would hang the run, so only a terminal is asked.
    if not listing and sys.stdin.isatty() and sys.stdout.isatty():
        answer = typer.prompt("List them? [y/N]", default="N", show_default=False)
        listing = answer.strip().lower() == "y"
    if listing:
        for key, duplicate, kept in stats.duplicate_detail:
            typer.echo(f"warning: duplicate id {key} in {duplicate} (kept {kept})")


if __name__ == "__main__":
    app()
