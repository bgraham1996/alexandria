# Alexandria — status and open items

_Last updated: 2026-12-29_

## Where things stand

- **Code:** **all four phases of the storage plan are built** (2026-12-16).
  - **TUI Papers screen** (`alexandria tui` → `p`): browse papers with a PDF,
    set reading status with `1`–`4`, and run `sync` (dry run `s`, apply `A`
    with confirmation).
  - **`alexandria sync`** pushes To Read / Reading papers to Zotero and
    archives the rest, behind live safety gates. It is a dry run unless
    `--apply`. The archive clear-out was **run on 2026-12-16** (see below).
  - `alexandria db rebuild` (SQLite ledger) and `alexandria doctor` (drift +
    sync plan) are read-only.
  - **`alexandria import` no longer touches Zotero.** It files the PDF into
    Sorted-Papers and writes the note, or links an existing note for the
    same DOI, with `pdf:` and `alexandria_id`. `--zotero` gives the old
    behaviour.
  - **One `alexandria_id` per paper** (2026-12-16): `import` and `sync`
    give every note of a paper the earliest existing ID; `sync` replaces a
    `zotero_key` whose item is gone. `doctor` flags notes of one paper with
    different IDs.
  - `uv run pytest` passes 122/122, all offline (`sync` is tested against a
    fake Zotero, the TUI through Textual's headless pilot).
  - **User docs** are in [`docs/`](docs/README.md).
- **First live `doctor` run (2026-12-16):** of 208 cloud PDFs, 163 could be
  archived now (1.5 GB), 16 need copying into Sorted-Papers first, 12 stay
  (To Read / Reading), 8 stay because they are annotated, and only 6 have no note.
  See [storage-tiering.md §6](design/storage-tiering.md#6-migration-of-the-existing-library).
- **Clear-out done (2026-12-16):**
  - `sync --only archive --apply` archived 185 papers in two runs (3, then
    182): 187 cloud attachments deleted, 22 cloud-only PDFs downloaded into
    Sorted-Papers first, and 6 notes written. There were no safety-gate skips
    or failures.
  - **Zotero storage went from 1,970.9 MB to 390.0 MB of 2,000 MB
    (1,610 MB free).** 21 PDFs remain in the cloud: 12 To Read / Reading,
    plus the annotated papers.
- **Annotated papers archived (2026-12-28):** all 9 finished annotated papers
  were exported (237 annotations) and their PDFs moved to the Zotero trash. No
  gate refusals; highlights intact in the trash, local copies verified by MD5.
  Only the 15 To Read / Reading papers alexandria tracks are still in the cloud,
  and `sync` has nothing left to do.
- **Library cleanup (2026-12-16), all from `doctor`'s drift list:**
  - First real `import` (2 new papers) and `sync --only push --apply`
    (Microalgae, after fixing its status) are done.
  - Duplicate notes merged (7 papers), 29 byte-identical duplicate PDFs
    removed, 7 unmatched PDFs re-imported, junk "Proceedings of the National
    Academy of Sciences" notes rebuilt from Zotero, 16 stale `zotero_key`s
    fixed (14 pointed at items in the Zotero trash and were unlinked), and
    the 13 empty Zotero attachments fixed (11 deleted, 2 uploaded).
  - **Afterwards (2026-12-16):** `doctor` showed no unmatched PDFs, duplicate notes or PDFs,
    stale keys or empty attachments. Zotero storage was **419.4 MB of
    2,000 MB**: 13 To Read / Reading and 9 annotated papers in the cloud.
  - Removed notes and PDFs went to the macOS Trash; Zotero was only changed
    with explicit approval.
  - **`Unsorted-PDFs` sorted (2026-12-16):** 20 byte-identical copies of
    files already filed elsewhere went to the Trash, and 9 philosophy papers
    were filed with notes (two were scans, identified from page images).
    Left on purpose: personal documents and a few science files (a bioRxiv
    preprint, eLife 78092, `alphagenome-atlas`, `mke,+ure`, the Alon
    textbook).
- **Plan to fix it:** [`design/storage-tiering.md`](design/storage-tiering.md).
  Only papers being read stay in Zotero storage, driven by the Obsidian reading
  status, with a SQLite ledger tracking every paper across Zotero, Obsidian and
  `Sorted-Papers`. All 4 phases built, and the migration clear-out is done.
- **WebDAV** ([TICKET-001](tickets/001-self-hosted-webdav-storage.md)) is
  superseded by that plan.

## Next step

1. ~~Answer open questions 1–3~~. Decided on 2026-12-16 (questions 1–4; see
   [storage-tiering.md §8–9](design/storage-tiering.md#8-open-questions)).
2. ~~Build phase 1~~. Done on 2026-12-16 (`alexandria/db.py`, `alexandria/doctor.py`).
3. ~~Pick the `alexandria_id` format~~. A ULID, decided on 2026-12-16; the
   generator is `alexandria.db.new_alexandria_id()`. Still to decide: how
   existing notes get one. Import writes one into every note it creates or links.
4. ~~Build phase 2~~. Done on 2026-12-16 (`alexandria/filing.py`). The
   exporter keeps `export_state.json` on purpose (see design §4.2).
5. ~~First real import~~. Done on 2026-12-16 (2 new papers), and the inbox
   was sorted the same day (see above). `import` still can't read scanned
   PDFs (no OCR) and skips papers whose metadata lookup fails; those need
   identifying by hand.
6. ~~Build phase 3~~. Done on 2026-12-16 (`alexandria/sync.py`).
7. ~~Migration clear-out (archive)~~. Done on 2026-12-16; see above.
   ~~`sync --only push --apply`~~ done on 2026-12-16 (Microalgae).
   A few downloaded PDFs have awkward names from markup in their Zotero
   titles (e.g. "…Channel in iDrosophilai.pdf"). They link correctly. New
   files are now named cleanly; renaming an old one means updating its
   note's `pdf:` too.
8. ~~Phase 4~~. Done on 2026-12-16 (Papers screen in `alexandria tui`). It
   is also a convenient way to review and fix statuses before the
   clear-out. Filter `f` → "changes" shows exactly what `sync` would touch.
9. **In Zotero desktop (yours):** empty the Zotero trash once you are happy
   with the 2026-12-28 archive. It holds those 9 PDFs (about 14 MB), which
   count against the quota until then; emptying it is permanent. Merge or delete the 2 extra "Lineage priming" items (`VICLHI3F`,
   `UXQBM2CS`); the note uses the final version (`GRGP8FRU`).
10. ~~Annotation export (Q5)~~. Done, see
   [annotation-export.md](design/annotation-export.md):
   - phase 1, `alexandria annotations`: built and run on 2026-12-27 (10 papers,
     257 annotations);
   - phase 2, `sync` archives a paper once its highlights are exported: built
     and run on 2026-12-28 (9 papers; the tenth is To Read, so it stays).
11. **In Zotero desktop (yours):** 7 PDFs have no parent item, so alexandria
   doesn't track them (`doctor` lists them). Three are annotated:
   `BF297TV7`, `YVP9DJFA`, `22U8QCIZ`. Use "Create Parent Item" on each,
   then run `alexandria annotations --apply` to export their 75 annotations.

Run `alexandria doctor --rebuild` any time to see the current state.

## How to re-check the quota

`alexandria doctor --quota` does this automatically. The Zotero API has no quota endpoint. Request upload authorisation for a
hypothetical ~3.5 GB replacement of an existing attachment (POST
`/users/<id>/items/<attachmentKey>/file` with `If-Match: <its md5>` and
`filesize=3500000000`). Zotero answers `413` with the headers
`Zotero-Storage-Quota` and `Zotero-Storage-Usage` (MB) and uploads nothing.
Sizes over 4 GB are rejected with a `400` before the quota check.

## Open housekeeping (verified 2026-12-16)

- [ ] **Test item `CI6H7XB5`** ("Sharing Detailed Research Data…", tag
      `alexandria-test`) is still in the real Zotero library from the
      2026-11-15 live test. Delete it in Zotero if not wanted.
- [x] **`project/metadata.json`** now holds the project code, `ALX001`
      (2026-12-29). It links the repo to the "Project Alexandria" note in the
      vault through `neo-juno`. Update its `version` with `pyproject.toml`.
- [x] Celtic languages PDF (fetched from the open-access copy), the
      `journal.pbio.3002328.pdf` duplicate, the two "(2)" notes, the six
      "Proceedings of the National Academy of Sciences" notes, stale
      `zotero_key`s, duplicate PDFs, unmatched PDFs and status conflicts:
      all resolved on 2026-12-16 (see "Library cleanup" above).
  - Run `alexandria doctor` for the full lists.
- [ ] **GitHub SSH key is rejected** for this repo; pushes have gone over HTTPS
      via `gh`.

## Backups

From the annotation export and archive, in `~/.config/alexandria/`:
`note-backup-2026-12-27-annotations/` and `note-backup-2026-12-28-archive/`
(notes, Highlights files and raw records as they were before each run). Delete
them once you are happy with the results.

### From the 2026-11-16 clean-up

In `~/.config/alexandria/`: `dedupe-backup-2026-11-16.json` (metadata of the 13
deleted Zotero items) and `removed-notes-2026-11-16/` (32 notes moved or copied out of the
vault). Delete them once you are happy with the clean-up.
