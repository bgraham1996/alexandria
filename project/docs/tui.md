# The terminal UI and the Papers screen

```bash
alexandria tui
```

## Dashboard

The first screen shows your configuration: config folder, whether the Zotero
keys are set, inbox and its PDF count, Sorted-Papers, vault and tags. It also
has buttons for the main jobs, with their output streamed into a log pane.

| Key / button | Action |
|---|---|
| `i` Import | `alexandria import` |
| `e` Export | `alexandria export` |
| `l` Library | import, then export |
| Backfill | `alexandria backfill` (dry run only, from the TUI) |
| `p` Papers | open the **Papers** screen |
| `r` Refresh | reload the configuration panel |
| `q` | quit |

Tick **Dry run** to preview import, export or library without changing anything.

## Papers screen

Press `p` for a table of every paper that has a PDF, in Sorted-Papers or in the
Zotero cloud:

| Column | Shows |
|---|---|
| Status | The reading status from its note(s). Several values mean the notes disagree. `(no note)` if it has none. |
| Cloud | `☁` if the PDF is in Zotero's cloud storage; `✎3` = 3 annotations |
| Local | `✓` if the PDF is in Sorted-Papers |
| Sync would | What `alexandria sync` would do: `↑ push`, `↓ archive`, `↓ copy+archive`, `↓ export+archive` (annotated), `☁ stays`, … |
| Title | The paper's title |

The line at the top gives totals ("… in cloud · sync would push 1, archive 12"),
the current filter, and when the ledger was last built.

### Keys

| Key | Action |
|---|---|
| `↑` `↓` | Move between papers |
| `1` | 🟥 Not Read |
| `2` | 🟪 To Read |
| `3` | 🟨 Reading |
| `4` | 🟩 Read |
| `5` | Note Read |
| `/` | Filter by words in the title (Enter returns to the table) |
| `f` | Cycle the view: **all** → **changes** (what sync would touch) → **cloud** → **local** |
| `s` | Run a `sync` dry run (output in the log pane) |
| `A` | Apply `sync`, after a confirmation |
| `R` | Rebuild the ledger |
| `Esc` | Back to the dashboard |

**Changing a status** writes `Reading Status: …` into every note of that paper,
straight away, the same as editing the note in Obsidian. Nothing else in the note
changes. The "Sync would" column updates immediately, but nothing happens in
Zotero until you run `sync`. Papers with no note can't be changed here; `sync`
gives them a note when it archives them.

**Applying sync (`A`)** opens a confirmation showing how many papers would be
archived and pushed. Cancel is selected by default. Choose **Yes, apply** to go
ahead. `sync` rebuilds the ledger first and runs every safety check, so the real
numbers can differ slightly. Afterwards the ledger is rebuilt again and the table
refreshes.

### A typical session

1. `alexandria tui`, then `p`.
2. `/` and type a few words to find a paper; Enter.
3. `2` to mark it To Read (or `4` for papers you've finished).
4. `f` until the view says **changes**, and check the list is what you expect.
5. `s` for a dry run, then `A` to apply.

The first time, or when the summary says there is no ledger, press `R` first.
It reads your whole Zotero library and takes about a minute.
