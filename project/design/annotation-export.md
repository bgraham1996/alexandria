# Annotation export: get highlights out of Zotero so read papers can leave the cloud

- **Status:** Agreed 2026-12-27; phase 1 (export) built and run 2026-12-27 (`alexandria/annotations.py`), phase 2 (archive) built and run 2026-12-28 (`alexandria/sync.py`).
- **Created:** 2026-12-27
- **Builds on:** [storage-tiering.md](storage-tiering.md) §5 and open question 5
- **Project status and open items:** [../status.md](../status.md)

## 1. Goal

Highlights and comments made in the Zotero iPad app exist only in Zotero's
database, as children of the attachment. `sync` therefore never removes an
annotated PDF from the cloud. Export them into the vault, keep a complete
record locally, and let `sync` archive the paper like any other.

**The reason to do this is the highlights, not the space.** The 9 annotated
papers waiting today total about 14 MB, and 1.58 GB of the quota was free on
2026-12-16. What matters is that:

- the highlights become searchable and linkable next to the paper's note;
- they stop having a single copy, in Zotero;
- the normal lifecycle works. Reading on the iPad usually means highlighting,
  so without export most papers that get read would never leave the cloud.

### Non-goals (first cut)

- Writing highlights back to Zotero, or into the PDF file.
- Two-way sync: editing an exported highlight changes nothing in Zotero.
- Exporting area (image) or ink annotations. None exist today (see D4).

## 2. What exists now (checked 2026-12-27, read-only)

**332 annotations on 13 PDFs**, about 104,500 characters of text and comments:

| | |
|---|---|
| Types | 328 highlights, 2 sticky notes, 1 underline, 1 text box; no image or ink |
| With a comment | 51 (longest 343 characters) |
| Longest highlight | 1,580 characters |
| Colours | 302 yellow, 18 purple, 6 red, 3 magenta, 2 green, 1 orange |
| Tags | none |
| Page label differs from PDF page number | 138 (journal page numbering) |

**Where they are:**

| Group | PDFs | Annotations |
|---|---|---|
| Note says Read / Not Read: would be archived once exported | 9 | 237 |
| Note says To Read: stays in the cloud anyway | 1 | 20 |
| **Standalone PDFs with no parent Zotero item** | **3** | **75** |

Things the storage plan didn't know:

1. **The 3 standalone PDFs are invisible to alexandria.** `db.fetch_zotero`
   only keeps attachments that have a `parentItem`, so `doctor` neither counts
   nor reports them. They use quota and hold 75 annotations. Keys: `BF297TV7`,
   `YVP9DJFA`, `22U8QCIZ`.
2. **4 of the 9 have no byte-identical local copy**, so they need the existing
   `copy` step too. With the To Read paper, they are the 5 PDFs `doctor` lists
   under "no byte-identical copy". `classify` returns `keep_annotated` before it
   looks at local copies, which hides this from the sync plan.
3. **Annotating does not change the attachment's version.** `GNB4EE93` is at
   version 1415 while its annotation is at 1843. `zot.delete_item(att)` sends
   the attachment's version as its precondition, so Zotero would accept the
   delete even if a highlight had arrived a second earlier. See D5.
4. **Only 1 of the 10 notes has the Reading Notes table** (the others predate
   that format), so an exported file won't show up in a paper's note by itself.
5. Highlight text contains `<`, `#` and `_`, which Markdown would misread.

## 3. Decisions

### D1: What gets saved → **a readable note and a raw JSON record** (recommended)

- **Markdown only:** simple, but drops positions, keys, colours and dates. If
  the format turns out wrong after the cloud copy is gone, it can't be redone.
- **JSON only:** complete, but not useful for reading.
- **Both:** JSON holds the annotations exactly as Zotero returned them, and the
  Markdown is generated from it.

Both. The Markdown can then be re-rendered at any time, and restoring highlights
to Zotero stays possible (section 5).

**The JSON goes in `Sorted-Papers/.annotations/<attachment key>.json`**, next to
the PDFs it describes, so one backup covers both. `scan_files` only picks up
`.pdf` files and ignores it. It should not live in the SQLite ledger, which must
never be the only copy of anything (storage-tiering §4.1).

### D2: Where the readable highlights go → **a separate Highlights file** (decided 2026-12-27)

- **a) A separate file per paper**, `Papers/<note name> - Highlights.md`, linked
  from the paper's note(s). *Recommended.*
- **b) A `## Highlights` section inside the paper's note.** Everything in one
  place, but alexandria would be rewriting part of a note you also edit, and a
  paper with several notes needs it duplicated.
- **c) A `ReadingNote 📖` file.** Uses the existing type, but generated text
  would mix with the notes you write yourself and carry their review fields.

Why (a): the file belongs entirely to alexandria, so it is safe to regenerate.
The largest paper has about 26,000 characters of highlights, which would swamp
its note. The cost is one more file per annotated paper and a one-line edit to
the paper's note: a `[[… - Highlights]]` link, added once.

The new file must **not** have `alexandria_id`, `zotero_key` or a `FileType`
containing "paper", or `db.is_paper_note` would treat it as another paper note.
Proposed: `FileType: 🖍️ Highlights` and `Paper: "[[<note name>]]"`.

### D3: Format → **page order, quote then comment** (recommended)

```markdown
> [!warning] Generated by alexandria. Edits here are overwritten.

## p. 1123
> Highlighted text, escaped for Markdown.

**Comment:** what you typed on the iPad.

> 🟣 A highlight in a colour other than yellow gets a marker.
```

- Ordered by `annotationSortIndex`, then key (one pair ties today).
- Shows Zotero's **page label**, the printed page number. The JSON keeps the PDF
  page index.
- No colour grouping: 302 of 332 are yellow, so colour carries little meaning.
- No `zotero://open-pdf` links: they'd break once the attachment is archived.

### D4: When is it safe to archive → **only after a verified export** (recommended)

Today's third gate, "no child items", becomes "every child item is exported".
Just before removing the cloud copy, `sync` re-reads the children live and
requires all of:

1. every child is a type we export (highlight, underline, note, text). An image,
   ink or unknown child refuses the paper, as now;
2. the live set of `(key, version)` pairs equals the set in the JSON file, read
   back from disk;
3. the Highlights file exists and contains every exported annotation.

The MD5 and reading-status gates stay as they are. Children must be read with
`zot.everything(...)`: a single request returns at most 100, and the largest
paper already has 60.

### D5: How the cloud copy of an annotated paper is removed → **Zotero trash** (decided 2026-12-27)

The gate in D4 leaves a gap between the check and the delete, and Zotero won't
catch a highlight that lands in it (section 2, item 3).

- **a) Move the attachment to the Zotero trash.** *Recommended.* A late
  highlight, or an export bug, stays recoverable until the trash is emptied. It
  keeps using quota until then, which is about 14 MB for today's papers.
- **b) Delete, conditional on the library version.** Zotero's multi-item delete
  returns `412` if *anything* in the library changed since the version we read.
  `pyzotero` supports it (`delete_item([att], last_modified=…)`). It closes the
  gap and frees space at once, but nothing can be undone.
- **c) Delete as now.** Leaves the gap. Not recommended.

Unannotated papers have the same gap today, but a much smaller loss. If you pick
(b), use it for them too.

No option can see highlights the iPad hasn't synced yet. The user docs should
say: open Zotero on the iPad and let it sync before marking a paper Read.

### D6: What triggers it → **a standalone command plus a step in `sync`** (decided 2026-12-27)

- **a) A standalone command plus a step in `sync`.** *Recommended.*
  `alexandria annotations` (dry run unless `--apply`) exports every annotated
  paper and never writes to Zotero. `sync` runs the same export just before
  archiving.
- **b) The standalone command only.** `sync` archives a paper only if you've
  already exported it. More control, one more thing to remember.

With (a), the next `sync --apply` would move all 9 waiting papers out of the
cloud. Seven of them say Not Read, though they hold 178 annotations between
them, so check their statuses first.

### D7: Papers read more than once → **keep every record** (recommended)

Setting an archived paper back to To Read uploads a *new* attachment with no
highlights. If it is annotated again, that is a second JSON file under a new
key. The Highlights file is always rendered from **all** of the paper's records,
so the second export never replaces the first. The JSON therefore stores the
paper's `alexandria_id` and DOI as well as the attachment key.

### D8: The 3 standalone PDFs → **report them, fix them by hand** (recommended)

Have `doctor` list PDFs with no parent item. You then use "Create Parent Item"
in Zotero desktop, and they join the normal flow. Building automatic matching
for 3 files isn't worth it.

## 4. Build plan

Each phase is useful alone. Only phase 2 writes to Zotero.

1. **Export (no Zotero writes).** `alexandria/annotations.py`: fetch, write JSON,
   render Markdown, link from the note; the `alexandria annotations` command;
   the `doctor` check for standalone PDFs.
   *Tests:* ordering, escaping, page labels, comment-only notes, re-export
   leaves unchanged files alone, two records for one paper, a Highlights file is
   not scanned as a paper note, more than 100 annotations.
2. **Archive.** New sync categories for annotated papers with and without a
   local copy; steps `copy → annotations → archive`; the D4 gate; removal as
   chosen in D5.
   *Tests, on the fake Zotero:* a highlight added or edited after export
   refuses; an image annotation refuses; a damaged JSON file refuses; To Read
   papers are exported but stay.
   *First live run:* `--limit 1`, with your approval of the exact paper.
3. **Docs.** `reading-workflow.md`, `maintenance.md`, `commands.md`, `tui.md` and
   the README all say annotated papers stay in the cloud.

**To verify in phase 2, before relying on it:** that the API can move an
attachment to the trash and back with its annotations intact. This needs a
throwaway test attachment and your approval, and hasn't been tried.

## 5. Later

- Restoring saved highlights onto a re-uploaded PDF. The JSON keeps what this
  should need; whether the API accepts it is untested.
- Image and ink annotations, if any ever appear.
- Showing exported papers in the TUI.

## 6. Open questions

All answered on 2026-12-27: the recommended option (a) for each.

1. ~~**D2:** separate Highlights file (a), section in the note (b), or
   ReadingNote (c)?~~ → **a**
2. ~~**D5:** Zotero trash (a) or conditional delete (b)?~~ → **a**
3. ~~**D6:** export as part of `sync` as well (a), or only by the
   standalone command (b)?~~ → **a**

## 7. As built: phase 1 (2026-12-27)

`alexandria/annotations.py`, the `alexandria annotations` command,
`tests/test_annotations.py`. It never writes to Zotero. `sync` is unchanged:
annotated papers still stay in the cloud until phase 2.

What the design didn't spell out, or where the build differs:

- **Every annotation gets an Obsidian block ID**, its Zotero key (`^VP23XS4A`).
  A single highlight can be linked (`[[… - Highlights#^VP23XS4A]]`), and phase 2
  can check gate 3 of D4 by looking for the IDs.
- **Highlights files are found by content, not name.** Their frontmatter lists
  the records they were built from (`zotero_attachments`), so renaming one in
  Obsidian doesn't create a second. An unrelated file that already has the name
  is never overwritten; the new file becomes `… - Highlights (2).md`.
- **A lost record can't erase highlights.** If a record a file was built from is
  missing or unreadable, that paper is skipped and its file left as it is.
- **Records link to papers** by attachment key, then item key, `alexandria_id`
  and DOI. Phase 1 doesn't add an `alexandria_id` to notes that lack one; the
  record picks it up on a later export.
- **The note edit is append-only:** a `## Highlights` heading and the link, at
  the end of every note of the paper.
- **A paper with no note** gets its raw record only.
- Standalone PDFs are in a new derived ledger table, `standalone_pdfs`, and in
  `doctor` as "Zotero PDF with no parent item".

### Findings (2026-12-27)

- Live dry run: 10 papers, 257 annotations to export. Applied to copies of the
  notes, all 257 came through, the notes were only appended to, and a second run
  changed nothing. The real run, later the same day, gave the same result.
- There are 7 standalone PDFs, not 3. The other 4 have no annotations.
- Highlights from scanned PDFs carry the scan's OCR errors, and page labels are
  Zotero's: one in the Nietzsche paper says "1" on the page labelled 76.

## 8. Trash test on the live library (2026-12-28)

Run with approval on a dummy PDF, which was then deleted. No other item changed.

| Question | Result |
|---|---|
| Does annotating change the attachment's version? | No, as section 2 suspected |
| Is trashing refused if a highlight arrived after the version was read? | **No, it is accepted** |
| Are the file and annotations kept in the trash? | Yes, both readable |
| Does restoring bring them back? | Yes: same file, highlight fields identical |
| Are annotations of a trashed PDF still listed as live? | **Yes**, without a `deleted` flag |
| Does the API accept a new annotation on an attachment? | Yes, so restoring highlights to a re-uploaded PDF (section 5) looks feasible |

## 9. As built: phase 2 (2026-12-28)

In `alexandria/sync.py`, with the gate in `Exporter.verify`
(`alexandria/annotations.py`). Tests in `tests/test_sync.py`.

- **Plan categories:** `keep_annotated` became `archive_annotated`, with steps
  copy (only if needed), annotations, archive. `no_note_annotated` now also
  creates a note and archives, because export exists.
- **The gate reads the files on disk**, not the exporter's memory: the raw record
  has every live annotation at its current version, the Highlights file has
  every block ID, and every note links to it.
- **Added after the test: check again after trashing.** Since Zotero doesn't
  refuse a late highlight, `sync` re-runs the gate once the PDF is in the trash.
  If anything changed it restores the PDF and skips the paper; the next run
  exports the new highlight and archives it.
- **A highlight that reaches a trashed PDF later** (an iPad that was offline) is
  still picked up by `alexandria annotations`, through the paper's record.
- An unannotated PDF is still deleted outright, as before.
- `importer._pdf_stored` and `_attach_pdf` now ignore trashed attachments, so an
  old copy in the trash can't be mistaken for a finished upload.

### Findings: first real archive (2026-12-28)

- `sync --only archive --apply`, first with `--limit 1`, then the other 8: 9
  papers, 237 annotations, no gate refusals and no restores.
- 4 of the 9 PDFs were copied into Sorted-Papers first. Every local copy matches
  the cloud MD5.
- In Zotero, only the 9 attachments changed. They are in the trash with their
  annotations, and their parent items are kept.
- 8 raw records were rewritten, only to add the `alexandria_id` their notes had
  just been given. The Highlights files did not change.
- Still outside alexandria: the 3 annotated standalone PDFs (D8).
