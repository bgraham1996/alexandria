# Storage tiering: Obsidian-driven Zotero cloud sync, tracked in SQLite

- **Status:** Proposed (design agreed in discussion; nothing built yet)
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
   - Notes by an ID in frontmatter (DOI / `zotero_key`, or a new
     `alexandria_id`), not by note title or path.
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
| No Obsidian note | 106 | See open questions |
| …of which annotated | 11 (213 highlights) | Keep in cloud (annotation gate) |

The clear-out runs through `sync` itself (with `--dry-run` first) so it uses the
same tested code path. These numbers are from November; `doctor` should
regenerate them before anything is deleted.

## 7. Build plan

Each phase is a branch + PR; nothing destructive until phase 3.

1. **DB + `db rebuild` + `doctor`** — read-only. Gives an inventory of the
   current state with no risk, and replaces `export_state.json`.
2. **Import without Zotero** — `import` writes the note (from the CrossRef
   record rather than a Zotero item, which needs a small refactor of the
   exporter's note builder) and DB rows; sets `🟥 Not Read` and `pdf:`.
3. **`sync`** — push and archive with the safety gates, `--dry-run`, events.
   Then the migration clear-out.
4. **TUI paper picker** — browse notes with PDFs, flip status, run `sync`.

## 8. Open questions

1. **106 cloud PDFs with no note:** proposed to create `🟥 Not Read` notes for the
   95 unannotated ones and archive them too (most of the remaining space).
   Alternative: leave them in the cloud, untouched by `sync`. *Undecided.*
2. **11 annotated PDFs:** proposed to leave in the cloud until annotation export
   exists. *Undecided (the v1 gate enforces this anyway).*
3. **Note identifier:** reuse DOI / `zotero_key`, or add an `alexandria_id` to
   frontmatter (works for papers with no DOI and before a Zotero item exists)?
   Leaning `alexandria_id`.
4. **What triggers `sync`:** manual only, or also run at the end of `import` /
   `library`? Leaning manual plus TUI.
5. **Annotation export** (section 5): format and where it lands in the note.

## 9. Decisions so far

| Date | Decision |
|---|---|
| 2026-11-16 | WebDAV rejected: the iPad app is the reader and remote access to the LAN server isn't wanted. |
| 2026-11-16 | Reading status in Obsidian drives cloud placement; `alexandria sync` reconciles; TUI can also pick papers. |
| 2026-11-16 | Existing `Not Read` papers leave the cloud, keeping a copy in `Sorted-Papers`. |
| 2026-11-16 | Annotations out of scope for the first version; browser-connector items are a non-issue. |
| 2026-12-14 | Add a SQLite ledger (section 4): links + event log, rebuildable, never authoritative over a source. |
