# Alexandria

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE) ![Python](https://img.shields.io/badge/python-3.13-blue.svg) ![uv](https://img.shields.io/badge/managed%20with-uv-6340ac.svg)

A research-paper library manager across a local PDF folder, **Obsidian** and
**Zotero**, exposed as a single `alexandria` command with a CLI and a Textual
TUI. Every PDF lives in a local folder (Sorted-Papers) with one Obsidian note per
paper. Zotero's small cloud storage holds only the papers you are reading,
driven by each note's reading status.

1. **Import** — scan a folder of PDFs, detect which are research papers
   (heuristic confidence score), extract DOI / arXiv / title, look up full
   metadata via CrossRef / OpenAlex, move the PDF into Sorted-Papers renamed to
   its title, and write (or link) its Obsidian note. Nothing goes to Zotero.
2. **Sync** — upload the PDFs of papers marked To Read / Reading to Zotero, and
   remove the cloud copy of everything else (the local copy stays), behind live
   safety checks. `alexandria doctor` shows what it would do first.
3. **Export** — pull Zotero items carrying a tag (default `obs`) and write an
   Obsidian markdown note for each (YAML frontmatter, Zotero / Advanced-URI
   buttons, Dataview reading-notes block). Already-exported items are tracked in
   the export state so re-runs don't duplicate notes.

## Install

Install it as a global tool — no shell aliases required:

```bash
uv tool install ~/dev/alexandria     # provides the `alexandria` command on PATH
# later: uv tool upgrade alexandria  (after pulling changes / bumping version)
```

Or run from a source checkout during development:

```bash
git clone https://github.com/bgraham1996/alexandria.git
cd alexandria
uv sync
uv run alexandria --help
```

## Configure

Config and secrets live in **`~/.config/alexandria/`** (override with
`$ALEXANDRIA_CONFIG`), independent of where the code is installed:

```bash
alexandria config init    # create config.yaml + .env from templates
alexandria config edit    # open config.yaml in $EDITOR
alexandria config path    # show the config home and file status
```

- `config.yaml` — non-secret settings: vault path, source/output folders,
  detection threshold, tags.
- `.env` — Zotero API credentials (`ZOTERO_LIBRARY_ID`, `ZOTERO_API_KEY`), from
  <https://www.zotero.org/settings/keys>.

CLI flags always override `config.yaml`.

## Usage

```bash
alexandria import                      # file every PDF in source_dir (no Zotero)
alexandria import ~/Downloads/p.pdf --threshold 40 --dry-run
alexandria import p.pdf --zotero       # old behaviour: Zotero item + upload
alexandria export                      # export tagged Zotero items to Obsidian
alexandria export --dry-run
alexandria library                     # import then export (the full pipeline)
alexandria library --dry-run
alexandria backfill                    # dry-run: find link-only items to fix
alexandria backfill --apply            # attach the matched PDFs
alexandria db rebuild                  # (re)build the SQLite ledger (read-only on sources)
alexandria doctor                      # drift report + what `sync` would change
alexandria doctor --rebuild --quota    # refresh first; also show Zotero storage quota
alexandria sync                        # dry run: what would be pushed / archived
alexandria sync --only archive --limit 3 --apply   # do it, a few at a time
alexandria tui                         # interactive terminal UI
```

### Import

`alexandria import` detects papers, looks up metadata (CrossRef / OpenAlex),
moves each PDF into `output_dir` (Sorted-Papers) renamed to its title, and
writes an Obsidian note with `Reading Status: 🟥 Not Read`, `pdf:` and an
`alexandria_id` (a ULID). If the vault already has a note for the paper (same
DOI, or a unique exact title), it adds `pdf:` and `alexandria_id` to that note
and leaves the rest of it alone. Byte-identical duplicates stay in the inbox.
Nothing is sent to Zotero; `--zotero` restores the old item-and-upload path.

### Ledger and doctor

`alexandria db rebuild` scans the Zotero library, the PDFs in `output_dir`
(Sorted-Papers) and the paper notes in the vault, links them into papers, and
writes `~/.config/alexandria/alexandria.db`. It only reads the sources, and it
can be re-run at any time: every table except the `events` history is
re-derived. Links are made by attachment MD5, then the note's `pdf:` field,
`zotero_key`, DOI, and finally a unique exact title.

`alexandria doctor` reads the ledger and reports what `sync` would do and any
drift: cloud PDFs with no local copy, unmatched PDFs, notes pointing at deleted
items, duplicates, and so on. `--quota` makes one upload-authorisation request
to learn the storage quota; nothing is uploaded. See
`project/design/storage-tiering.md`.

### Sync

`alexandria sync` keeps only the papers you are reading in Zotero's cloud
storage. Notes marked `🟪 To Read` or `🟨 Reading` get their PDF uploaded.
Others get their cloud copy deleted; the Zotero item and the local copy in
Sorted-Papers stay. It is a **dry run unless `--apply`**.

Before each delete, these are re-checked live:

- no note for the paper now says To Read / Reading;
- the cloud file's MD5 matches a local file, hashed right then;
- every annotation on it has been exported (see below), at its current version.

An annotated paper's highlights are exported first, and its PDF goes to the
Zotero trash instead of being deleted. If a check fails, that paper is skipped. The note gets `pdf:` /
`zotero_key` / `alexandria_id` first, so the link survives the delete. Use
`--only archive|push` and `--limit N` to go a few papers at a time.

### Annotations

`alexandria annotations` saves the highlights and comments made in Zotero as a
`… - Highlights.md` file beside each paper's note, with a raw JSON copy in
`Sorted-Papers/.annotations/`. It is a **dry run unless `--apply`** and never
writes to Zotero. See `project/design/annotation-export.md`.

### TUI

`alexandria tui` opens a dashboard showing the resolved configuration and PDF
count, with buttons (or keys `i`/`e`/`l`) to run import, export, or the full
library pipeline — output streams into a log pane. Toggle **Dry run** to preview
without writing.

Press `p` (or **Papers**) for the paper picker: every paper with a PDF, its
reading status, whether it is in the Zotero cloud, and what `sync` would do.

| Key | Action |
|---|---|
| `1` `2` `3` `4` (`5`) | Set Not Read / To Read / Reading / Read (Note Read) in all the paper's notes |
| `/` | Filter by title words (Enter returns to the list) |
| `f` | Cycle the view: all → changes → cloud → local |
| `s` | `sync` dry run |
| `A` | Apply `sync`, after a confirmation dialog |
| `R` | Rebuild the ledger |
| `Esc` | Back |

## Layout

```
alexandria/
  __init__.py
  config.py     # config home (~/.config/alexandria), .env + config.yaml, migration
  cli.py        # the `alexandria` entry point (argparse dispatcher)
  tui.py        # Textual terminal UI
  importer.py   # stage 1: detect PDFs + look up metadata (--zotero: upload)
  filing.py     # PDF -> Sorted-Papers + Obsidian note, no Zotero
  exporter.py   # stage 2: Zotero -> Obsidian notes
  backfill.py   # repair tool: attach PDFs to link-only items
  db.py         # SQLite ledger: scanners, linker, `alexandria db`
  doctor.py     # drift report + sync plan, `alexandria doctor`
  sync.py       # push / archive cloud PDFs behind safety gates, `alexandria sync`
  picker.py     # logic behind the TUI's Papers screen (status changes, filters)
```

This project was consolidated from standalone scripts that previously lived in
`~/Stacks/Scripts/`.

## License

[MIT](LICENSE) © Ben Graham
