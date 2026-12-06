# pkms-ids

Add a stable `id:` to every note of a Markdown vault. The id is a ULID (26 characters). A full undo
removes only what the tool wrote.

## Install

```sh
pipx install --include-deps pkms-ids
```

`pkms-ids` brings `pkms-lint` with it, because both tools read your vault with the same file rule.
`--include-deps` also gives you the `pkms-lint` command. Requires Python 3.11 or later.

## What it writes

One line per note, in the YAML frontmatter at the top of the file:

```
---
id: 01JD3Q5V8M2K7N4P6R9S0T1W2X
title: My note
---
```

- A note with a frontmatter block gets the line directly after the opening `---`.
- A note with no block gets a new block `---` / `id: …` / `---` at the top.
- Nothing else in the note changes. CRLF line ends and a UTF-8 BOM stay. The file mode and the
  modification time stay, so the "modified" sort order of your editor does not change.

## First run

```sh
pkms-ids
```

1. It asks for the folder of your notes and stores it (see *Files* below).
2. It shows a count: the notes to stamp, the notes that keep their id, the notes it cannot change.
3. It asks `y/N`. Nothing is written before you answer `y`.
4. It stamps and reports.

Other forms:

```sh
pkms-ids ~/notes            # this vault, for this run only
pkms-ids ~/notes --remember # this vault, and store it as the default
pkms-ids --dry-run          # show what would change, write nothing
pkms-ids --yes              # no y/N question (needed in a script)
pkms-ids --verbose          # one line per note
pkms-ids --strict           # exit 1 on a note it cannot change, or on a duplicate id
```

With no terminal (a pipe, a script, CI), the tool never asks. A write then needs `--yes`, else the
tool stops with exit 2 and writes nothing.

**Close your editor first.** An editor that holds a note open can write it again from its buffer, and
the `id:` line is then lost. The next run stamps it again.

## Files

| File | Where | What |
|---|---|---|
| `.pkms-ids.jsonl` | vault root | The record of every line the tool wrote. `--undo` reads it. **Do not delete it, do not edit it.** Without it, the tool sees its own ids as foreign and can no longer remove them |
| `.pkms-index.json` | vault root | A map `id → path`. `pkms-lint` reads it |
| `vault.json` | `~/.config/pkms/` (Windows: `%APPDATA%\pkms\`; or `$PKMS_CONFIG_DIR`) | The stored vault. `pkms-lint` uses it too |

## Undo

```sh
pkms-ids --undo
```

It removes each `id:` line that the record lists, and a block that the tool made and that holds nothing
else now. An unedited note is then byte-identical to its state before the first run. It restores the
old `.pkms-index.json` (or deletes it if none existed), then deletes the record. It keeps `vault.json`.

**The risk.** Links and tools that use the ids stop working. Before the `y/N`, the undo counts the
`[text][ID]` and `[ID]: path` links that use the ids. The undo changes no link; `pkms-lint` shows them
after the undo.

## Foreign vaults and foreign ids

- **Obsidian, Foam, Dendron:** supported. An `id:` that the tool did not write is foreign. It is never
  rewritten, moved, quoted or normalized, and the undo never touches it. No second id key is added.
- **Duplicate ids** are reported, never fixed. The index keeps the first file in sorted order.
- **Logseq:** a vault that holds `logseq/config.edn` is not stamped in 0.1.0. Logseq reads a page `id`
  as a block UUID, and a ULID is not a UUID. The tool says so and writes nothing.
- **A note it cannot change** is listed with a fix hint. It gets no id and no index entry. Examples:
  frontmatter that does not parse, two `id:` lines, a block after blank lines, CR-only line ends, TOML
  frontmatter, a symbolic link.

## Exit codes

| Code | Meaning |
|---|---|
| 0 | The run completed. Also when it listed notes it could not change, reported duplicate ids, or you answered N |
| 1 | `--strict` only: a note could not be read, parsed or written, or two notes share one id |
| 2 | The run stopped before any write in the vault: a usage or environment error, a bad record or index, a symbolic link at the record or the index, or a write that needs `y/N` with no terminal and no `--yes` |
| 3 | A write of the record or the index failed after the run started to write. The record stays valid. Run `pkms-ids` again to finish, or `pkms-ids --undo` |
| 130 | Interrupted (Ctrl-C). Each note write is atomic |

## License

MIT. See [LICENSE](https://github.com/gauthierae/PKMS/blob/main/LICENSE).
