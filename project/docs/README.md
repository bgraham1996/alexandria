# Alexandria user guide

Alexandria looks after a research-paper library spread across three places:

| Place | What it holds | Who is in charge of it |
|---|---|---|
| **Sorted-Papers** (a local folder) | The master copy of every PDF | Alexandria files PDFs here |
| **Obsidian vault** (your `Papers` folder) | One note per paper, with its **reading status**, plus the highlights you made in Zotero | You (status), Alexandria (new notes, Highlights files) |
| **Zotero** (cloud storage + iPad app) | Metadata, and the PDFs you are reading now | Alexandria keeps it in step |

Zotero's cloud storage is small (2 GB), so Alexandria keeps only the papers you are
**actively reading** in it. The Obsidian reading status decides which those are.

```
 PDF downloaded ──► alexandria import ──► note (🟥 Not Read) + PDF in Sorted-Papers
                                                │
                        you set 🟪 To Read ──────┤
                                                ▼
                                  alexandria sync ──► PDF uploaded to Zotero ──► read on iPad
                                                                                   │
                        you set 🟩 Read ────────────────────────────────────────────┘
                                                ▼
                                  alexandria sync ──► highlights saved beside the note,
                                                      cloud copy removed (local copy kept)
```

## Guides

1. [Getting started](getting-started.md): install, configure, first run.
2. [The reading workflow](reading-workflow.md): day-to-day use, statuses and what
   `sync` does with them.
3. [The Papers screen (TUI)](tui.md): browse papers, change status and run sync
   from the terminal UI.
4. [Command reference](commands.md): every command and option.
5. [Maintenance and troubleshooting](maintenance.md): `doctor`, the ledger,
   storage quota, safety checks and common problems.

## The short version

```bash
alexandria import                 # file new PDFs from your inbox, write notes
# … set a note to "🟪 To Read" in Obsidian (or press 2 in the TUI) …
alexandria sync                   # dry run: see what would change
alexandria sync --apply           # upload To Read papers, archive finished ones
alexandria annotations --apply    # save highlights now, without archiving anything
alexandria doctor --rebuild       # check that everything is consistent
```

For how it works inside, see the design docs:
[`storage-tiering.md`](../design/storage-tiering.md) and
[`annotation-export.md`](../design/annotation-export.md).
