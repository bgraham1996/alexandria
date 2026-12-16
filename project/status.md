# Alexandria — status and open items

_Last updated: 2026-12-16_

## Where things stand

- **Code:** **phases 1 and 2 of the storage plan are built** (2026-12-16).
  - `alexandria db rebuild` (SQLite ledger) and `alexandria doctor` (drift +
    sync plan) are read-only.
  - **`alexandria import` no longer touches Zotero.** It files the PDF into
    Sorted-Papers and writes the note, or links an existing note for the
    same DOI, with `pdf:` and `alexandria_id`. `--zotero` gives the old
    behaviour.
  - `uv run pytest` passes 58/58, all offline.
- **First live `doctor` run (2026-12-16):** of 208 cloud PDFs, 163 could be
  archived now (1.5 GB), 16 need copying into Sorted-Papers first, 12 stay
  (To Read / Reading), 8 stay because they are annotated, and only 6 have no note.
  See [storage-tiering.md §6](design/storage-tiering.md#6-migration-of-the-existing-library).
- **Zotero storage is nearly full:** 1,970.9 MB of a 2,000 MB quota on
  2026-12-14 (~29 MB free, a handful of papers). It is still the 2 GB plan.
  Once full, imports leave link-only items again (now reported as an error).
- **Plan to fix it:** [`design/storage-tiering.md`](design/storage-tiering.md).
  Only papers being read stay in Zotero storage, driven by the Obsidian reading
  status, with a SQLite ledger tracking every paper across Zotero, Obsidian and
  `Sorted-Papers`. Phases 1–2 of 4 built.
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
6. **Build phase 3:** `sync` (push / archive with the safety gates, `--dry-run`,
   events), then the migration clear-out.

Run `alexandria doctor --rebuild` any time to see the current state.

Until `sync` exists, a new paper only reaches the iPad via
`alexandria import --zotero`, which still needs quota.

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
