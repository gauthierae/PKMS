# pkms-lint

Find broken links in a Markdown vault. Wikilinks and reference-style ID links.

Point it at any folder of Markdown files. It reads `[[Wikilinks]]` the way Obsidian, Logseq, Foam and
Dendron write them, and it also reads the reference-style `[text][KEY]` form. It needs no index file,
no plugin, and no configuration. It never writes to your notes unless you pass `--fix`.

## Install

```sh
pipx install pkms-lint
```

Or, inside a virtual environment:

```sh
pip install pkms-lint
```

Requires Python 3.11 or later. The only dependency is [Typer](https://typer.tiangolo.com/).

## Use

```sh
pkms-lint ~/my-vault                 # human-readable report
pkms-lint ~/my-vault --json          # machine-readable report
pkms-lint ~/my-vault --fix           # repair the fixable kinds
pkms-lint ~/my-vault --fix --dry-run # show the repairs, write nothing
pkms-lint                            # the stored vault (see below)
```

**The vault argument is optional.** With no argument, `pkms-lint` uses the vault that `pkms-ids` stored
in `vault.json` (`~/.config/pkms/`, `%APPDATA%\pkms\` on Windows, or `$PKMS_CONFIG_DIR`). The first line
of the report then says `vault: stored`. With no stored vault and a terminal, it asks for the path and
stores it. With no terminal (or with `--json`) it never asks: it stops with exit 2. An explicit vault
argument always wins and is never stored.

Example output:

```
pkms-lint 0.5.0 — 5 files — index: built by scan (no .pkms-index.json)

notes/index.md
  2  BROKEN_WIKILINK      Ghost note  did you mean: notes/Ghost notes.md
  3  AMBIGUOUS_WIKILINK   Archive  matches: notes/Archive.md, notes/old/Archive.md

Summary: 0 STALE_PATH · 0 MISSING_DEF · 0 UNKNOWN_ID · 0 UNDEFINED_REF ·
         1 BROKEN_WIKILINK · 1 AMBIGUOUS_WIKILINK

5 notes carry no frontmatter block.
```

### What it reports

| Code | Meaning | Example | Fixable |
|---|---|---|---|
| `BROKEN_WIKILINK` | The target matches no file | `[[Ghost note]]` and no such note exists | no |
| `AMBIGUOUS_WIKILINK` | Two or more files match the target | `[[Archive]]` with `notes/Archive.md` and `notes/old/Archive.md` | no |
| `UNDEFINED_REF` | An inline reference with no definition anywhere | `[text][nope]` and no `[nope]: …` line | no |
| `STALE_PATH` | The definition points somewhere other than the indexed path | `[K-0001]: old/note.md` while the index says `new/note.md` | **yes** |
| `MISSING_DEF` | An inline reference whose key is indexed but undefined in the file | `[text][K-0001]` with no `[K-0001]: …` line | **yes** |
| `UNKNOWN_ID` | The key looks like an id but is absent from the index | `[text][K-9999]` with no such entry | no |
| `MANIFEST_DRIFT` | An index entry whose file does not carry its id | the index says `b.md`, the note moved to `sub/b.md` | **yes** when one file carries the id |

**`MANIFEST_DRIFT`.** With an index file, each entry must point to a scanned file whose frontmatter holds
exactly that id. When the note moved, the report gives the new path; when no file carries the id, it
says `on no file`. The disk wins for the rest of the run, so a link to a moved note is not reported as
`STALE_PATH`. `--fix` rewrites the index: a moved entry gets its new path, an entry on no file goes.
**This is the only time `pkms-lint` writes the index.** It never writes through a symbolic link.
An index that is not a JSON object of strings (a format of a later version) stops it with exit 2.

A reference key that **has** a definition is correct Markdown and is never reported. `[docs][python-docs]`
with a matching `[python-docs]: https://…` line stays silent.

### The index

`pkms-lint` needs a map from id to path only for the three reference-style codes. It finds one in three
ways, and the first line of every report says which:

| Line | Meaning |
|---|---|
| `index: built by scan` | No index file. Ids were read from the `id:` field in each note's frontmatter. |
| `index: .pkms-index.json` | An index file was found in the vault root. |
| `index: <path>` | You passed `--manifest <path>`. |

A vault with no ids at all works. The report ends with up to three count lines that describe it:

```
12 notes carry no frontmatter block.
3 notes carry frontmatter with no id: field.
2 duplicate ids (first file in sorted order kept).
```

These are **counts, not problems**. They never change the exit code. Most Markdown vaults have no ids
and that is fine — the wikilink checks do not need them. Add `--show-duplicates` to name each duplicate.

## Notices

Two conditions are not problems, but you must know about them. `pkms-lint` reports each one as a notice
below the summary:

```
Notices (informational — these never change the exit code):
  notes/index.md
    1  CASE_MISMATCH        archive  differs only in case from: notes/Archive.md
    4  UNSUPPORTED_SYNTAX   ((0195f2a1-4b3c-7d8e-9f01-23456789abcd))  Logseq block reference — detected, not resolved
```

| Notice | Meaning |
|---|---|
| `CASE_MISMATCH` | The target matches no file with its case, but one file matches when case is ignored. A case-insensitive tool (Obsidian, macOS) opens it. A case-sensitive reader does not resolve this link. |
| `UNSUPPORTED_SYNTAX` | A Logseq block reference `((uuid))`. It addresses a block inside a note, and `pkms-lint` does not model blocks. |

Notices are **not findings**. They never enter `findings` or `counts`, and they never change the exit code.
A target that matches two or more files when case is ignored is still an `AMBIGUOUS_WIKILINK`. The match
is case-sensitive, so `Archive.md` and `archive.md` are two different files, and `[[Archive]]` resolves to
the first one only.

## What it does not do

- **It never repairs a wikilink.** `--fix` touches `STALE_PATH` and `MISSING_DEF` only.
- **It does not validate a heading or a block id.** `[[Note#Heading]]` and `[[Note#^abc]]` are checked
  on `Note` alone.
- **It does not check non-Markdown embeds.** `![[diagram.png]]` is counted and skipped, never reported
  broken.
- **It does not score your vault.** No orphan detection, no staleness, no connectivity score.
- **It reads YAML frontmatter only.** Logseq writes properties as `id:: <uuid>` in the first block
  rather than in a `---` block, so a Logseq note counts under "no frontmatter block". That affects the
  count lines only; it never produces a finding. A Logseq block reference, `((uuid))`, is detected and
  reported as an `UNSUPPORTED_SYNTAX` notice. It is never resolved.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The run completed and found nothing to report |
| 1 | The run completed and reported at least one finding |
| 2 | Usage error: the vault is not a directory, no vault is given or stored, `vault.json` does not parse, an explicit `--manifest` path does not exist, the index has an unknown format, or `--fix` meets a linked index |

Exit 1 on findings makes the tool usable in a pre-commit hook or a CI job. A notice never changes the
exit code. A run with notices and no findings exits 0.

## JSON output

`--json` emits one object:

```json
{
  "tool": "pkms-lint",
  "version": "0.4.0",
  "schema": 1,
  "vault": "/home/you/my-vault",
  "manifest_source": "scan",
  "files_scanned": 5,
  "assets_skipped": 0,
  "notes_without_frontmatter": 5,
  "notes_without_id": 0,
  "duplicate_ids": 0,
  "counts": { "BROKEN_WIKILINK": 1, "AMBIGUOUS_WIKILINK": 1 },
  "findings": [
    {
      "failure": "BROKEN_WIKILINK",
      "kind": "wikilink",
      "file": "notes/index.md",
      "line": 2,
      "key": "Ghost note",
      "old_path": null,
      "new_path": null,
      "candidates": [],
      "suggestions": ["notes/Ghost notes.md"],
      "embed": false,
      "fixed": false
    }
  ],
  "notices": [
    {
      "notice": "CASE_MISMATCH",
      "file": "notes/index.md",
      "line": 4,
      "key": "archive",
      "candidates": ["notes/Archive.md"],
      "detail": null
    }
  ]
}
```

`schema` is an integer. It rises whenever a change to `findings` would break a reader that worked
before, so you can pin against it. Every finding carries all eleven keys; the ones a given failure does
not use are `null` or `[]`. Every path is relative to the vault and uses `/` on every platform.

`notices` is always present. It is `[]` when the run has no notice. Each notice carries six keys:
`notice`, `file`, `line`, `key`, `candidates` and `detail`. `detail` is always `null` in this release.
Version 0.4.0 added the `notices` key and kept `schema: 1`, because no existing key changed.

## Skipped folders

Any folder whose name starts with a dot, plus `node_modules` and `logseq/bak`. This is deliberate: a
note you deleted still exists inside `.trash/`, and Logseq keeps a backup of every edit under
`logseq/bak/`. Scanning either would let a deleted note resolve a link and report it as healthy.

## For other modules

`pkms-ids` imports these names. They are a library contract, stable within one minor version:

- `discover_files(vault)`: the file rule of *Skipped folders*, sorted.
- `frontmatter_block(text)`, `note_id_spans(block)`, `note_ids(block)`: the block rule (an optional BOM,
  LF or CRLF, a close on the last line, an empty block) and the id reader. The id is the source text of
  the value, never the typed YAML value: `id: 0123` is `0123`.
- `INLINE_REF`, `DEFINITION`, `strip_non_parseable(text)`: the link regexes and the code mask.
- `stored_vault_file()`, `read_stored_vault()`, `write_stored_vault(vault)`,
  `resolve_vault(arg, *, tool, may_prompt, refuse=None)`: the stored vault.

## License

MIT. See [LICENSE](https://github.com/gauthierae/PKMS/blob/main/LICENSE).

## About

`pkms-lint` is the first released module of PKMS: local-first tools that keep a Markdown vault readable
by a human and by a language model. The second module is `pkms-ids`.

Source and issues: https://github.com/gauthierae/PKMS
