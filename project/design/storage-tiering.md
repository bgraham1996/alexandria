# Storage tiering: Obsidian-driven Zotero cloud sync, tracked in SQLite

- **Status:** Agreed; all four phases built 2026-12-16 (ledger + `doctor`, import without Zotero, `sync`, TUI picker). The archive clear-out ran on 2026-12-16: 185 papers, storage down to 390 MB of 2,000 MB.
- **Created:** 2026-12-14 (from discussions on 2026-11-16 and 2026-12-14)
- **Replaces:** the WebDAV approach in [TICKET-001](../tickets/001-self-hosted-webdav-storage.md)
- **Project status and open items:** [../status.md](../status.md)

## 1. Problem

Every imported paper is uploaded to Zotero as a stored attachment, so the Zotero
file-storage quota has to hold the whole library. On 2026-12-14 the account
reported **1,970.9 MB used of a 2,000 MB quota** (~29 MB free, i.e. a handful of
papers). Once full, uploads fail and imports leave link-only items.

Constraints:

- **The Zotero iPad app is the reader.** PDFs being read must be in Zotero's own
  file storage. WebDAV was ruled out (needs the LAN server reachable over HTTPS
  away from home, reported iOS sync bugs, backups become ours).
- **No bigger plan.** The next tier triples the cost and at ~8 MB per paper only
  buys ~500 more papers.
- Deduplication was done on 2026-11-16 and freed only ~67 MB.

## 2. Idea

Only papers that are actively being read need to be in the cloud. The Obsidian
reading status already says which papers those are, so use it to move PDFs in
and out of Zotero storage.

- **`Sorted-Papers` (local) is the permanent master copy of every PDF.**
- **The Zotero cloud holds copies of active papers only.**
- "Moving a paper out of the cloud" means deleting the cloud attachment after
  checking the local copy matches; nothing travels in that direction, so nothing
  can be lost in transit.
- The Zotero **metadata item is kept** when the attachment is removed. Metadata
  costs no quota, citations keep working, and re-pushing reuses the same item.

At 30–50 active papers, cloud use would drop to roughly 250–400 MB.

## 3. Lifecycle

The status vocabulary already exists in the vault (`Infrastructure/Vault
Structure.md`): `🟥 Not Read` → `🟪 To Read` → `🟨 Reading` → `🟩 Read` →
`Note Read`. No new values are needed.

| Step | What alexandria does | Note status |
|---|---|---|
| `alexandria import` | Looks up metadata (CrossRef/OpenAlex), renames the PDF into `Sorted-Papers`, writes the Obsidian note with a `pdf:` field. **No Zotero item.** | `🟥 Not Read` |
| User sets `🟪 To Read` (in Obsidian or the TUI picker), then `alexandria sync` | Creates or reuses the Zotero item, uploads the PDF, writes `zotero_key` into the note. | `🟪 To Read` |
| Reading on the iPad | — | `🟨 Reading` (user) |
| User sets `🟩 Read`, then `alexandria sync` | Verifies the local copy, checks for annotations, deletes the cloud attachment. Keeps the item. | `🟩 Read` |

`sync` reconciles both directions in one run:

- **Should be in the cloud:** `To Read`, `Reading`.
- **Should not be in the cloud:** `Not Read`, `Read`, `Note Read`.

Only notes that have a PDF in `Sorted-Papers` are considered. Most `To Read`
notes in the vault (773 of 774 on 2026-11-16) are LLM-created literature notes
with no PDF and must be ignored.

## 4. Tracking database (SQLite)

Today the only state is `~/.config/alexandria/export_state.json`, a flat list of
exported Zotero keys. Nothing records which note, PDF, Zotero item and cloud
attachment belong to the same paper; the 2026-11-16 clean-up (orphaned notes,
`(2)` duplicates, 106 cloud PDFs with no note) had to reconstruct that by hand.

A SQLite database at `~/.config/alexandria/alexandria.db` becomes the **ledger**
that links them and records what alexandria did.

### 4.1 Principles

1. **Each system stays authoritative for its own data.** Obsidian holds the
   reading status (intent), `Sorted-Papers` holds the PDF bytes, Zotero holds
   metadata and annotations. The DB caches what it last saw but never overrides
   a source; it records links and history.
2. **Stable identifiers, not names.**
   - PDFs by SHA-256, so renames and moves don't lose them.
   - Notes by a generated `alexandria_id` in frontmatter (decided
     2026-12-16), not by note title or path. DOI and `zotero_key` are still
     recorded alongside, but are not the key: some papers have no DOI, and
     phase-2 imports have no Zotero item yet.
   - Zotero by item key and attachment key (plus the attachment MD5 Zotero
     reports).
3. **Intent before action.** Before any upload or cloud delete, `sync` writes a
   `pending` event, then marks it `done` or `failed`. A crashed run leaves an
   exact record of what was unfinished.
4. **Rebuildable.** `alexandria db rebuild` re-derives all links by scanning the
   vault, `Sorted-Papers` and Zotero. The DB must never be the only copy of
   anything. It replaces `export_state.json`.

### 4.2 Schema (sketch)

```sql
CREATE TABLE papers (
  id         INTEGER PRIMARY KEY,
  doi        TEXT UNIQUE,
  arxiv_id   TEXT UNIQUE,
  title      TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE TABLE files (            -- PDFs in Sorted-Papers
  id        INTEGER PRIMARY KEY,
  paper_id  INTEGER REFERENCES papers(id),
  path      TEXT NOT NULL,
  sha256    TEXT NOT NULL UNIQUE,
  md5       TEXT NOT NULL,      -- to compare with Zotero's attachment md5
  size      INTEGER NOT NULL,
  last_seen TEXT NOT NULL
);

CREATE TABLE notes (            -- Obsidian paper notes
  id          INTEGER PRIMARY KEY,
  paper_id    INTEGER REFERENCES papers(id),
  path        TEXT NOT NULL,
  note_id     TEXT,             -- frontmatter identifier
  status_seen TEXT,             -- cached; Obsidian is the truth
  last_seen   TEXT NOT NULL
);

CREATE TABLE zotero (           -- Zotero items and their stored attachment
  id               INTEGER PRIMARY KEY,
  paper_id         INTEGER REFERENCES papers(id),
  item_key         TEXT UNIQUE NOT NULL,
  attachment_key   TEXT,        -- NULL when not in the cloud
  attachment_md5   TEXT,
  annotation_count INTEGER,
  last_seen        TEXT NOT NULL
);

CREATE TABLE events (           -- append-only history
  id        INTEGER PRIMARY KEY,
  paper_id  INTEGER REFERENCES papers(id),
  ts        TEXT NOT NULL,
  action    TEXT NOT NULL,      -- imported, pushed, archived, relinked, ...
  state     TEXT NOT NULL,      -- pending, done, failed
  detail    TEXT                -- JSON: error message, sizes, keys
);
```

**As built (phase 1, `alexandria/db.py`)**, the schema differs from the sketch:

- Attachments have their own `attachments` table (an item can have several
  PDFs, each with its own MD5 and annotation count). `zotero_items` holds the
  top-level items, with an `exported` flag read from `export_state.json`.
- `files` and `notes` record `matched_by`, i.e. which evidence linked them.
  The order is attachment MD5, then the note's `pdf:` field, then `zotero_key`,
  then DOI, then a unique exact title (journal-name titles never match).
- `events` refers to papers by a stable text `ref` (DOI / key / SHA-256), not
  `paper_id`, because ids are reassigned on every rebuild. It is the only table
  a rebuild keeps.
- `papers.arxiv_id` was left out (no source fills it yet).
- Unchanged files reuse their hashes (same path, size and mtime); `--rehash`
  forces a full re-hash.
- The exporter still uses `export_state.json`, and that is now deliberate
  (2026-12-16, phase 2). It only lists which tagged Zotero items were already
  turned into notes. In the DB it would have to live outside the rebuildable
  tables and would be the only copy, which goes against principle 4. Its
  role also shrinks: new papers no longer go through Zotero tagging.

### 4.3 What it enables

- **`alexandria doctor`** (read-only) reports drift:
  - note with no PDF / PDF with no note;
  - cloud attachment with no matching local copy;
  - note pointing at a deleted Zotero item;
  - duplicate DOIs across items or notes;
  - unfinished `pending` events;
  - cloud use vs quota, and what `sync` would change.
- **Safety gates for `sync`:** a cloud delete is refused unless the local file's
  MD5 matches the attachment MD5 **and** the attachment has zero annotations.
- **Per-paper history:** when a PDF went up, when it came back, and why.

## 5. Annotations

Highlights made in the Zotero iPad app are stored in Zotero's database as
children of the attachment, **not** in the PDF. Deleting the attachment deletes
them, and API deletes skip the trash.

*(Superseded 2026-12-28: `sync` exports annotations, then archives; see
[annotation-export.md](annotation-export.md).)*

Decision for v1: **`sync` never deletes an attachment that has annotations.**
Such papers stay in the cloud and `doctor` lists them. Exporting annotations into
the Obsidian note (text, comment, page) before archiving is deferred; it needs
verifying against the API first.

## 6. Migration of the existing library

Pre-flight on 2026-11-16 (read-only) of the cloud PDFs:

| Group | Count | Plan |
|---|---|---|
| Stored PDFs in Zotero | 230 (~1,964 MB) | — |
| Byte-identical copy already in `Sorted-Papers` | 206 | — |
| Only in `~/Zotero/storage` (verified) | 24 (54 MB) | **Copy into `Sorted-Papers` first**; Zotero desktop removes its local copy when the cloud one goes |
| Note status `🟥 Not Read` | 123 | Remove from cloud (agreed) |
| Note status `🟪 To Read` | 1 | Keep in cloud |
| No Obsidian note, unannotated | 95 | Create `🟥 Not Read` notes, then archive (decided 2026-12-16) |
| No Obsidian note, annotated | 11 (213 highlights) | Keep in cloud until annotation export exists (decided 2026-12-16) |

The clear-out runs through `sync` itself (with `--dry-run` first) so it uses the
same tested code path.

**`doctor` on 2026-12-16** (first live run, read-only) regenerated these numbers
and changes the picture of the "no note" group:

| What `sync` would do | Papers | Size |
|---|---|---|
| Archive, local copy verified | 163 | 1,502.5 MB |
| Archive after copying the cloud PDF into Sorted-Papers | 16 | unknown (no local twin) |
| Stays: To Read / Reading | 12 | 51.1 MB + 1 unknown |
| Stays: annotated | 8 | 5.4 MB + 4 unknown |
| No note: create note, then archive | 1 + 5 needing a copy | 1.9 MB + 5 unknown |
| Push (To Read, not in cloud) | 1 | — |

- There are 208 stored PDFs (230 in November) and 336 annotations (213 in
  November). Archiving frees about 1.5 GB.
- **Only 6 cloud PDFs truly have no note, not 106.** Most of the November
  "no note" group have notes that carry a DOI but no `zotero_key` (78 papers),
  or match on exact title (11). The November count went by `zotero_key` only.
- The 26 cloud PDFs with no byte-identical local copy have to be downloaded
  into Sorted-Papers before archiving. This is the "copy first" step; November
  counted 24.

## 7. Build plan

Each phase is a branch + PR; nothing destructive until phase 3.

1. **DB + `db rebuild` + `doctor`**: read-only. Gives an inventory of the
   current state with no risk. **Built 2026-12-16** (`alexandria/db.py`,
   `alexandria/doctor.py`, `tests/test_db.py`). `export_state.json` stays
   (see 4.2).
2. **Import without Zotero**: `import` writes the note (from the CrossRef
   record rather than a Zotero item, which needs a small refactor of the
   exporter's note builder) and DB rows; sets `🟥 Not Read` and `pdf:`.
   **Built 2026-12-16** (`alexandria/filing.py`, `tests/test_filing.py`):
   - `alexandria import` now files each paper: the PDF moves into
     Sorted-Papers (title-named, as before) and a note is written with
     `🟥 Not Read`, `pdf: "<filename>"` and a new `alexandria_id`.
   - **If a note for the paper already exists** (same DOI, or a unique exact
     title when the note has no DOI), the import adds `pdf:` and
     `alexandria_id` to that note instead. This covers the LLM-created
     `To Read` notes. Nothing else in the note changes, including its status.
   - It skips the PDF (leaving it in the inbox) when identical bytes are
     already in Sorted-Papers, or when the matched note's `pdf:` file exists.
   - "DB rows" are events: `imported` is written as `pending` before the
     move and set to `done` or `failed` after. The derived tables come from
     the next `db rebuild`, which links the file through the `pdf:` field.
   - `--zotero` keeps the old Zotero-item + upload path. Until phase 3's
     `sync` exists, it is the only way to get a new paper onto the iPad.
   - Side fix: `build_note` now JSON-quotes title, authors and publication,
     so titles containing `"` no longer produce invalid YAML.
3. **`sync`** — push and archive with the safety gates, `--dry-run`, events.
   Then the migration clear-out. **Built 2026-12-16** (`alexandria/sync.py`,
   `tests/test_sync.py`). **The clear-out ran on 2026-12-16**:
   `--only archive`, first `--limit 3`, then the rest. That was 185 papers
   and 187 attachments deleted, 22 PDFs downloaded first, 6 notes written,
   and no gate refusals. Quota use went from 1,970.9 MB to 390.0 MB. A
   follow-up fix: the linker now attaches byte-identical extra copies
   (`… (2).pdf`) to their paper ("same-bytes"), which previously only
   linked through the cloud attachment's MD5.
   - It is a dry run unless `--apply`, and rebuilds the ledger first
     (`--no-rebuild` skips that). `--only archive|push` and `--limit N` allow
     doing a few papers at a time. Archiving runs before pushing so space is
     freed first.
   - Steps per paper: **copy** (download a cloud-only PDF into Sorted-Papers;
     it must match the attachment MD5), **note** (write a `🟥 Not Read` note
     from the Zotero item, answering Q6), **archive** (delete the attachment
     and keep the item), **push** (upload onto the existing item, or a new
     item from CrossRef by DOI, else from the note's frontmatter).
   - The gates are re-checked live just before each delete, not taken from
     the ledger:
     - no note for the paper says To Read / Reading;
     - the attachment's current MD5 equals a local file re-hashed at that
       moment;
     - the attachment has no child items (annotations).
     A refused gate skips the paper. An unexpected error stops the run.
   - Before deleting, `sync` writes `pdf:`, plus `zotero_key` and
     `alexandria_id` if missing, into every note of the paper. Once the
     attachment is gone there is no MD5 to link the local file by, so the
     note's `pdf:` field carries the link. After the delete it confirms the
     attachment is really gone.
   - This also gives every archived paper's note an `alexandria_id`, which
     largely answers how existing notes get one.
   - Live dry run on 2026-12-16 matched `doctor`: 163 archive, 16 copy +
     archive, 1 note + archive, 5 copy + note + archive, 1 push.
4. **TUI paper picker** — browse notes with PDFs, flip status, run `sync`.
   **Built 2026-12-16** (`alexandria/picker.py` holds the logic,
   `PapersScreen` / `ConfirmScreen` are in `alexandria/tui.py`,
   `tests/test_picker.py`).
   - `alexandria tui`, then `p`, opens a table of every paper with a PDF:
     status, ☁ in cloud (✎n = annotations), local copy, what `sync` would do,
     and the title.
   - Keys `1`–`4` set Not Read / To Read / Reading / Read (`5` = Note Read)
     in **every** note of the paper, so it also settles notes that disagree.
     The line is written bare, in the vault's style
     (`Reading Status: 🟪 To Read`). The row's sync plan updates at once.
   - `/` filters by title words; `f` cycles all → changes → cloud → local.
   - `s` runs a `sync` dry run into the log pane. `A` applies, but only after
     a confirmation dialog whose focus starts on Cancel; the ledger is
     rebuilt again afterwards. `R` rebuilds the ledger.
   - Papers with no note can't be flipped (`sync` writes their notes).

## 8. Open questions

Questions 1–4 were decided on 2026-12-16 (see section 9).

1. ~~**106 cloud PDFs with no note**~~ → **Decided:** create `🟥 Not Read`
   notes for the 95 unannotated ones and archive them through `sync`.
   *(2026-12-16: `doctor` finds only 6 truly without a note; see section 6.
   The rule stands, but the group is small.)*
2. ~~**11 annotated PDFs**~~ → **Decided:** they stay in the cloud until
   annotation export exists (this matches the v1 gate). *(2026-12-16: these
   now show up as 8 annotated papers that do have notes.)*
3. ~~**Note identifier**~~ → **Decided:** a new `alexandria_id` in frontmatter.
   **Format decided 2026-12-16: a ULID**, 26 Crockford base32 characters
   (48-bit ms timestamp + 80 random bits), e.g.
   `alexandria_id: "01JFB6Y8X3K9QH2M4TCRV7DPZN"`. It sorts by creation time
   and needs no coordination. Writers should quote it in YAML. The generator
   is `alexandria.db.new_alexandria_id()`. **One ID per paper (2026-12-16):**
   when a paper has several notes they all carry the same ID; `import` and
   `sync` copy the earliest valid one onto every note of the paper. `doctor` flags an ID
   shared by *different* papers (Obsidian's "duplicate note" copies
   frontmatter), notes of one paper with different IDs, and malformed IDs. Still open: how existing notes get one (probably an opt-in
   command with a dry run, not `db rebuild`, which stays read-only).
4. ~~**What triggers `sync`**~~ → **Decided:** manual (`alexandria sync`) and
   the TUI picker only; `import`/`library` never run it.
5. **Annotation export** (section 5): format and where it lands in the note.
   *Built 2026-12-27/28, see [annotation-export.md](annotation-export.md).*
   `sync` now archives annotated PDFs after exporting them.
6. ~~**Notes for the 95 (new, from Q1)**~~ → **Done in phase 3:** `sync`
   builds them with the exporter's `build_note` from the Zotero item, just
   before archiving. Only 6 papers need one now (see section 6).

## 9. Decisions so far

| Date | Decision |
|---|---|
| 2026-11-16 | WebDAV rejected: the iPad app is the reader and remote access to the LAN server isn't wanted. |
| 2026-11-16 | Reading status in Obsidian drives cloud placement; `alexandria sync` reconciles; TUI can also pick papers. |
| 2026-11-16 | Existing `Not Read` papers leave the cloud, keeping a copy in `Sorted-Papers`. |
| 2026-11-16 | Annotations out of scope for the first version; browser-connector items are a non-issue. |
| 2026-12-14 | Add a SQLite ledger (section 4): links + event log, rebuildable, never authoritative over a source. |
| 2026-12-16 | The 95 unannotated cloud PDFs with no note get `🟥 Not Read` notes and are archived like the rest. |
| 2026-12-16 | The 11 annotated no-note PDFs (213 highlights) stay in the cloud until annotation export exists. |
| 2026-12-16 | Notes are identified by a new frontmatter `alexandria_id`; DOI / `zotero_key` are recorded but are not the key. |
| 2026-12-16 | `sync` runs only manually or from the TUI, never as a side effect of `import` / `library`. |
| 2026-12-16 | `alexandria_id` is a ULID (26-char Crockford base32, time-sortable), quoted in frontmatter. |
