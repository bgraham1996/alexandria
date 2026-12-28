# Maintenance and troubleshooting

## The ledger

`~/.config/alexandria/alexandria.db` is a SQLite file that records which note,
which PDF in Sorted-Papers and which Zotero item belong to the same paper. It also
keeps a history of everything `import` and `sync` did.

- It is **never the only copy of anything.** Your notes, PDFs and Zotero stay in
  charge of their own data, and the ledger can be deleted and rebuilt:

  ```bash
  alexandria db rebuild
  ```

- `sync` and `doctor --rebuild` rebuild it for you. A rebuild reads your whole
  Zotero library (about a minute). It only re-hashes PDFs that changed.
- Only the history survives a rebuild. Deleting the file loses that history,
  nothing else.

It links things in this order: identical file contents (a cloud PDF and a local
PDF with the same checksum), then the note's `pdf:` field, its `zotero_key`, its
DOI, an exact title match, and finally "same bytes as a PDF that is already
linked" (extra copies like `… (2).pdf`). Generic titles like "Proceedings of the
National Academy of Sciences" never match on title.

## doctor

```bash
alexandria doctor --rebuild          # fresh report
alexandria doctor --rebuild --quota  # plus your Zotero storage quota
```

The report has three parts:

1. **Totals and cloud usage**: papers, Zotero items, PDFs, notes, and how much
   cloud storage your stored PDFs take. Sizes come from their local copies;
   "of unknown size" means there's no local copy yet.
2. **What `sync` would do**: the same plan `sync` uses, with how much space
   archiving would free.
3. **Drift**: places where the three systems disagree:

| Check | What to do about it |
|---|---|
| Cloud PDF with no byte-identical copy in Sorted-Papers | Nothing urgent. `sync` downloads it before archiving. |
| PDF in Sorted-Papers matched to no paper | Usually a badly named file. Rename it to the paper's title, or add `pdf: "<file name>"` to the right note. |
| PDF in Sorted-Papers with no note | Give it a note, e.g. move the PDF back to the inbox and run `import`. |
| Note whose zotero_key is not in the library | The Zotero item was deleted or merged. Fix or remove the `zotero_key` line; a `sync` that pushes or archives the paper replaces it with the current item's key. |
| Note with a zotero_key but no PDF anywhere | Find the PDF and `import` it (it will link to that note). |
| Several Zotero items for one paper | Duplicates in Zotero. Merge them in Zotero desktop. |
| Several notes for one paper | Duplicate notes. Merge them, or keep both (they are handled together). |
| Notes for one paper disagree on reading status | Set the status once from the [TUI](tui.md); it updates all of them. Until then `sync` treats the paper as To Read. |
| Same PDF bytes at several paths | Duplicate files (often `… (2).pdf`). Delete the extra copy. |
| Zotero PDF attachment with nothing stored | An upload that never finished. Re-download the PDF and `import` it. |
| Zotero PDF with no parent item | Alexandria can't track it or export its highlights. In Zotero desktop, right-click it and choose Create Parent Item. |
| alexandria_id shared by different papers | A note was duplicated in Obsidian and then turned into another paper. Delete the `alexandria_id` line from the copy; the next import or sync gives it a new one. |
| Notes for one paper have different alexandria_ids | Each paper has one ID, shared by all its notes. The next `import` or `sync` that touches the paper copies the earliest ID onto every note; or copy it by hand. |
| alexandria_id that is not a valid ULID | It was edited by hand. Delete the line and let Alexandria write a new one. |
| Unfinished (pending) events | An `import` or `sync` was interrupted. Run `doctor --rebuild` and `sync` again; both are safe to repeat. |

## Storage quota

```bash
alexandria doctor --quota
```

Zotero has no "how much space do I have" API. Alexandria asks permission to
upload a 3.5 GB file, which Zotero refuses, and the refusal includes your quota
and usage. Nothing is uploaded.

If uploads fail with "Zotero storage quota exceeded", archive finished papers
first (`alexandria sync --only archive --apply`), then push again.

## Common messages

**`SKIPPED (safety gate): …` during sync.** A paper failed one of the checks
made right before deleting. The paper is left alone and everything else carries
on.

| Reason | Meaning |
|---|---|
| `a note now says To Read / Reading` | You changed the status after the plan was made. Nothing to do. |
| `no verified local copy of attachment …` | The local PDF is missing or has changed. Run `doctor --rebuild` and check that PDF. |
| `attachment … has annotations that changed since the export` | You annotated it while `sync` was running. Run sync again. |
| `…; restored from the trash, run sync again` | The same, caught just after the PDF was trashed. It has been put back. |
| `unreadable record …` / `unexpected content in record …` | The raw copy in `Sorted-Papers/.annotations/` is missing or damaged. Run `alexandria annotations --apply` while the PDF is still in the cloud. |
| `attachment … has a child that can't be exported` | It has an area or ink annotation. Only text highlights, underlines and notes can be exported, so the PDF stays in the cloud. |
| `… was built from record(s) that are missing or unreadable` | A raw copy from an earlier reading is gone. Restore it from a backup; the Highlights file is left as it is. |
| `download of … does not match its MD5` | The download was incomplete. Run sync again later. |

**`STOPPED on an unexpected error`.** `sync` stops at the first surprise. The
step it was on is recorded as failed. Run `alexandria doctor --rebuild` to see
where things stand, then run `sync` again. Steps that already finished are not
repeated.

**`partial` from import.** The PDF was moved into Sorted-Papers but the note
could not be written. Fix the cause (shown in the message), then add the note,
e.g. move the PDF back to the inbox and import again.

**A paper stays in the cloud even though it's Read.** `sync` refused it: run
`alexandria sync` with `--apply` again and look up the reason above.

**You archived an annotated paper by mistake.** Restore its PDF from the trash in
Zotero desktop; the highlights come back with it. Zotero empties old items from its
trash automatically (after 30 days by default). After that you still have the
Highlights file and the raw copy, but not the highlights on the PDF itself.

**Sync says "no PDF to push".** The note is To Read but Alexandria can't find its
PDF. Put the PDF in the inbox and `import` it; it will link to the note.

**The status I typed isn't recognised.** Use the exact values from
[the reading workflow](reading-workflow.md#reading-statuses), or set it from the
TUI.

## Safe habits

- Run `alexandria sync` (dry run) before `--apply`, and use `--limit` when
  you're about to archive a lot.
- `doctor --rebuild` after big changes in Zotero or the vault.
- Sorted-Papers is your only permanent copy of archived PDFs, so back it up.
