"""SQLite ledger linking papers across Zotero, Obsidian and Sorted-Papers.

Phase 1 of ``project/design/storage-tiering.md``. The DB is a *cache of links*,
never a source of truth:

* Obsidian holds reading status, ``Sorted-Papers`` holds the PDF bytes, Zotero
  holds metadata and annotations.
* ``rebuild`` re-derives every derived table by scanning all three. Only the
  ``events`` table (history) survives a rebuild, and it refers to papers by
  stable text refs (DOI, Zotero key, SHA-256), not by row ids.

Everything here is read-only with respect to the sources. The only file written
is the DB itself.

The linking is a pure function (:func:`link`) over plain inputs, so it can be
tested offline; :func:`scan_files`, :func:`scan_notes` and
:func:`fetch_zotero` gather those inputs from disk and the API.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
import sqlite3
import time
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from alexandria.config import CONFIG_HOME, STATE_FILE

DB_FILE = CONFIG_HOME / "alexandria.db"
SCHEMA_VERSION = 1

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
  key   TEXT PRIMARY KEY,
  value TEXT
);

CREATE TABLE IF NOT EXISTS papers (
  id         INTEGER PRIMARY KEY,
  doi        TEXT UNIQUE,          -- lower-cased; NULL when unknown
  title      TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS zotero_items (   -- top-level Zotero items
  id         INTEGER PRIMARY KEY,
  paper_id   INTEGER NOT NULL REFERENCES papers(id),
  item_key   TEXT NOT NULL UNIQUE,
  title      TEXT,
  doi        TEXT,
  item_type  TEXT,
  date_added TEXT,
  exported   INTEGER NOT NULL DEFAULT 0     -- listed in export_state.json
);

CREATE TABLE IF NOT EXISTS attachments (    -- PDF attachments of those items
  id               INTEGER PRIMARY KEY,
  zotero_item_id   INTEGER NOT NULL REFERENCES zotero_items(id),
  attachment_key   TEXT NOT NULL UNIQUE,
  link_mode        TEXT,
  filename         TEXT,
  md5              TEXT,                    -- NULL: nothing stored in the cloud
  annotation_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS standalone_pdfs (  -- PDFs with no parent item: no paper
  attachment_key   TEXT PRIMARY KEY,
  title            TEXT,
  annotation_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS files (          -- PDFs in Sorted-Papers
  id       INTEGER PRIMARY KEY,
  paper_id INTEGER REFERENCES papers(id),   -- NULL: unmatched
  path     TEXT NOT NULL UNIQUE,
  sha256   TEXT NOT NULL,
  md5      TEXT NOT NULL,
  size     INTEGER NOT NULL,
  mtime    REAL NOT NULL,
  matched_by TEXT                           -- md5 | pdf-field | title | NULL
);

CREATE TABLE IF NOT EXISTS notes (          -- Obsidian paper notes
  id            INTEGER PRIMARY KEY,
  paper_id      INTEGER NOT NULL REFERENCES papers(id),
  path          TEXT NOT NULL UNIQUE,
  title         TEXT,
  alexandria_id TEXT,
  doi           TEXT,
  zotero_key    TEXT,
  pdf           TEXT,                       -- the note's pdf: field, if any
  status        TEXT,                       -- normalised; Obsidian is the truth
  matched_by    TEXT                        -- pdf-field | zotero_key | doi | title | new
);

CREATE TABLE IF NOT EXISTS events (         -- append-only history; survives rebuild
  id     INTEGER PRIMARY KEY,
  ts     TEXT NOT NULL,
  action TEXT NOT NULL,                     -- rebuilt, pushed, archived, ...
  state  TEXT NOT NULL,                     -- pending | done | failed
  ref    TEXT,                              -- doi / zotero key / sha256
  detail TEXT                               -- JSON
);
"""

DERIVED_TABLES = ("standalone_pdfs", "notes", "files", "attachments", "zotero_items", "papers")

# Reading-status vocabulary (vault: Infrastructure/Vault Structure.md).
STATUS_NOT_READ = "not read"
STATUS_TO_READ = "to read"
STATUS_READING = "reading"
STATUS_READ = "read"
STATUS_NOTE_READ = "note read"
CLOUD_STATUSES = {STATUS_TO_READ, STATUS_READING}

# Titles that are really a journal name (old imports): never match on them.
GENERIC_TITLE = re.compile(
    r"^(proceedings of the national academy|journal of|the journal of|"
    r"nature|science|cell|annual review of|frontiers in)\b", re.I)


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def norm_doi(doi) -> str | None:
    """Lower-case a DOI and strip any resolver prefix; None when empty."""
    if not doi:
        return None
    d = str(doi).strip().lower()
    d = re.sub(r"^(https?://(dx\.)?doi\.org/|doi:\s*)", "", d)
    return d or None


def norm_title(title) -> str:
    """Case/punctuation-insensitive title key ('' for nothing usable)."""
    return re.sub(r"[^a-z0-9]+", " ", str(title or "").lower()).strip()


def file_title_key(path: Path) -> str:
    """Title key of a Sorted-Papers PDF: its stem minus a ' (n)' suffix."""
    return norm_title(re.sub(r" \(\d+\)$", "", path.stem))


def norm_status(raw) -> str | None:
    """'🟪 To Read' -> 'to read'. Unknown values pass through lower-cased."""
    if not raw:
        return None
    s = re.sub(r"[^a-z ]+", " ", str(raw).lower())
    s = re.sub(r"\s+", " ", s).strip()
    return s or None


def matchable_title(title) -> bool:
    key = norm_title(title)
    return len(key) >= 12 and not GENERIC_TITLE.search(key) and key != "untitled"


# ---------------------------------------------------------------------------
# alexandria_id: a ULID (decided 2026-12-16)
# ---------------------------------------------------------------------------
# 26 Crockford base32 characters: a 48-bit millisecond timestamp followed by
# 80 random bits. Sorts by creation time, needs no coordination, and contains
# no characters that YAML or Obsidian treat specially.

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
ULID_RE = re.compile(r"^[0-7][0-9A-HJKMNP-TV-Z]{25}$")


def new_alexandria_id(ms: int | None = None) -> str:
    """Return a new ULID; ``ms`` (Unix milliseconds) is for tests."""
    ms = int(time.time() * 1000) if ms is None else ms
    if not 0 <= ms < 1 << 48:
        raise ValueError("timestamp out of ULID range")
    n = (ms << 80) | secrets.randbits(80)
    return "".join(CROCKFORD[(n >> (5 * i)) & 31] for i in reversed(range(26)))


def is_alexandria_id(value) -> bool:
    return isinstance(value, str) and bool(ULID_RE.match(value))


def earliest_alexandria_id(values) -> str | None:
    """The earliest valid ID among ``values`` (ULIDs sort by creation time).
    A paper's notes should all carry this one."""
    ids = sorted(str(v).strip() for v in values if is_alexandria_id(v))
    return ids[0] if ids else None


def alexandria_id_time(value: str) -> datetime:
    """Creation time encoded in an alexandria_id."""
    n = 0
    for ch in value:
        n = n * 32 + CROCKFORD.index(ch)
    return datetime.fromtimestamp((n >> 80) / 1000, timezone.utc)


# ---------------------------------------------------------------------------
# Inputs
# ---------------------------------------------------------------------------

@dataclass
class FileInfo:
    path: Path
    sha256: str
    md5: str
    size: int
    mtime: float


@dataclass
class NoteInfo:
    path: Path
    fm: dict = field(default_factory=dict)

    @property
    def title(self) -> str:
        return str(self.fm.get("title") or self.path.stem)


@dataclass
class ZoteroData:
    items: list[dict]                       # top-level item ``data`` dicts
    attachments: list[dict]                 # attachment ``data`` dicts
    annotation_counts: dict[str, int]       # attachment key -> annotations
    standalone: list[dict] = field(default_factory=list)  # PDFs with no parent item


def hash_file(path: Path) -> tuple[str, str]:
    sha, md5 = hashlib.sha256(), hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            sha.update(chunk)
            md5.update(chunk)
    return sha.hexdigest(), md5.hexdigest()


def scan_files(folder: Path, cache: dict[str, tuple] | None = None) -> list[FileInfo]:
    """Hash every PDF under ``folder``.

    ``cache`` maps path -> (size, mtime, sha256, md5) from the previous DB;
    files whose size and mtime are unchanged reuse those hashes.
    """
    cache = cache or {}
    out = []
    for p in sorted(folder.rglob("*")):
        if not p.is_file() or p.suffix.lower() != ".pdf" or p.name.startswith("."):
            continue
        st = p.stat()
        hit = cache.get(str(p))
        if hit and hit[0] == st.st_size and hit[1] == st.st_mtime:
            sha, md5 = hit[2], hit[3]
        else:
            sha, md5 = hash_file(p)
        out.append(FileInfo(p, sha, md5, st.st_size, st.st_mtime))
    return out


FRONTMATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(\n|\Z)", re.S)


def read_frontmatter(text: str) -> dict | None:
    import yaml
    m = FRONTMATTER.match(text)
    if not m:
        return None
    try:
        fm = yaml.safe_load(m.group(1))
    except yaml.YAMLError:
        return None
    return fm if isinstance(fm, dict) else None


def is_paper_note(fm: dict) -> bool:
    return "paper" in str(fm.get("FileType", "")).lower() or bool(
        fm.get("zotero_key") or fm.get("alexandria_id"))


def scan_notes(folder: Path) -> tuple[list[NoteInfo], int]:
    """Read paper notes under ``folder``. Returns (notes, skipped_count)."""
    notes, skipped = [], 0
    for p in sorted(folder.rglob("*.md")):
        fm = read_frontmatter(p.read_text(encoding="utf-8", errors="ignore"))
        if fm is None or not is_paper_note(fm):
            skipped += 1
            continue
        notes.append(NoteInfo(p, fm))
    return notes, skipped


def fetch_zotero(zot) -> ZoteroData:
    """Read the whole library (GET requests only)."""
    everything = zot.everything(zot.items())
    items, attachments, standalone, counts = [], [], [], {}
    for it in everything:
        d = it.get("data", {})
        if d.get("deleted"):
            continue
        kind = d.get("itemType")
        if kind == "annotation":
            parent = d.get("parentItem")
            if parent:
                counts[parent] = counts.get(parent, 0) + 1
        elif kind == "attachment":
            if d.get("contentType") == "application/pdf":
                (attachments if d.get("parentItem") else standalone).append(d)
        elif kind != "note":
            items.append(d)
    return ZoteroData(items, attachments, counts, standalone)


def load_exported_keys(state_file: Path = STATE_FILE) -> set[str]:
    try:
        return set(json.loads(state_file.read_text()).get("exported_keys", []))
    except (OSError, ValueError):
        return set()


# ---------------------------------------------------------------------------
# Linking (pure)
# ---------------------------------------------------------------------------

@dataclass
class Linked:
    papers: list[dict]
    items: list[dict]
    attachments: list[dict]
    files: list[dict]
    notes: list[dict]
    standalone: list[dict] = field(default_factory=list)


def link(zdata: ZoteroData, files: list[FileInfo], notes: list[NoteInfo],
         exported: set[str] = frozenset(), pdf_root: Path | None = None) -> Linked:
    """Group Zotero items, local PDFs and notes into papers.

    Order of evidence, strongest first:

    1. Zotero items with the same DOI are one paper.
    2. A local PDF whose MD5 equals a stored attachment's belongs to that item.
    3. A note links by its ``pdf:`` field, then ``zotero_key``, then DOI, then
       a unique exact (normalised) title match; otherwise it starts a paper.
    4. A still-unmatched PDF links by a unique filename == title match.
    5. A still-unmatched PDF with the same bytes as a linked PDF joins its paper.
    """
    papers: list[dict] = []
    by_doi: dict[str, int] = {}

    def new_paper(title, doi=None) -> int:
        papers.append({"id": len(papers) + 1, "doi": doi, "title": title or "Untitled"})
        if doi:
            by_doi[doi] = len(papers)
        return len(papers)

    def paper_for(title, doi) -> int:
        if doi and doi in by_doi:
            return by_doi[doi]
        return new_paper(title, doi)

    # titles -> paper ids, for unique-title matching (None marks ambiguous)
    title_index: dict[str, int | None] = {}

    def index_title(title, pid):
        if not matchable_title(title):
            return
        key = norm_title(title)
        if title_index.get(key, pid) != pid:
            title_index[key] = None
        else:
            title_index[key] = pid

    # 1. Zotero items
    items, item_by_key = [], {}
    for d in zdata.items:
        doi = norm_doi(d.get("DOI"))
        pid = paper_for(d.get("title"), doi)
        row = {"id": len(items) + 1, "paper_id": pid, "item_key": d["key"],
               "title": d.get("title"), "doi": doi, "item_type": d.get("itemType"),
               "date_added": d.get("dateAdded"), "exported": int(d["key"] in exported)}
        items.append(row)
        item_by_key[d["key"]] = row
        index_title(d.get("title"), pid)

    atts, att_by_md5 = [], {}
    for d in zdata.attachments:
        parent = item_by_key.get(d.get("parentItem"))
        if not parent:
            continue
        row = {"id": len(atts) + 1, "zotero_item_id": parent["id"],
               "attachment_key": d["key"], "link_mode": d.get("linkMode"),
               "filename": d.get("filename"), "md5": d.get("md5") or None,
               "annotation_count": zdata.annotation_counts.get(d["key"], 0)}
        atts.append(row)
        if row["md5"]:
            att_by_md5.setdefault(row["md5"], parent["paper_id"])

    # 2. Files by MD5
    frows = []
    for i, f in enumerate(files, 1):
        pid = att_by_md5.get(f.md5)
        frows.append({"id": i, "paper_id": pid, "path": str(f.path), "sha256": f.sha256,
                      "md5": f.md5, "size": f.size, "mtime": f.mtime,
                      "matched_by": "md5" if pid else None})
    file_by_path = {r["path"]: r for r in frows}
    file_by_name: dict[str, list[dict]] = {}
    for r in frows:
        file_by_name.setdefault(Path(r["path"]).name, []).append(r)

    def resolve_pdf_field(value) -> dict | None:
        if not value:
            return None
        v = re.sub(r"^\[\[|\]\]$", "", str(value).strip()).split("|")[0]
        p = Path(v).expanduser()
        if not p.is_absolute() and pdf_root:
            p = pdf_root / p
        if str(p) in file_by_path:
            return file_by_path[str(p)]
        same_name = file_by_name.get(Path(v).name, [])
        return same_name[0] if len(same_name) == 1 else None

    # 3. Notes
    nrows = []
    for n in notes:
        fm = n.fm
        doi = norm_doi(fm.get("doi"))
        zkey = str(fm.get("zotero_key") or "").strip() or None
        pid, how = None, None
        frow = resolve_pdf_field(fm.get("pdf"))
        if frow and frow["paper_id"]:
            pid, how = frow["paper_id"], "pdf-field"
        elif zkey and zkey in item_by_key:
            pid, how = item_by_key[zkey]["paper_id"], "zotero_key"
        elif doi and doi in by_doi:
            pid, how = by_doi[doi], "doi"
        elif not doi and title_index.get(norm_title(n.title)):
            pid, how = title_index[norm_title(n.title)], "title"
        else:
            pid, how = paper_for(n.title, doi), "new"
            index_title(n.title, pid)
        if frow and not frow["paper_id"]:
            frow["paper_id"], frow["matched_by"] = pid, "pdf-field"
        nrows.append({"id": len(nrows) + 1, "paper_id": pid, "path": str(n.path),
                      "title": n.title,
                      "alexandria_id": (str(fm["alexandria_id"]).strip()
                                        if fm.get("alexandria_id") else None),
                      "doi": doi, "zotero_key": zkey, "pdf": fm.get("pdf"),
                      "status": norm_status(fm.get("Reading Status")),
                      "matched_by": how})

    # 4. Remaining files by title
    for r in frows:
        if r["paper_id"] is None:
            pid = title_index.get(file_title_key(Path(r["path"])))
            if pid:
                r["paper_id"], r["matched_by"] = pid, "title"

    # 5. A still-unmatched PDF with the same bytes as a linked one is another
    #    copy of that paper (e.g. "Title (2).pdf" once the cloud copy, which
    #    linked both by MD5, has been archived).
    by_sha = {}
    for r in frows:
        if r["paper_id"] is not None:
            by_sha.setdefault(r["sha256"], r["paper_id"])
    for r in frows:
        if r["paper_id"] is None and r["sha256"] in by_sha:
            r["paper_id"], r["matched_by"] = by_sha[r["sha256"]], "same-bytes"

    standalone = [{"attachment_key": d["key"],
                   "title": d.get("title") or d.get("filename"),
                   "annotation_count": zdata.annotation_counts.get(d["key"], 0)}
                  for d in zdata.standalone]
    return Linked(papers, items, atts, frows, nrows, standalone)


# ---------------------------------------------------------------------------
# DB access
# ---------------------------------------------------------------------------

def connect(path: Path = DB_FILE) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys = ON")
    con.executescript(SCHEMA)
    con.execute("INSERT OR IGNORE INTO meta VALUES ('schema_version', ?)",
                (str(SCHEMA_VERSION),))
    con.commit()
    return con


def start_event(con: sqlite3.Connection, action: str, ref: str | None,
                detail: dict) -> int:
    """Record intent before acting: a ``pending`` event. Returns its id."""
    with con:
        cur = con.execute(
            "INSERT INTO events (ts, action, state, ref, detail) "
            "VALUES (?, ?, 'pending', ?, ?)",
            (now(), action, ref, json.dumps(detail, ensure_ascii=False)))
    return cur.lastrowid


def finish_event(con: sqlite3.Connection, event_id: int, state: str,
                 detail: dict) -> None:
    """Mark a pending event ``done`` or ``failed``, replacing its detail."""
    with con:
        con.execute("UPDATE events SET state = ?, ts = ?, detail = ? WHERE id = ?",
                    (state, now(), json.dumps(detail, ensure_ascii=False), event_id))


def hash_cache(con: sqlite3.Connection) -> dict[str, tuple]:
    return {r["path"]: (r["size"], r["mtime"], r["sha256"], r["md5"])
            for r in con.execute("SELECT path, size, mtime, sha256, md5 FROM files")}


def write_linked(con: sqlite3.Connection, linked: Linked, info: dict) -> None:
    """Replace all derived tables with ``linked`` in one transaction."""
    with con:
        for t in DERIVED_TABLES:
            con.execute(f"DELETE FROM {t}")
        for table, rows in (("papers", linked.papers), ("zotero_items", linked.items),
                            ("attachments", linked.attachments),
                            ("files", linked.files), ("notes", linked.notes),
                            ("standalone_pdfs", linked.standalone)):
            if rows:
                cols = list(rows[0])
                con.executemany(
                    f"INSERT INTO {table} ({', '.join(cols)}) "
                    f"VALUES ({', '.join('?' * len(cols))})",
                    [tuple(r[c] for c in cols) for r in rows])
        ts = now()
        con.execute("INSERT OR REPLACE INTO meta VALUES ('last_rebuild', ?)", (ts,))
        con.execute("INSERT OR REPLACE INTO meta VALUES ('last_rebuild_info', ?)",
                    (json.dumps(info),))
        con.execute("INSERT INTO events (ts, action, state, ref, detail) "
                    "VALUES (?, 'rebuilt', 'done', NULL, ?)", (ts, json.dumps(info)))


def rebuild(con: sqlite3.Connection, zdata: ZoteroData, pdf_dir: Path,
            notes_dir: Path, exported: set[str] = frozenset(),
            use_cache: bool = True, log=print) -> dict:
    """Scan disk, link with ``zdata`` and rewrite the DB. Returns counts."""
    log(f"Hashing PDFs in {pdf_dir} ...")
    files = scan_files(pdf_dir, hash_cache(con) if use_cache else None)
    log(f"  {len(files)} PDFs")
    log(f"Reading notes in {notes_dir} ...")
    notes, skipped = scan_notes(notes_dir)
    log(f"  {len(notes)} paper notes ({skipped} other files skipped)")
    linked = link(zdata, files, notes, exported, pdf_root=pdf_dir)
    info = {"papers": len(linked.papers), "zotero_items": len(linked.items),
            "attachments": len(linked.attachments), "files": len(linked.files),
            "notes": len(linked.notes), "pdf_dir": str(pdf_dir),
            "notes_dir": str(notes_dir)}
    write_linked(con, linked, info)
    return info


# ---------------------------------------------------------------------------
# CLI: alexandria db ...
# ---------------------------------------------------------------------------

def source_dirs(settings: dict) -> tuple[Path, Path]:
    from alexandria.config import expand
    obs = settings.get("obsidian", {})
    pdf_dir = Path(expand(settings.get("import", {}).get("output_dir", "")))
    notes_dir = Path(expand(obs.get("vault_path", ""))) / obs.get("notes_folder", "Papers")
    return pdf_dir, notes_dir


def zotero_client():
    import os
    from pyzotero import zotero
    from alexandria.config import load_env, load_settings
    load_env()
    lib, key = os.environ.get("ZOTERO_LIBRARY_ID"), os.environ.get("ZOTERO_API_KEY")
    if not lib or not key:
        raise SystemExit("Error: ZOTERO_LIBRARY_ID and ZOTERO_API_KEY must be set.")
    ltype = load_settings().get("zotero", {}).get("library_type", "user")
    return zotero.Zotero(lib, ltype, key)


def run_rebuild(db_path: Path, use_cache: bool = True) -> dict:
    """Full rebuild from the configured sources (read-only on all of them)."""
    from alexandria.config import load_settings
    pdf_dir, notes_dir = source_dirs(load_settings())
    for label, d in (("import.output_dir", pdf_dir), ("vault notes folder", notes_dir)):
        if not d.is_dir():
            raise SystemExit(f"Error: {label} not found: {d}")
    print("Reading the Zotero library (read-only) ...")
    zdata = fetch_zotero(zotero_client())
    print(f"  {len(zdata.items)} items, {len(zdata.attachments)} PDF attachments, "
          f"{sum(zdata.annotation_counts.values())} annotations")
    con = connect(db_path)
    try:
        info = rebuild(con, zdata, pdf_dir, notes_dir, load_exported_keys(),
                       use_cache=use_cache)
    finally:
        con.close()
    print(f"Rebuilt {db_path}: {info['papers']} papers, {info['zotero_items']} Zotero "
          f"items, {info['files']} PDFs, {info['notes']} notes.")
    return info


def main(argv=None):
    import argparse
    ap = argparse.ArgumentParser(
        prog="alexandria db",
        description="The SQLite ledger that links Zotero items, Sorted-Papers "
                    "PDFs and Obsidian notes. Rebuildable at any time.")
    ap.add_argument("--db", type=Path, default=DB_FILE,
                    help=f"Database file (default: {DB_FILE})")
    sub = ap.add_subparsers(dest="action")
    p = sub.add_parser("rebuild", help="Re-derive all links by scanning Zotero, "
                                       "Sorted-Papers and the vault (read-only)")
    p.add_argument("--rehash", action="store_true",
                   help="Hash every PDF again instead of reusing unchanged hashes")
    sub.add_parser("path", help="Print the database path")
    args = ap.parse_args(argv)

    if args.action == "rebuild":
        run_rebuild(args.db, use_cache=not args.rehash)
        return
    if args.action == "path":
        print(args.db)
        return
    ap.print_help()
    raise SystemExit(2)
