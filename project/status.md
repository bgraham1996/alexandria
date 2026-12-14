# Alexandria — status and open items

_Last updated: 2026-12-14_

## Where things stand

- **Code:** `master` is stable. The import/export/backfill CLI and TUI work, and
  `uv run pytest` passes 21/21. The last code change was PR #1 (2026-11-16):
  title-based duplicate check, retrying uploads onto link-only items, skipping
  component DOIs, and the exporter re-pointing existing notes instead of writing
  `Title (2).md`.
- **Zotero storage is nearly full:** 1,970.9 MB of a 2,000 MB quota on
  2026-12-14 (~29 MB free, a handful of papers). It is still the 2 GB plan.
  Once full, imports leave link-only items again (now reported as an error).
- **Plan to fix it:** [`design/storage-tiering.md`](design/storage-tiering.md).
  Only papers being read stay in Zotero storage, driven by the Obsidian reading
  status, with a SQLite ledger tracking every paper across Zotero, Obsidian and
  `Sorted-Papers`. Designed, **not built**.
- **WebDAV** ([TICKET-001](tickets/001-self-hosted-webdav-storage.md)) is
  superseded by that plan.

## Next step

1. Answer open questions 1–3 in
   [storage-tiering.md §8](design/storage-tiering.md#8-open-questions)
   (the 95 unannotated cloud PDFs with no note, the 11 annotated PDFs,
   `alexandria_id` in frontmatter).
2. Build phase 1: the SQLite DB, `alexandria db rebuild` and `alexandria doctor`
   (all read-only).

Until the plan is built, avoid importing large PDFs; they will fail on quota.

## How to re-check the quota

The Zotero API has no quota endpoint. Request upload authorisation for a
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
- [ ] **GitHub SSH key is rejected** for this repo; pushes have gone over HTTPS
      via `gh`. Local `master` has unpushed commits.

## Backups from the 2026-11-16 clean-up

In `~/.config/alexandria/`: `dedupe-backup-2026-11-16.json` (metadata of the 13
deleted Zotero items) and `removed-notes-2026-11-16/` (32 notes moved or copied out of the
vault). Delete them once you are happy with the clean-up.
