# PKMS Modules

Small command-line tools for Markdown vaults. Each tool runs on your machine.

---

## Status

**Two modules are released: [`pkms-lint`](https://pypi.org/project/pkms-lint/) and
[`pkms-ids`](https://pypi.org/project/pkms-ids/).** The source lives at
[`packages/pkms-lint/`](packages/pkms-lint/) and [`packages/pkms-ids/`](packages/pkms-ids/); PyPI shows
the current versions.

This repo held **PKMS v1**, a TypeScript MCP server. That project stopped on 2026-05-30. I took the
code off this branch. It stays in the git history if you want to look.

The previous README promised an MCP server with three tools: `get_note`, `search_notes`, and
`get_backlinks`. **That promise is void.** I removed the claim rather than leave it to mislead you.

---

## What comes here

Modules with the `pkms-` prefix. Each module:

- does one job
- works on a plain Markdown vault
- installs with one command, `pipx install --include-deps pkms-ids`. `pkms-ids` brings `pkms-lint` with
  it, because both tools read your vault with the same file rule. `--include-deps` also gives you the
  `pkms-lint` command.
- runs on your machine and sends nothing anywhere

### First module — `pkms-lint`

A link checker for a Markdown vault. It finds:

- broken wikilinks — `[[Target]]` with no matching file
- ambiguous wikilinks — two or more files match the same name
- a near name for a broken target, so you can see the likely typo
- broken reference-style links — stale paths and absent definitions

It reports by default. It repairs only what you ask it to repair, and it never repairs a wikilink.

```sh
pipx install pkms-lint
pkms-lint ~/my-vault
```

It needs no index file, no plugin, and no configuration. Full documentation:
[`packages/pkms-lint/README.md`](packages/pkms-lint/README.md).

### Second module — `pkms-ids`

It adds one line, `id: <ULID>`, to the frontmatter of every note of a vault. A stable id lets a link
survive a rename or a move.

- **First run:** it asks for the folder of your notes, shows a count, asks `y/N`, stamps and reports.
- **`pkms-ids --undo`** removes only the lines that the tool wrote, from a record kept in the vault.
  The risk: links and tools that use the ids stop working. The undo counts those links before it asks.
- **Foreign vaults:** an `id:` that another tool wrote is never changed. Obsidian, Foam and Dendron
  vaults are supported. A Logseq graph is not stamped in 0.1.0: Logseq reads a page `id` as a block
  UUID.

```sh
pipx install --include-deps pkms-ids
pkms-ids
```

Full documentation: [`packages/pkms-ids/README.md`](packages/pkms-ids/README.md).

---

## What this is not

**PKMS itself is not public.** PKMS is a local-first tool between a Markdown vault and an LLM. It stays
private for now. This repo holds the modules only.

If you want the modules, you do not need PKMS. That is the point of this repo.

---

## License

Modules: **MIT**. See [LICENSE](LICENSE).

---

## Author

gauthierae — https://github.com/gauthierae

I build local tools for people who want to use an LLM with their notes and keep their data private.
