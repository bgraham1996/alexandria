# Getting started

## 1. Install

Alexandria needs Python 3.13 and [`uv`](https://docs.astral.sh/uv/).

```bash
uv tool install ~/dev/alexandria      # puts `alexandria` on your PATH
alexandria --version
```

After pulling new changes, run `uv tool upgrade alexandria`. If the version number
hasn't changed, use `uv tool install --reinstall ~/dev/alexandria`.

To run from the source checkout instead:

```bash
cd ~/dev/alexandria
uv sync
uv run alexandria --help
```

## 2. Configure

Settings live in `~/.config/alexandria/`. Set `$ALEXANDRIA_CONFIG` to use a
different folder; `$XDG_CONFIG_HOME/alexandria` is used if that variable is set.

```bash
alexandria config init    # create config.yaml and .env from templates
alexandria config edit    # open config.yaml in $EDITOR
alexandria config path    # show where everything is, and what is missing
```

**`.env`** holds your Zotero API credentials. You can create a key at
<https://www.zotero.org/settings/keys>. Give it library read/write and file
access.

```
ZOTERO_LIBRARY_ID=1234567
ZOTERO_API_KEY=xxxxxxxxxxxxxxxxxxxxxxxx
```

**`config.yaml`** holds everything else:

```yaml
zotero:
  library_type: user              # or "group"

obsidian:
  vault_path: ~/Vaults/MyVault    # your Obsidian vault
  notes_folder: Papers            # folder inside the vault for paper notes

import:
  source_dir: ~/Documents/Unsorted-PDFs   # your inbox: drop new PDFs here
  output_dir: ~/Documents/Sorted-Papers   # master copies, named by title
  threshold: 25                   # how sure (0-100) it must be that a PDF is a paper
  tag: obs                        # only used by `import --zotero`

export:
  tag: obs                        # Zotero tag that `export` turns into notes
  remove_tag: true                # remove that tag after exporting
```

Command-line options always override `config.yaml`.

Other files Alexandria keeps in the same folder:

| File | What it is |
|---|---|
| `alexandria.db` | The **ledger**: a SQLite index linking notes, PDFs and Zotero items. It can be rebuilt at any time (see [maintenance](maintenance.md)). |
| `export_state.json` | Which tagged Zotero items `export` has already turned into notes. |

## 3. Obsidian plugins (optional)

Generated notes work without plugins. Some extras need these:

- **Buttons**: for the "📂 Open in Zotero" and "📝 New Reading Notes" buttons.
- **Advanced URI**: for "New Reading Notes" (creates a linked reading-notes file).
- **Dataview**: for the "Reading Notes" table at the bottom of each paper note.

## 4. First run

Try everything in dry-run mode first. None of these change anything:

```bash
alexandria import --dry-run       # what would be filed from your inbox
alexandria doctor --rebuild       # build the ledger and report on your library
alexandria sync                   # what sync would upload or archive
```

Then continue with [the reading workflow](reading-workflow.md).
