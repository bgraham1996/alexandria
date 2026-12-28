"""``alexandria annotations``: save Zotero highlights and comments locally.

See ``project/design/annotation-export.md``. Annotations made in the
Zotero iPad app exist only in Zotero's database. For every annotated paper this
writes, in this order:

1. **a raw record**, ``Sorted-Papers/.annotations/<attachment key>.json``: the
   annotations exactly as Zotero returned them, read back to check the write;
2. **a Highlights file**, ``<note name> - Highlights.md`` beside the paper's
   note. It is generated from *all* of the paper's records, so highlights from
   an earlier reading (an attachment since archived) are kept;
3. **a link** to that file, appended once to each of the paper's notes.

**Dry run by default**, and it never writes to Zotero, with or without
``--apply``. Files whose content would not change are left alone. Records are
never deleted, and a Highlights file is not regenerated when a record it was
built from is missing or unreadable.

``sync`` runs the same export before it archives an annotated paper, and uses
:meth:`Exporter.verify` as the gate for removing the cloud copy.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path

from alexandria import db as ledger
from alexandria import doctor
from alexandria.filing import unique_path

RECORD_DIR = ".annotations"
RECORD_FORMAT = 1
FILE_TYPE = "🖍️ Highlights"      # must not contain "paper" (db.is_paper_note)
SOURCES = "zotero_attachments"    # frontmatter: the records a file was built from

TEXT_TYPES = ("highlight", "underline")
COMMENT_TYPES = ("note", "text")
EXPORTABLE = TEXT_TYPES + COMMENT_TYPES

# Zotero's palette. Yellow is the default and gets no marker.
COLOURS = {"#ffd400": "", "#ff6666": "🔴", "#5fb236": "🟢", "#2ea8e5": "🔵",
           "#a28ae5": "🟣", "#e56eee": "🌸", "#f19837": "🟠", "#aaaaaa": "⚪"}


class Skipped(Exception):
    """This paper can't be exported safely; the run continues."""


# ---------------------------------------------------------------------------
# Rendering (pure)
# ---------------------------------------------------------------------------

def escape(text: str) -> str:
    """Plain text -> Markdown that Obsidian shows literally.

    Only what would be misread is escaped, so the file stays searchable.
    Zotero's own inline formatting (<i>, <b>, <sub>, <sup>) is kept.
    """
    text = re.sub(r"([\\`*_#$])", r"\\\1", text)
    text = re.sub(r"<(?!/?(?:i|b|sub|sup)>)", r"\\<", text)
    text = re.sub(r"==|~~|%%|\[\[", lambda m: "".join("\\" + c for c in m[0]), text)
    text = re.sub(r"\[\^|\]\(", lambda m: "\\" + m[0], text)
    text = re.sub(r"^(\s*)([-+>])", r"\1\\\2", text, flags=re.M)
    return re.sub(r"^(\s*\d+)([.)]\s)", r"\1\\\2", text, flags=re.M)


def in_order(annotations: list[dict]) -> list[dict]:
    return sorted(annotations, key=lambda a: (
        a["data"].get("annotationSortIndex") or "", a["key"]))


def page_label(data: dict) -> str:
    """The printed page number, else the PDF page (1-based)."""
    label = str(data.get("annotationPageLabel") or "").strip()
    if label:
        return label
    try:
        return str(json.loads(data["annotationPosition"])["pageIndex"] + 1)
    except (KeyError, TypeError, ValueError):
        return "?"


def render_annotation(a: dict) -> str:
    """One annotation, ending in an Obsidian block ID (its Zotero key)."""
    d, key = a["data"], a["key"]
    kind = d.get("annotationType")
    text = (d.get("annotationText") or "").strip()
    comment = escape((d.get("annotationComment") or "").strip())
    colour = (d.get("annotationColor") or "").lower()
    mark = COLOURS.get(colour, f"({escape(colour)})" if colour else "")
    mark = mark + " " if mark else ""

    if kind in COMMENT_TYPES:
        return f"{mark}**Note:** {comment or '(empty)'} ^{key}"
    if kind in TEXT_TYPES:
        body = mark + (escape(text) or "(no text)")
    else:
        body = f"{mark}({kind} annotation: not exported, see it in Zotero)"
    out = "\n".join(f"> {line}".rstrip() for line in body.splitlines()) + f"\n\n^{key}"
    return out + (f"\n\n**Comment:** {comment}" if comment else "")


def _first_added(record: dict) -> str:
    return min((a["data"].get("dateAdded") or "" for a in record["annotations"]), default="")


def render(title: str, note_stem: str, records: list[dict]) -> str:
    """The whole Highlights file. Depends only on its inputs (no timestamps),
    so an unchanged paper renders to identical bytes."""
    records = sorted(records, key=lambda r: (_first_added(r), r["attachment"]))
    q = lambda s: json.dumps(s, ensure_ascii=False)
    parts = ["\n".join(["---", f"FileType: {FILE_TYPE}", f"Paper: {q(f'[[{note_stem}]]')}",
                        f"{SOURCES}:", *(f"  - {q(r['attachment'])}" for r in records),
                        "---"]),
             f"# Highlights: {escape(' '.join(title.split()))}",
             "> [!warning] Generated by alexandria. Edits here are overwritten.",
             f"Paper: [[{note_stem}]]"]
    level = "##"
    for n, r in enumerate(records, 1):
        if len(records) > 1:
            parts.append(f"## PDF {n} (annotated from {_first_added(r)[:10] or 'unknown date'})")
            level = "###"
        page = None
        for a in in_order(r["annotations"]):
            label = page_label(a["data"])
            if label != page:
                parts.append(f"{level} p. {escape(label)}")
                page = label
            parts.append(render_annotation(a))
    return "\n\n".join(parts) + "\n"


# ---------------------------------------------------------------------------
# Records
# ---------------------------------------------------------------------------

def versions(annotations: list[dict]) -> dict[str, int]:
    return {a["key"]: a["version"] for a in annotations}


def write_atomic(path: Path, text: str) -> None:
    tmp = path.with_name(path.name + ".part")
    tmp.write_bytes(text.encode("utf-8"))
    tmp.replace(path)


def read_record(path: Path) -> dict:
    """Load a record, or raise ValueError when it isn't a usable one."""
    try:
        r = json.loads(path.read_text(encoding="utf-8"))
        ok = (r["format"] == RECORD_FORMAT and r["attachment"] == path.stem
              and all(a["key"] and "version" in a and "data" in a for a in r["annotations"]))
    except (OSError, ValueError, KeyError, TypeError) as e:
        raise ValueError(f"unreadable record {path.name}: {e}") from e
    if not ok:
        raise ValueError(f"unexpected content in record {path.name}")
    return r


def fetch_annotations(zot) -> dict[str, list[dict]]:
    """Attachment key -> its live annotations (GET requests only, all pages).

    Zotero also lists the annotations of an attachment that is in its trash.
    They are kept: a highlight the iPad synced late is still worth saving."""
    out = defaultdict(list)
    for a in zot.everything(zot.items(itemType="annotation")):
        d = a["data"]
        if d.get("parentItem") and not d.get("deleted"):
            out[d["parentItem"]].append(a)
    return dict(out)


# ---------------------------------------------------------------------------
# Export
# ---------------------------------------------------------------------------

@dataclass
class Exporter:
    con: object
    pdf_dir: Path
    notes_dir: Path
    log: object = print
    records: dict = field(default_factory=dict)      # attachment key -> record
    bad_records: dict = field(default_factory=dict)  # attachment key -> problem
    files: dict = field(default_factory=dict)        # attachment key -> Highlights path

    def __post_init__(self):
        self.record_dir = Path(self.pdf_dir) / RECORD_DIR
        for p in sorted(self.record_dir.glob("*.json")):
            try:
                self.records[p.stem] = read_record(p)
            except ValueError as e:
                self.bad_records[p.stem] = str(e)
        # Found by content, not name, so renaming one in Obsidian is fine.
        for p in sorted(Path(self.notes_dir).rglob("*.md")):
            text = p.read_text(encoding="utf-8", errors="replace")
            if FILE_TYPE not in text:
                continue
            fm = ledger.read_frontmatter(text) or {}
            if fm.get("FileType") == FILE_TYPE:
                for key in fm.get(SOURCES) or []:
                    self.files.setdefault(str(key), p)

    def assign(self, states: dict) -> tuple[dict, dict]:
        """(attachment key -> paper id, record key -> paper id or None)."""
        by_att, by_item, by_doi, by_aid = {}, {}, {}, {}
        for pid, s in states.items():
            by_att.update((k, pid) for k in s.att_item)
            by_item.update((k, pid) for k in s.item_keys)
            if s.doi:
                by_doi[s.doi] = pid
        for r in self.con.execute("SELECT paper_id, alexandria_id FROM notes "
                                  "WHERE alexandria_id IS NOT NULL ORDER BY id"):
            by_aid.setdefault(r["alexandria_id"], r["paper_id"])
        return by_att, {key: (by_att.get(key) or by_item.get(r.get("item_key"))
                              or by_aid.get(r.get("alexandria_id"))
                              or by_doi.get(r.get("doi")))
                        for key, r in self.records.items()}

    def group(self, live: dict[str, list[dict]]) -> tuple[list, dict]:
        """([(paper, live annotations by attachment, its saved records)],
        live annotations that belong to no paper in the ledger)."""
        states = doctor.load_states(self.con)
        by_att, by_record = self.assign(states)
        papers = defaultdict(lambda: ({}, {}))
        orphans = {}
        for key, anns in live.items():
            # An archived PDF in the Zotero trash is known by its record only.
            pid = by_att.get(key) or by_record.get(key)
            if pid:
                papers[pid][0][key] = anns
            else:
                orphans[key] = anns
        for key, r in self.records.items():
            pid = by_record[key]
            if pid:
                papers[pid][1][key] = r
            else:
                self.log(f"  Record {key}.json matches no paper; left alone")
        out = [(states[pid], *pair) for pid, pair in papers.items()]
        return sorted(out, key=lambda x: x[0].title.lower()), orphans

    def saved_for(self, s) -> dict[str, dict]:
        """One paper's saved records (``s`` as loaded from the ledger)."""
        _, by_record = self.assign(doctor.load_states(self.con))
        return {k: r for k, r in self.records.items() if by_record[k] == s.id}

    def verify(self, s, key: str, children: list[dict]) -> None:
        """Raise Skipped unless every live child of attachment ``key`` is safely
        exported, judged from the files on disk rather than from memory."""
        for c in children:
            kind = c["data"].get("annotationType")
            if c["data"].get("itemType") != "annotation" or kind not in EXPORTABLE:
                raise Skipped(f"attachment {key} has a child that can't be exported "
                              f"({kind or c['data'].get('itemType')})")
        try:
            saved = versions(read_record(self.record_dir / f"{key}.json")["annotations"])
        except ValueError as e:
            raise Skipped(str(e)) from e
        if saved != versions(children):
            raise Skipped(f"attachment {key} has annotations that changed since the export")
        path = self.files.get(key)
        if not path or not path.is_file():
            raise Skipped(f"no Highlights file for attachment {key}")
        text = path.read_text(encoding="utf-8")
        ids = set(re.findall(r"\^(\w+)$", text, re.M))
        if not set(saved) <= ids:
            raise Skipped(f"{path.name} is missing {len(set(saved) - ids)} annotation(s)")
        for p in s.note_paths:
            if f"[[{path.stem}]]" not in Path(p).read_text(encoding="utf-8"):
                raise Skipped(f"{Path(p).name} does not link to {path.name}")

    def _record(self, s, key: str, anns: list[dict], aid: str | None, old=None) -> dict:
        return {"format": RECORD_FORMAT, "attachment": key,
                "item_key": s.att_item.get(key) or (old or {}).get("item_key"),
                "alexandria_id": aid, "doi": s.doi,
                "title": s.title, "exported_at": ledger.now(),
                "annotations": in_order(anns)}

    def export(self, s, live: dict, saved: dict, apply: bool, aid: str | None = None) -> str:
        """Export one paper. Returns "exported" or "unchanged"; "record only"
        when the paper has no note to put the highlights beside. ``aid`` is the
        paper's alexandria_id, when it is newer than the ledger."""
        aid = aid or ledger.earliest_alexandria_id(r["alexandria_id"] for r in self.con.execute(
            "SELECT alexandria_id FROM notes WHERE paper_id = ?", (s.id,)))
        records, new = dict(saved), {}
        for key, anns in live.items():
            old = saved.get(key)
            rec = self._record(s, key, anns, aid, old)
            same = old and versions(old["annotations"]) == versions(anns) and all(
                old.get(k) == rec[k] for k in ("item_key", "alexandria_id", "doi"))
            if not same:
                records[key] = new[key] = rec

        target, text = None, ""
        notes = sorted(Path(p) for p in s.note_paths)
        if notes:
            existing = {self.files[k] for k in records if k in self.files}
            if len(existing) > 1:
                raise Skipped("several Highlights files: "
                              + ", ".join(sorted(p.name for p in existing)))
            if existing:
                target = existing.pop()
                lost = [k for k, p in self.files.items() if p == target and k not in records]
                if lost:
                    raise Skipped(f"{target.name} was built from record(s) that are missing "
                                  f"or unreadable: {', '.join(lost)}")
            else:
                target = unique_path(notes[0].with_name(f"{notes[0].stem} - Highlights.md"))
            text = render(s.title, notes[0].stem, list(records.values()))
        write_file = target and not (target.exists()
                                     and target.read_bytes() == text.encode("utf-8"))
        link = f"[[{target.stem}]]" if target else ""
        unlinked = [p for p in notes if link not in p.read_text(encoding="utf-8")]

        kinds = Counter(a["data"].get("annotationType") for a in
                        (a for r in records.values() for a in r["annotations"]))
        self.log(f"  {s.title[:90]}  ({kinds.total()} annotations)")
        for kind in sorted(k for k in kinds if k not in EXPORTABLE):
            self.log(f"    ! {kinds[kind]} {kind} annotation(s) saved in the raw record only")
        if not (new or write_file or unlinked):
            self.log("    unchanged")
            return "unchanged"
        would = "" if apply else "would write: "
        for key in new:
            self.log(f"    {would}{RECORD_DIR}/{key}.json")
        if write_file:
            self.log(f"    {would}{target.name}")
        for p in unlinked:
            self.log(f"    {'linked from' if apply else 'would link from'}: {p.name}")
        if not notes:
            self.log("    no note for this paper yet, so only the raw record is saved")
        if apply:
            self._write(s, new, target if write_file else None, text, link, unlinked)
            if target:
                self.files.update((k, target) for k in records)
        return "exported" if notes else "record only"

    def _write(self, s, new, target, text, link, unlinked) -> None:
        detail = {"records": sorted(new), "file": str(target) if target else None,
                  "linked": [str(p) for p in unlinked]}
        ev = ledger.start_event(self.con, "annotations_exported",
                                s.doi or (s.item_keys[0] if s.item_keys else s.title), detail)
        try:
            for key, rec in new.items():
                self.record_dir.mkdir(exist_ok=True)
                path = self.record_dir / f"{key}.json"
                write_atomic(path, json.dumps(rec, ensure_ascii=False, indent=1))
                if read_record(path) != rec:
                    raise RuntimeError(f"{path.name} did not read back as written")
                self.records[key] = rec
            if target:
                write_atomic(target, text)
            for p in unlinked:          # append only: the note is otherwise untouched
                gap = b"" if p.read_bytes().endswith(b"\n") else b"\n"
                with open(p, "ab") as f:
                    f.write(gap + f"\n## Highlights\n\n{link}\n".encode("utf-8"))
        except Exception as e:
            ledger.finish_event(self.con, ev, "failed", {**detail, "error": str(e)})
            raise
        ledger.finish_event(self.con, ev, "done", detail)

    def run(self, live: dict[str, list[dict]], apply: bool,
            limit: int | None = None) -> Counter:
        """``limit`` counts papers that need something written."""
        outcome = Counter()
        papers, orphans = self.group(live)
        for s, anns, saved in papers:
            if limit is not None and outcome["exported"] + outcome["record only"] >= limit:
                break
            try:
                outcome[self.export(s, anns, saved, apply)] += 1
            except Skipped as e:
                self.log(f"  {s.title[:90]}\n    SKIPPED: {e}")
                outcome["skipped"] += 1
        for key, problem in self.bad_records.items():
            if key not in self.records:
                self.log(f"  ! {problem}")
                outcome["bad records"] += 1
        if orphans:
            names = dict(tuple(r) for r in self.con.execute(
                "SELECT attachment_key, title FROM standalone_pdfs"))
            self.log("\nNot exported: annotated PDFs with no paper in the ledger")
            for key, anns in sorted(orphans.items()):
                why = ("no parent item: use Create Parent Item in Zotero desktop"
                       if key in names else "not in the ledger: added since the last rebuild, "
                            "or its PDF is in the Zotero trash")
                self.log(f"  {names.get(key) or '?'}  [{key}]  "
                         f"{len(anns)} annotations ({why})")
            outcome["not in ledger"] = len(orphans)
        return outcome


def main(argv=None):
    from alexandria.config import load_settings
    ap = argparse.ArgumentParser(
        prog="alexandria annotations",
        description="Save Zotero highlights and comments as a Highlights file beside "
                    "each paper's note, plus a raw copy in Sorted-Papers/.annotations. "
                    "Never writes to Zotero. Dry run unless --apply.")
    ap.add_argument("--apply", action="store_true",
                    help="Actually write the records, Highlights files and note links")
    ap.add_argument("--limit", type=int,
                    help="Export at most N papers (start small)")
    ap.add_argument("--no-rebuild", action="store_true",
                    help="Use the ledger as it is instead of rebuilding it first")
    ap.add_argument("--db", type=Path, default=ledger.DB_FILE,
                    help=f"Database file (default: {ledger.DB_FILE})")
    args = ap.parse_args(argv)

    if not args.no_rebuild:
        ledger.run_rebuild(args.db)
        print()
    elif not args.db.exists():
        raise SystemExit("No ledger yet. Run without --no-rebuild.")
    pdf_dir, notes_dir = ledger.source_dirs(load_settings())
    for d in (pdf_dir, notes_dir):
        if not d.is_dir():
            raise SystemExit(f"Error: folder not found: {d}")
    print("Reading annotations from Zotero (read-only) ...\n")
    live = fetch_annotations(ledger.zotero_client())
    con = ledger.connect(args.db)
    try:
        print("APPLYING:" if args.apply else "DRY RUN (nothing is written; add --apply):")
        outcome = Exporter(con, pdf_dir, notes_dir).run(live, args.apply, args.limit)
    finally:
        con.close()
    print("\n" + (", ".join(f"{n} {k}" for k, n in outcome.items()) or "No annotations found."))
    if outcome["skipped"] or outcome["bad records"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
