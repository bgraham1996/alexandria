# Command reference

Every command has `--help`. "Dry run" means nothing is changed.

| Command | What it does | Changes things? |
|---|---|---|
| [`import`](#import) | File new PDFs and write notes | Yes (`--dry-run` to preview) |
| [`sync`](#sync) | Upload To Read papers, archive finished ones | Only with `--apply` |
| [`annotations`](#annotations) | Save Zotero highlights beside your notes | Only with `--apply` |
| [`doctor`](#doctor) | Report on the library and what sync would do | No |
| [`db`](#db) | Build or locate the ledger | Only the ledger file |
| [`tui`](#tui) | Terminal UI with the Papers screen | Yes, when you act |
| [`export`](#export) | Notes for Zotero items tagged `obs` | Yes (`--dry-run` to preview) |
| [`library`](#library) | `import` then `export` | Yes (`--dry-run` to preview) |
| [`backfill`](#backfill) | Repair old Zotero items that are missing their PDF | Only with `--apply` |
| [`config`](#config) | Show or create the config files | `init` / `edit` only |

## import

```
alexandria import [path] [--dry-run] [--threshold N] [--output-dir DIR]
                  [--json] [--quiet] [--zotero [--collection C] [--tag T]]
```

Files each research PDF in `path` (default: `import.source_dir`). It moves the PDF
into Sorted-Papers and writes or links its note. See
[the reading workflow](reading-workflow.md#1-add-papers-alexandria-import).

| Option | |
|---|---|
| `path` | A PDF or a folder of PDFs |
| `-n`, `--dry-run` | Detect and look up metadata, change nothing |
| `--threshold N` | Detection confidence (0-100) a PDF needs to count as a paper |
| `-o`, `--output-dir DIR` | Where to file PDFs (default `import.output_dir`) |
| `--json` | Print the results as JSON (combine with `--quiet`) |
| `-q`, `--quiet` | No progress output |
| `--zotero` | Old behaviour: create a Zotero item and upload the PDF (uses quota) |
| `-c`, `--collection C` | With `--zotero`: add to this Zotero collection |
| `-t`, `--tag T` | With `--zotero`: tag to add (repeatable) |

Exit code 0 if at least one paper was imported or linked, 1 otherwise (or if
something was left half-done), 2 for a configuration problem.

## sync

```
alexandria sync [--apply] [--only archive|push] [--limit N] [--no-rebuild] [--db FILE]
```

Uploads papers whose notes say To Read / Reading, and removes the cloud copy of
the rest (the Zotero item and local copy stay). Highlights are exported first, and
an annotated PDF goes to the Zotero trash instead of being deleted. **Dry run unless `--apply`.**
See [what sync does](reading-workflow.md#what-sync-does-in-full).

| Option | |
|---|---|
| `--apply` | Actually make the changes |
| `--only archive` / `--only push` | Do only one kind of change |
| `--limit N` | Act on at most N papers. Good for a first run. |
| `--no-rebuild` | Use the ledger as it is (normally rebuilt first, ~1 min) |
| `--db FILE` | Use another ledger file |

Exit code 1 if any paper was skipped by a safety check or the run stopped on an
error.

## annotations

```
alexandria annotations [--apply] [--limit N] [--no-rebuild] [--db FILE]
```

Saves the highlights and comments you made in Zotero. **Dry run unless
`--apply`**, and it never changes anything in Zotero. For each annotated paper
it writes:

- `<note name> - Highlights.md` beside the paper's note, in page order;
- a link to it at the end of the note (once);
- a complete raw copy in `Sorted-Papers/.annotations/`. Keep it: the Highlights
  file is generated from it.

Run it again whenever you like; only papers whose highlights changed are
rewritten. **Don't edit a Highlights file**, because your changes would be
overwritten. Put your own thoughts in the paper's note or a reading note. You can
link to a single highlight, e.g. `[[… - Highlights#^VP23XS4A]]`.

| Option | |
|---|---|
| `--apply` | Actually write the files |
| `--limit N` | Export at most N papers. Good for a first run. |
| `--no-rebuild` | Use the ledger as it is (normally rebuilt first) |
| `--db FILE` | Use another ledger file |

Exit code 1 if a paper was skipped or a raw copy couldn't be read.

## doctor

```
alexandria doctor [--rebuild] [--quota] [--limit N] [--json] [--db FILE]
```

Read-only report: ledger totals, cloud usage, what `sync` would do, and a list of
inconsistencies. See [maintenance](maintenance.md#doctor).

| Option | |
|---|---|
| `--rebuild` | Rebuild the ledger first (recommended) |
| `--quota` | Also ask Zotero for your storage quota and usage |
| `--limit N` | Examples to list per check (default 10) |
| `--json` | Only the counts, as JSON |

## db

```
alexandria db [--db FILE] rebuild [--rehash]
alexandria db path
```

`rebuild` scans Zotero, Sorted-Papers and your notes, and rewrites the ledger. It
only reads them. Unchanged PDFs keep their saved checksums; `--rehash` hashes
every PDF again. `path` prints where the ledger is. Note that `--db` goes
**before** the subcommand.

## tui

```
alexandria tui
```

See [the terminal UI](tui.md).

## export

```
alexandria export [--dry-run] [--vault PATH] [--folder NAME] [--tag TAG]
                  [--remove-tag | --no-remove-tag] [--reset-state] [--quiet]
```

Writes a note for each Zotero item with the tag (default `obs`) that hasn't been
exported before. If a note for the paper already exists, it re-points it
instead of creating `Title (2).md`. Use this for papers added to Zotero directly.
`--reset-state` forgets which items were already exported.

## library

```
alexandria library [--dry-run] [--quiet]
```

`import`, then `export`.

## backfill

```
alexandria backfill [--apply] [--source-dir DIR]
```

Repair tool from before `sync` existed. It finds Zotero items with no stored PDF
whose title matches a PDF in Sorted-Papers, and uploads that PDF. Only safe 1:1
matches are used; ambiguous ones are listed and skipped. Dry run unless `--apply`.
Note that it uses cloud quota, which normally only `sync` should spend.

## config

```
alexandria config path     # where the config, keys, export state and ledger are
alexandria config init [--force]   # create config.yaml and .env from templates
alexandria config edit     # open config.yaml in $EDITOR
```
