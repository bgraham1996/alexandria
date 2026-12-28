"""``alexandria doctor``: report drift and what ``sync`` would do. Read-only.

Reads the ledger built by ``alexandria db rebuild`` (``--rebuild`` refreshes it
first). Nothing in Zotero, the vault or Sorted-Papers is changed. ``--quota``
makes one extra API request that changes nothing (see :func:`probe_quota`).

The sync plan follows ``project/design/storage-tiering.md`` and the decisions
of 2026-12-16 and 2026-12-27:

* only papers with a PDF (local or in the cloud) are considered;
* ``To Read`` / ``Reading`` should be in the cloud, everything else not;
* a cloud copy is only removable when a byte-identical local copy exists and
  its annotations, if any, have been exported (``annotation-export.md``);
* cloud PDFs with no note get a ``Not Read`` note and are archived.
"""

from __future__ import annotations

import argparse
import json
import sqlite3
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from alexandria import db as ledger

MB = 1024 * 1024

# Sync-plan categories, in report order: (key, label)
PLAN = [
    ("push", "Push to cloud (To Read / Reading, not in cloud yet)"),
    ("push_blocked", "Should be in cloud but there is no local PDF to push"),
    ("keep", "Stays in cloud (To Read / Reading)"),
    ("archive", "Archive: remove cloud copy (local copy verified)"),
    ("archive_needs_copy", "Archive after copying the cloud PDF into Sorted-Papers"),
    ("archive_annotated", "Export highlights, then archive (PDF to the Zotero trash)"),
    ("no_note_archive", "No note: create a Not Read note, then archive"),
    ("no_note_needs_copy", "No note, no local copy: copy PDF, create note, archive"),
    ("no_note_annotated", "No note: create one, export highlights, then archive"),
]


@dataclass
class PaperState:
    id: int
    title: str
    doi: str | None
    statuses: set = field(default_factory=set)
    note_paths: list = field(default_factory=list)
    local_md5: dict = field(default_factory=dict)        # md5 -> size
    cloud: list = field(default_factory=list)            # (key, md5, annotations)
    has_item: bool = False
    local_path: dict = field(default_factory=dict)       # md5 -> path
    item_keys: list = field(default_factory=list)        # Zotero item keys
    att_item: dict = field(default_factory=dict)         # attachment key -> item key

    @property
    def stored(self):
        return [c for c in self.cloud if c[1]]

    @property
    def wants_cloud(self) -> bool:
        return bool(self.statuses & ledger.CLOUD_STATUSES)

    @property
    def annotations(self) -> int:
        return sum(c[2] for c in self.stored)

    @property
    def cloud_mb(self) -> float | None:
        """Cloud size, known only when every stored copy has a local twin."""
        sizes = [self.local_md5.get(c[1]) for c in self.stored]
        return None if None in sizes else sum(sizes) / MB

    @property
    def all_cloud_copies_local(self) -> bool:
        return all(c[1] in self.local_md5 for c in self.stored)


def load_states(con: sqlite3.Connection) -> dict[int, PaperState]:
    states = {r["id"]: PaperState(r["id"], r["title"], r["doi"])
              for r in con.execute("SELECT id, title, doi FROM papers")}
    for r in con.execute("SELECT paper_id, path, status FROM notes"):
        s = states[r["paper_id"]]
        s.note_paths.append(r["path"])
        if r["status"]:
            s.statuses.add(r["status"])
    for r in con.execute("SELECT paper_id, md5, size, path FROM files "
                         "WHERE paper_id IS NOT NULL ORDER BY path"):
        s = states[r["paper_id"]]
        s.local_md5[r["md5"]] = r["size"]
        s.local_path.setdefault(r["md5"], r["path"])
    for r in con.execute("SELECT paper_id, item_key FROM zotero_items ORDER BY id"):
        states[r["paper_id"]].has_item = True
        states[r["paper_id"]].item_keys.append(r["item_key"])
    for r in con.execute(
            "SELECT z.paper_id, z.item_key, a.attachment_key, a.md5, a.annotation_count "
            "FROM attachments a JOIN zotero_items z ON z.id = a.zotero_item_id"):
        s = states[r["paper_id"]]
        s.cloud.append((r["attachment_key"], r["md5"], r["annotation_count"]))
        s.att_item[r["attachment_key"]] = r["item_key"]
    return states


def classify(s: PaperState) -> str | None:
    """Sync-plan category for one paper, or None when sync ignores it."""
    stored = bool(s.stored)
    if not stored and not s.local_md5:
        # No PDF anywhere (e.g. LLM notes), unless an empty/link-only
        # attachment shows a PDF was meant to be there.
        if s.cloud and s.note_paths and s.wants_cloud:
            return "push_blocked"
        return None
    if not s.note_paths:
        if not stored:
            return None                  # local PDF, no note: listed under drift
        if s.annotations:
            return "no_note_annotated"
        return "no_note_archive" if s.all_cloud_copies_local else "no_note_needs_copy"
    if s.wants_cloud:
        if stored:
            return "keep"
        return "push" if s.local_md5 else "push_blocked"
    if not stored:
        return None
    if s.annotations:
        return "archive_annotated"
    return "archive" if s.all_cloud_copies_local else "archive_needs_copy"


def sync_plan(states: dict[int, PaperState]) -> dict[str, list[PaperState]]:
    plan = defaultdict(list)
    for s in states.values():
        cat = classify(s)
        if cat:
            plan[cat].append(s)
    return plan


def drift(con: sqlite3.Connection, states: dict[int, PaperState]) -> list[tuple[str, list[str]]]:
    """(heading, lines) for every drift check, including empty ones."""
    q = lambda sql: [tuple(r) for r in con.execute(sql)]
    checks = []

    checks.append(("Cloud PDF with no byte-identical copy in Sorted-Papers", [
        f"{t}  [{k}]" for k, t in q(
            "SELECT a.attachment_key, z.title FROM attachments a "
            "JOIN zotero_items z ON z.id = a.zotero_item_id "
            "WHERE a.md5 IS NOT NULL AND a.md5 NOT IN (SELECT md5 FROM files) "
            "ORDER BY z.title")]))

    checks.append(("PDF in Sorted-Papers matched to no paper", [
        Path(p).name for (p,) in q(
            "SELECT path FROM files WHERE paper_id IS NULL ORDER BY path")]))

    checks.append(("PDF in Sorted-Papers with no note", [
        Path(p).name for (p,) in q(
            "SELECT f.path FROM files f WHERE f.paper_id IS NOT NULL AND NOT EXISTS "
            "(SELECT 1 FROM notes n WHERE n.paper_id = f.paper_id) ORDER BY f.path")]))

    checks.append(("Note whose zotero_key is not in the library", [
        f"{Path(p).name}  [{k}]" for p, k in q(
            "SELECT path, zotero_key FROM notes WHERE zotero_key IS NOT NULL AND "
            "zotero_key NOT IN (SELECT item_key FROM zotero_items) ORDER BY path")]))

    checks.append(("Note with a zotero_key but no PDF anywhere", [
        Path(n).name for s in states.values() if not s.stored and not s.local_md5
        for n in s.note_paths
        if con.execute("SELECT zotero_key FROM notes WHERE path = ?", (n,)).fetchone()[0]]))

    checks.append(("Several Zotero items for one paper (same DOI)", [
        f"{t}  [{keys}]" for t, keys in q(
            "SELECT p.title, group_concat(z.item_key, ', ') FROM zotero_items z "
            "JOIN papers p ON p.id = z.paper_id GROUP BY z.paper_id "
            "HAVING count(*) > 1 ORDER BY p.title")]))

    checks.append(("Several notes for one paper", [
        f"{t}  ({n} notes)" for t, n in q(
            "SELECT p.title, count(*) FROM notes n JOIN papers p ON p.id = n.paper_id "
            "GROUP BY n.paper_id HAVING count(*) > 1 ORDER BY p.title")]))

    checks.append(("Notes for one paper disagree on reading status", [
        f"{s.title}  ({', '.join(sorted(s.statuses))})"
        for s in states.values() if len(s.statuses) > 1]))

    checks.append(("Same PDF bytes at several paths", [
        f"{n} copies: {Path(p).name}" for p, n in q(
            "SELECT min(path), count(*) FROM files GROUP BY sha256 "
            "HAVING count(*) > 1 ORDER BY min(path)")]))

    checks.append(("Zotero PDF attachment with nothing stored (link-only / empty)", [
        f"{t}  [{k}]" for k, t in q(
            "SELECT a.attachment_key, z.title FROM attachments a "
            "JOIN zotero_items z ON z.id = a.zotero_item_id "
            "WHERE a.md5 IS NULL ORDER BY z.title")]))

    checks.append(("Zotero PDF with no parent item (not tracked)", [
        f"{t}  [{k}]" + (f"  {n} annotations" if n else "") for k, t, n in q(
            "SELECT attachment_key, title, annotation_count FROM standalone_pdfs "
            "ORDER BY title")]))

    checks.append(("alexandria_id shared by different papers (copied note?)", [
        f"{i}  ({n} papers: {Path(p).name} …)" for i, n, p in q(
            "SELECT alexandria_id, count(DISTINCT paper_id), min(path) FROM notes "
            "WHERE alexandria_id IS NOT NULL GROUP BY alexandria_id "
            "HAVING count(DISTINCT paper_id) > 1 ORDER BY alexandria_id")]))

    checks.append(("Notes for one paper have different alexandria_ids", [
        f"{t}  ({n} IDs)" for t, n in q(
            "SELECT p.title, count(DISTINCT n.alexandria_id) FROM notes n "
            "JOIN papers p ON p.id = n.paper_id WHERE n.alexandria_id IS NOT NULL "
            "GROUP BY n.paper_id HAVING count(DISTINCT n.alexandria_id) > 1 "
            "ORDER BY p.title")]))

    checks.append(("alexandria_id that is not a valid ULID", [
        f"{Path(p).name}  [{i}]" for p, i in q(
            "SELECT path, alexandria_id FROM notes "
            "WHERE alexandria_id IS NOT NULL ORDER BY path")
        if not ledger.is_alexandria_id(i)]))

    checks.append(("Unfinished (pending) events", [
        f"{ts} {a} {ref or ''}" for ts, a, ref in q(
            "SELECT ts, action, ref FROM events WHERE state = 'pending' ORDER BY ts")]))
    return checks


# ---------------------------------------------------------------------------
# Quota probe
# ---------------------------------------------------------------------------

PROBE_SIZE = 3_500_000_000   # > any plan's free space, < Zotero's 4 GB limit


def probe_quota(con: sqlite3.Connection) -> tuple[float, float] | str:
    """Return (quota_mb, usage_mb), or an explanation string.

    The API has no quota endpoint. Asking for upload authorisation to replace
    an existing attachment with a 3.5 GB file makes Zotero answer 413 with
    ``Zotero-Storage-Quota`` / ``Zotero-Storage-Usage`` headers. Nothing is
    uploaded: an upload needs a further request that this never sends.
    """
    import os
    import time
    import requests
    from alexandria.config import load_env, load_settings

    row = con.execute("SELECT attachment_key, md5, filename FROM attachments "
                      "WHERE md5 IS NOT NULL LIMIT 1").fetchone()
    if not row:
        return "no stored attachment to probe with"
    load_env()
    lib = os.environ.get("ZOTERO_LIBRARY_ID")
    key = os.environ.get("ZOTERO_API_KEY")
    if not lib or not key:
        return "ZOTERO_LIBRARY_ID / ZOTERO_API_KEY not set"
    prefix = "groups" if load_settings().get("zotero", {}).get(
        "library_type") == "group" else "users"
    resp = requests.post(
        f"https://api.zotero.org/{prefix}/{lib}/items/{row['attachment_key']}/file",
        headers={"Zotero-API-Key": key, "If-Match": row["md5"],
                 "Content-Type": "application/x-www-form-urlencoded"},
        data={"md5": "0" * 32, "filename": row["filename"] or "probe.pdf",
              "filesize": PROBE_SIZE, "mtime": int(time.time() * 1000)},
        timeout=30)
    quota = resp.headers.get("Zotero-Storage-Quota")
    usage = resp.headers.get("Zotero-Storage-Usage")
    if resp.status_code == 413 and quota and usage:
        return float(quota), float(usage)
    if resp.status_code == 413:
        return "413 without quota headers (file too large for any plan?)"
    return f"unexpected response {resp.status_code}; quota unknown (nothing uploaded)"


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def _mb(states) -> str:
    sizes = [s.cloud_mb for s in states]
    known = sum(x for x in sizes if x is not None)
    unknown = sum(1 for x in sizes if x is None)
    out = f"{known:,.1f} MB"
    return out + (f" + {unknown} of unknown size" if unknown else "")


def report(con: sqlite3.Connection, limit: int = 10, quota=None) -> dict:
    meta = dict(tuple(r) for r in con.execute("SELECT key, value FROM meta"))
    if "last_rebuild" not in meta:
        raise SystemExit("The ledger is empty. Run `alexandria db rebuild` "
                         "(or `alexandria doctor --rebuild`).")
    states = load_states(con)
    plan = sync_plan(states)
    checks = drift(con, states)
    count = lambda t: con.execute(f"SELECT count(*) FROM {t}").fetchone()[0]

    print(f"Ledger: last rebuilt {meta['last_rebuild']}")
    print(f"  {count('papers')} papers · {count('zotero_items')} Zotero items · "
          f"{count('files')} PDFs in Sorted-Papers · {count('notes')} paper notes")
    stored = [s for s in states.values() if s.stored]
    print(f"\nCloud: {sum(len(s.stored) for s in stored)} stored PDFs, "
          f"{_mb(stored)} (sizes from local copies)")
    if isinstance(quota, tuple):
        q, u = quota
        print(f"  Quota {q:,.0f} MB, used {u:,.1f} MB ({u / q:.1%}), "
              f"{q - u:,.1f} MB free")
    elif quota:
        print(f"  Quota: {quota}")

    print("\nWhat `sync` would do (nothing is changed):")
    for key, label in PLAN:
        group = plan.get(key, [])
        if not group:
            continue
        extra = f", {_mb(group)}" if key != "push" else ""
        print(f"  {len(group):>4}  {label}{extra}")
    freed = plan.get("archive", []) + plan.get("archive_needs_copy", []) \
        + plan.get("no_note_archive", []) + plan.get("no_note_needs_copy", []) \
        + plan.get("archive_annotated", []) + plan.get("no_note_annotated", [])
    if freed:
        print(f"        Archiving would free about {_mb(freed)}.")

    print("\nDrift:")
    for heading, lines in checks:
        print(f"  {len(lines):>4}  {heading}")
        for line in lines[:limit]:
            print(f"          {line}")
        if len(lines) > limit:
            print(f"          … {len(lines) - limit} more")

    return {"plan": {k: len(v) for k, v in plan.items()},
            "drift": {h: len(l) for h, l in checks}}


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="alexandria doctor",
        description="Report drift between Zotero, Sorted-Papers and the vault, and "
                    "what `sync` would change. Read-only.")
    ap.add_argument("--db", type=Path, default=ledger.DB_FILE,
                    help=f"Database file (default: {ledger.DB_FILE})")
    ap.add_argument("--rebuild", action="store_true",
                    help="Run `alexandria db rebuild` first")
    ap.add_argument("--quota", action="store_true",
                    help="Also ask Zotero for storage quota and usage "
                         "(one upload-authorisation request; nothing is uploaded)")
    ap.add_argument("--limit", type=int, default=10,
                    help="Items to list per drift check (default 10)")
    ap.add_argument("--json", action="store_true",
                    help="Print only the counts, as JSON")
    args = ap.parse_args(argv)

    if args.rebuild:
        ledger.run_rebuild(args.db)
        print()
    if not args.db.exists():
        raise SystemExit("No ledger yet. Run `alexandria db rebuild` first.")
    con = ledger.connect(args.db)
    try:
        quota = probe_quota(con) if args.quota else None
        if args.json:
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                counts = report(con, args.limit, quota)
            if isinstance(quota, tuple):
                counts["quota_mb"], counts["usage_mb"] = quota
            print(json.dumps(counts, indent=2))
        else:
            report(con, args.limit, quota)
    finally:
        con.close()
