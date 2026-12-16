# Alexandria — status and open items

_Last updated: 2026-12-16_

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
  - `uv run pytest` passes 78/78, all offline (`sync` is tested against a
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
- **Plan to fix it:** [`design/storage-tiering.md`](design/storage-tiering.md).
  Only papers being read stay in Zotero storage, driven by the Obsidian reading
  status, with a SQLite ledger tracking every paper across Zotero, Obsidian and
  `Sorted-Papers`. All 4 phases built. The migration clear-out is still to run.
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
5. **First real import:** a dry run on 2026-12-16 found 2 new papers, 1 link
   to an existing note and 1 duplicate in `Unsorted-PDFs`. Run
   `alexandria import --dry-run`, then `alexandria import`.
6. ~~Build phase 3~~. Done on 2026-12-16 (`alexandria/sync.py`).
7. ~~Migration clear-out (archive)~~. Done on 2026-12-16; see above.
   **Still to do: `alexandria sync --only push --apply`** (1 paper). The
   candidate, "Microalgae cultivation…", has two notes that disagree on
   status (Not Read / To Read). Fix that first if it shouldn't go up.
   A few downloaded PDFs have awkward names from markup in their Zotero
   titles (e.g. "…Channel in iDrosophilai.pdf"). They link correctly. New
   files are now named cleanly; renaming an old one means updating its
   note's `pdf:` too.
8. ~~Phase 4~~. Done on 2026-12-16 (Papers screen in `alexandria tui`). It
   is also a convenient way to review and fix statuses before the
   clear-out. Filter `f` → "changes" shows exactly what `sync` would touch.
9. **Later:** annotation export (Q5), which is what unblocks the annotated
   papers staying in the cloud.

Run `alexandria doctor --rebuild` any time to see the current state.

## How to re-check the quota

`alexandria doctor --quota` does this automatically. The Zotero API has no quota endpoint. Request upload authorisation for a
hypothetical ~3.5 GB replacement of an existing attachment (POST
`/users/<id>/items/<attachmentKey>/file` with `If-Match: <its md5>` and
`filesize=3500000000`). Zotero answers `413` with the headers
`Zotero-Storage-Quota` and `Zotero-Storage-Usage` (MB) and uploads nothing.
Sizes over 4 GB are rejected with a `400` before the quota check.

## Open housekeeping (verified 2026-12-14)

- [ ] **Test item `CI6H7XB5`** ("Sharing Detailed Research Data…", tag
      `alexandria-test`) is still in the real Zotero library from the
      2026-11-15 live test. Delete it in Zotero if not wanted.
- [ ] **"Tracing the spread of Celtic languages…"** (`AANHR3P6`) is link-only,
      with no stored PDF; the PDF needs re-downloading.
- [ ] **`journal.pbio.3002328.pdf`** (5.9 MB) is waiting in `Unsorted-PDFs`.
      It may not fit in the remaining quota.
- [ ] **Two orphaned notes** in the vault's `Papers` folder have no Zotero item:
      "Causal Concepts in Biology… (2)" and "On mechanisms, pathways and their
      models (2)". Keep or delete.
- [ ] **Six "Proceedings of the National Academy of Sciences" notes** (plain,
      `2`, `(2)`–`(5)`) come from older imports that took the journal name as
      the title. Re-title from their DOIs.
- [ ] **`project/metadata.json`** is an empty untracked file (2026-11-18) in
      the main checkout. Commit, ignore or delete.
- [ ] **New from `doctor` (2026-12-16):**
  - 17 notes have a `zotero_key` that is no longer in the library (mostly
    left over from the 2026-11-16 dedupe). Re-point them or drop the key.
  - 26 PDFs exist twice in Sorted-Papers (`… (2).pdf` copies with identical
    bytes).
  - 9 PDFs match no paper, including the "Proceedings…" and "Genomes of
    Prochlorococcus…" copies.
  - 4 papers have two notes that disagree on reading status. `sync` will
    treat them as To Read.
  - Run `alexandria doctor` for the full lists.
- [ ] **GitHub SSH key is rejected** for this repo; pushes have gone over HTTPS
      via `gh`. Local `master` has unpushed commits.

## Backups from the 2026-11-16 clean-up

In `~/.config/alexandria/`: `dedupe-backup-2026-11-16.json` (metadata of the 13
deleted Zotero items) and `removed-notes-2026-11-16/` (32 notes moved or copied out of the
vault). Delete them once you are happy with the clean-up.
