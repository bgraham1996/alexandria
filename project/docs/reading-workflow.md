# The reading workflow

## The idea

- **Every PDF lives in Sorted-Papers**, permanently. That is the master copy.
- **Every paper has an Obsidian note**, and its `Reading Status` is how you tell
  Alexandria what you are doing with it.
- **Only papers you are reading sit in Zotero's cloud storage**, so they sync to
  the Zotero iPad app. Everything else keeps its Zotero item (metadata and
  citations still work) but not the PDF.

## Reading statuses

These are the vault's standard values. Type them exactly, emoji included, or set
them from the [TUI](tui.md).

| Status | Meaning | PDF in the Zotero cloud? |
|---|---|---|
| `🟥 Not Read` | Filed, not started (new imports start here) | No |
| `🟪 To Read` | You want it on the iPad | **Yes** |
| `🟨 Reading` | You are reading it | **Yes** |
| `🟩 Read` | Finished | No |
| `Note Read` | Finished and written up | No |

A paper with several notes counts as To Read / Reading if **any** of its notes
says so. Setting the status from the TUI updates all of a paper's notes at once.

## 1. Add papers: `alexandria import`

Drop PDFs into your inbox (`import.source_dir`), then:

```bash
alexandria import --dry-run     # preview
alexandria import               # do it
alexandria import ~/Downloads/paper.pdf   # or a single file / another folder
```

For each PDF, Alexandria:

1. checks it looks like a research paper (`--threshold` sets how strict);
2. finds its metadata from the DOI (CrossRef), arXiv ID (OpenAlex), title or
   filename;
3. **moves** it into Sorted-Papers, renamed to the paper's title;
4. **writes a note** in your `Papers` folder with `Reading Status: 🟥 Not Read`,
   a `pdf:` field naming the file, and an `alexandria_id`.

**If you already have a note for the paper** (same DOI, or exactly the same title
when the note has no DOI), Alexandria adds `pdf:` and `alexandria_id` to *that*
note instead of making a new one. Nothing else in it changes, including its
status. This covers notes you wrote before you had the PDF.

**Nothing is sent to Zotero at this stage.** The summary at the end tells you
what happened to each file:

| Result | Meaning | Where the PDF is |
|---|---|---|
| imported | New note written | Sorted-Papers |
| linked | Existing note updated | Sorted-Papers |
| duplicate | An identical PDF is already filed, or the note already has its PDF | still in the inbox |
| not a paper | Below the detection threshold | still in the inbox |
| no metadata | Looks like a paper, but no metadata found; file it by hand | still in the inbox |
| error | E.g. a scanned PDF with no text layer | still in the inbox |
| partial | PDF moved but the note could not be written (shown as a warning) | Sorted-Papers |

The old behaviour, which creates a Zotero item and uploads straight away, is
still there as `alexandria import --zotero`. It uses cloud quota.

## 2. Start reading: set `🟪 To Read`, then sync

Change the note's status to `🟪 To Read` in Obsidian, or press `2` on the
paper in the [Papers screen](tui.md). Then:

```bash
alexandria sync                 # dry run: lists what would be uploaded
alexandria sync --apply
```

`sync` uploads the PDF to Zotero, onto the paper's existing Zotero item if it has
one, otherwise onto a new item. It writes the `zotero_key` into the note. The PDF
then syncs to the Zotero iPad app.

## 3. Read and annotate on the iPad

Set `🟨 Reading` if you like; it behaves like To Read.

> **Highlights live in Zotero, not in the PDF.** `sync` exports them to a
> `… - Highlights.md` file beside the note before it archives the paper.
> **Let the iPad app sync before you mark a paper Read:** alexandria can't see
> highlights that are still only on the iPad.

To get highlights into the vault while you're still reading, run:

```bash
alexandria annotations            # dry run
alexandria annotations --apply    # writes "<note name> - Highlights.md"
```

See [the command reference](commands.md#annotations).

## 4. Finish: set `🟩 Read`, then sync

```bash
alexandria sync --apply
```

For each finished paper, `sync` exports any highlights and removes the cloud copy. It
first makes sure the note records the paper's `pdf:` and `zotero_key`, and
checks the local copy is byte-for-byte identical. The Zotero item stays, so
citations and the "Open in Zotero" button keep working. Zotero desktop will drop
its own downloaded copy at its next sync. Sorted-Papers still has the PDF.

Want it back on the iPad later? Set it to To Read again and sync.

## What `sync` does, in full

`sync` rebuilds the [ledger](maintenance.md#the-ledger), works out a plan, and
(with `--apply`) carries it out. Archiving runs before uploading, so space is
freed first.

| Situation | What `sync` does |
|---|---|
| To Read / Reading, not in the cloud, PDF in Sorted-Papers | **push**: upload it |
| To Read / Reading, but no PDF anywhere | nothing (listed as "no PDF to push") |
| To Read / Reading, already in the cloud | nothing |
| Not Read / Read / Note Read, in the cloud | **archive**: remove the cloud copy |
| …same, but no local copy yet | download it into Sorted-Papers first, then archive |
| …same, with **annotations** | export the highlights, then archive; the PDF goes to the Zotero trash |
| In the cloud with **no note** | write a `🟥 Not Read` note from the Zotero item, then archive |
| Note with no PDF anywhere (e.g. a note you wrote by hand) | ignored |

Useful options:

```bash
alexandria sync --only archive --limit 5 --apply   # a few at a time
alexandria sync --only push --apply                # just uploads
```

Before every deletion, `sync` re-checks these against Zotero and the disk at that
moment:

1. no note for the paper now says To Read or Reading;
2. the cloud file's checksum matches a local file, hashed right then;
3. every annotation on it is in your exported files, at its current version.

If any check fails, that paper is skipped with `SKIPPED (safety gate): …` and the
rest carry on. Any unexpected error stops the whole run. Every step is recorded
in the ledger, so `doctor` can show anything left unfinished.

## Papers added in Zotero directly

If you save something into Zotero directly (browser connector, iPad), tag it `obs`
and run `alexandria export` to get a note for it. `alexandria library` runs
`import` then `export` in one go.
