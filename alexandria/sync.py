"""``alexandria sync``: move PDFs in and out of Zotero cloud storage.

Storage-tiering phase 3 (``project/design/storage-tiering.md``). The plan comes
from ``doctor`` (same rules, same categories); this module carries it out.

**Dry run by default.** Nothing is changed without ``--apply``.

What ``--apply`` does, per paper, in this order:

* **copy**: a cloud PDF with no byte-identical local copy is downloaded into
  Sorted-Papers. The download must match the attachment's MD5.
* **note**: a cloud PDF with no note gets a ``🟥 Not Read`` note built from
  its Zotero item (decision 2026-12-16).
* **annotations**: an annotated paper's highlights are exported next to its note
  (``alexandria annotations``, for this one paper).
* **archive**: the cloud attachment is deleted (the Zotero item is kept). An
  annotated one goes to the Zotero trash instead, where it can be restored.
* **push**: a ``To Read`` / ``Reading`` paper's local PDF is uploaded, onto its
  existing Zotero item or a new one (metadata from CrossRef by DOI, else the note).

Safety gates, re-checked live against Zotero and the disk right before each
delete, never trusting the ledger alone:

1. every note for the paper still says neither ``To Read`` nor ``Reading``;
2. the attachment's *current* MD5 equals the MD5 of a local file, re-hashed now;
3. every annotation on the attachment is in the raw record and the Highlights
   file on disk, at its current version. Zotero does not refuse a write when an
   annotation arrives at the last moment (annotating leaves the attachment's
   version alone), so annotated PDFs are trashed, checked again, and restored
   if anything changed.

Before deleting, the note gets ``pdf:`` (and ``zotero_key`` / ``alexandria_id``
if missing). Once the attachment is gone, the ledger can no longer link the
local PDF to the paper by MD5, so the note must carry that link. Every step is
a ``pending`` event first, then ``done`` / ``failed``. Any unexpected error
stops the run.
"""

from __future__ import annotations

import argparse
import hashlib
import json
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from alexandria import db as ledger
from alexandria import doctor
from alexandria.annotations import Exporter, Skipped
from alexandria.filing import md5_of, pdf_filename, set_frontmatter_fields, unique_path

ARCHIVE_STEPS = {
    "archive": ("archive",),
    "archive_needs_copy": ("copy", "archive"),
    "archive_annotated": ("copy", "annotations", "archive"),
    "no_note_archive": ("note", "archive"),
    "no_note_needs_copy": ("copy", "note", "archive"),
    "no_note_annotated": ("copy", "note", "annotations", "archive"),
}
PUSH_STEPS = {"push": ("push",)}
REPORT_ONLY = ("keep", "push_blocked")


class Refused(Exception):
    """A safety gate said no. The paper is skipped; the run continues."""


def _not_found(exc: Exception) -> bool:
    return type(exc).__name__ == "ResourceNotFoundError"


@dataclass
class Syncer:
    zot: object
    con: object
    pdf_dir: Path
    notes_dir: Path
    vault_name: str = ""
    notes_folder: str = "Papers"
    lookup: object = None        # doi -> Zotero-shaped dict or None (CrossRef)
    log: object = print
    _exporter: Exporter | None = None

    # -- notes ---------------------------------------------------------------

    def _read_fm(self, path) -> tuple[str, dict]:
        text = Path(path).read_text(encoding="utf-8")
        return text, ledger.read_frontmatter(text) or {}

    def current_statuses(self, s: doctor.PaperState) -> set:
        out = set()
        for p in s.note_paths:
            status = ledger.norm_status(self._read_fm(p)[1].get("Reading Status"))
            if status:
                out.add(status)
        return out

    def paper_id(self, s: doctor.PaperState) -> str:
        """The paper's one ``alexandria_id``: the earliest valid ID already on
        any of its notes (ULIDs sort by creation time), else a new one."""
        return (ledger.earliest_alexandria_id(
                    self._read_fm(p)[1].get("alexandria_id") for p in s.note_paths)
                or ledger.new_alexandria_id())

    def write_links(self, s: doctor.PaperState, pdf: str, zotero_key: str | None) -> None:
        """Make every note of the paper carry ``pdf:``, ``zotero_key`` and the
        paper's ``alexandria_id``. An existing ``pdf:`` that resolves and a
        ``zotero_key`` that is still one of the paper's Zotero items are kept
        (a key whose item is gone is replaced); all notes end up with one ID."""
        aid = self.paper_id(s)
        for p in s.note_paths:
            text, fm = self._read_fm(p)
            fields = {}
            cur = fm.get("pdf")
            if not cur or not (self.pdf_dir / Path(str(cur)).name).exists():
                fields["pdf"] = pdf
            cur_key = str(fm.get("zotero_key") or "").strip()
            if zotero_key and cur_key != zotero_key and cur_key not in s.item_keys:
                fields["zotero_key"] = zotero_key
            if str(fm.get("alexandria_id") or "").strip() != aid:
                fields["alexandria_id"] = aid
            if fields:
                Path(p).write_text(set_frontmatter_fields(text, fields), encoding="utf-8")

    # -- events --------------------------------------------------------------

    def _step(self, action: str, ref: str, detail: dict, fn):
        """Run ``fn`` inside a pending -> done/failed event."""
        ev = ledger.start_event(self.con, action, ref, detail)
        try:
            extra = fn() or {}
        except Exception as e:
            ledger.finish_event(self.con, ev, "failed", {**detail, "error": str(e)})
            raise
        ledger.finish_event(self.con, ev, "done", {**detail, **extra})

    # -- steps ---------------------------------------------------------------

    def copy(self, s: doctor.PaperState) -> None:
        """Download every stored attachment that has no local twin."""
        for key, _, _ in s.stored:
            att = self.zot.item(key)
            md5 = att["data"].get("md5")
            if not md5 or md5 in s.local_md5:
                continue
            dest = unique_path(self.pdf_dir / pdf_filename(s.title, f"{key}.pdf"))

            def fetch(att=att, md5=md5, dest=dest, key=key):
                data = self.zot.file(key)
                if hashlib.md5(data).hexdigest() != md5:
                    raise Refused(f"download of {key} does not match its MD5")
                tmp = dest.with_name(dest.name + ".part")
                tmp.write_bytes(data)
                tmp.replace(dest)
                s.local_md5[md5] = len(data)
                s.local_path[md5] = str(dest)
                return {"bytes": len(data)}

            self._step("copied", s.att_item.get(key, key),
                       {"attachment": key, "pdf": str(dest)}, fetch)
            self.log(f"    copied cloud PDF → {dest.name}")

    def note(self, s: doctor.PaperState) -> None:
        """Write a Not Read note for a cloud PDF that has none."""
        from alexandria.exporter import build_note, sanitise_filename
        key = s.stored[0][0]
        item_key = s.att_item[key]
        data = self.zot.item(item_key)["data"]
        local = s.local_path.get(s.stored[0][1])
        if not local:
            raise Refused("no local copy to point the note at")
        title = data.get("title") or s.title
        path = unique_path(self.notes_dir / (sanitise_filename(title) + ".md"))
        aid = ledger.new_alexandria_id()

        def write():
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(build_note(data, vault_name=self.vault_name,
                                       notes_folder=self.notes_folder,
                                       alexandria_id=aid, pdf=Path(local).name),
                            encoding="utf-8")
            s.note_paths.append(str(path))
            s.statuses.add(ledger.STATUS_NOT_READ)

        self._step("note_created", aid, {"note": str(path), "zotero_key": item_key}, write)
        self.log(f"    wrote note {path.name} (🟥 Not Read)")

    @property
    def exporter(self) -> Exporter:
        if self._exporter is None:
            self._exporter = Exporter(self.con, self.pdf_dir, self.notes_dir,
                                      log=lambda m: self.log(f"  {m}"))
        return self._exporter

    def _children(self, key: str) -> list[dict]:
        """Every child of an attachment, all pages."""
        return list(self.zot.everything(self.zot.children(key)))

    def annotations(self, s: doctor.PaperState) -> None:
        """Export the paper's annotations (reads Zotero, writes only locally)."""
        if self.current_statuses(s) & ledger.CLOUD_STATUSES:
            raise Refused("a note now says To Read / Reading")
        live = {key: kids for key, _, _ in s.stored if (kids := self._children(key))}
        if any(k["data"].get("itemType") != "annotation"
               for kids in live.values() for k in kids):
            raise Refused("an attachment has child items that aren't annotations")
        local = s.local_path.get(s.stored[0][1])
        if not local:
            raise Refused("no local copy of the PDF")
        # First, so that the raw record carries the paper's alexandria_id.
        self.write_links(s, Path(local).name, s.att_item[s.stored[0][0]])
        try:
            self.exporter.export(s, live, self.exporter.saved_for(s), apply=True,
                                 aid=self.paper_id(s))
        except Skipped as e:
            raise Refused(str(e)) from e

    def _trash(self, s: doctor.PaperState, key: str, att: dict) -> dict:
        """Move an annotated attachment to the Zotero trash. Check its
        annotations again afterwards, and restore it if any slipped in."""
        self.zot.update_item({"key": key, "version": att["version"], "deleted": 1})
        trashed = self.zot.item(key)
        if not trashed["data"].get("deleted"):
            raise RuntimeError(f"attachment {key} is not in the trash after the update")
        kids = self._children(key)
        try:
            self.exporter.verify(s, key, kids)
        except Skipped as e:
            self.zot.update_item({"key": key, "version": trashed["version"], "deleted": 0})
            if self.zot.item(key)["data"].get("deleted"):
                raise RuntimeError(f"attachment {key} is still in the Zotero trash after "
                                   f"trying to restore it ({e})") from e
            raise Refused(f"{e}; restored from the trash, run sync again") from e
        return {"trashed": True, "annotations": len(kids)}

    def archive(self, s: doctor.PaperState) -> None:
        """Remove the paper's cloud attachments, behind the safety gates."""
        if not s.note_paths:
            raise Refused("no note")
        if self.current_statuses(s) & ledger.CLOUD_STATUSES:
            raise Refused("a note now says To Read / Reading")
        for key, _, _ in s.stored:
            att = self.zot.item(key)
            md5 = att["data"].get("md5")
            if not md5:
                continue
            local = s.local_path.get(md5)
            if not local or not Path(local).is_file() or md5_of(Path(local)) != md5:
                raise Refused(f"no verified local copy of attachment {key}")
            kids = self._children(key)
            if kids:
                try:
                    self.exporter.verify(s, key, kids)
                except Skipped as e:
                    raise Refused(str(e)) from e
            item_key = s.att_item[key]
            self.write_links(s, Path(local).name, item_key)

            def delete(att=att, key=key):
                self.zot.delete_item(att)
                try:
                    self.zot.item(key)
                except Exception as e:
                    if _not_found(e):
                        return {}
                    raise
                raise RuntimeError(f"attachment {key} still present after delete")

            remove = (lambda att=att, key=key: self._trash(s, key, att)) if kids else delete
            self._step("archived", item_key,
                       {"attachment": key, "md5": md5, "local": local}, remove)
            how = "moved to the Zotero trash" if kids else "deleted"
            self.log(f"    archived: cloud copy {key} {how}, local {Path(local).name} kept")

    def push(self, s: doctor.PaperState) -> None:
        """Upload the local PDF to Zotero (existing item, else a new one)."""
        from alexandria.importer import _attach_pdf
        if not self.current_statuses(s) & ledger.CLOUD_STATUSES:
            raise Refused("no note says To Read / Reading any more")
        local = self._pdf_for_push(s)
        if not local:
            raise Refused("no local PDF")
        item_key = s.item_keys[0] if s.item_keys else None

        def upload():
            nonlocal item_key
            created = False
            if not item_key:
                item_key, created = self._create_item(s), True
            ok, err = _attach_pdf(self.zot, item_key, str(local))
            if not ok:
                raise RuntimeError(f"upload to {item_key} failed: {err}")
            self.write_links(s, local.name, item_key)
            return {"item": item_key, "created_item": created}

        self._step("pushed", s.item_keys[0] if s.item_keys else s.doi or s.title,
                   {"pdf": str(local)}, upload)
        self.log(f"    pushed {local.name} → Zotero item {item_key}")

    def _pdf_for_push(self, s: doctor.PaperState) -> Path | None:
        for p in s.note_paths:
            name = self._read_fm(p)[1].get("pdf")
            if name and (self.pdf_dir / Path(str(name)).name).is_file():
                return self.pdf_dir / Path(str(name)).name
        paths = sorted(s.local_path.values())
        return Path(paths[0]) if paths else None

    def _create_item(self, s: doctor.PaperState) -> str:
        data = self.lookup(s.doi) if (self.lookup and s.doi) else None
        if not data:
            fm = self._read_fm(s.note_paths[0])[1]
            authors = fm.get("authors") or []
            data = {"itemType": "journalArticle",
                    "title": str(fm.get("title") or s.title),
                    "creators": [{"creatorType": "author", "name": str(a)}
                                 for a in (authors if isinstance(authors, list) else [authors])],
                    "date": str(fm.get("date") or ""),
                    "DOI": str(fm.get("doi") or ""),
                    "url": str(fm.get("url") or ""),
                    "publicationTitle": str(fm.get("publication") or "")}
        resp = self.zot.create_items([data])
        if not resp or not resp.get("successful"):
            raise RuntimeError(f"could not create Zotero item: {resp.get('failed') if resp else resp}")
        return resp["successful"]["0"]["key"]

    # -- run -----------------------------------------------------------------

    def run(self, plan: dict, apply: bool, only: str | None = None,
            limit: int | None = None) -> Counter:
        steps = {}
        if only in (None, "archive"):
            steps.update(ARCHIVE_STEPS)
        if only in (None, "push"):
            steps.update(PUSH_STEPS)
        outcome = Counter()
        done = 0
        for cat, all_steps in steps.items():
            for s in sorted(plan.get(cat, []), key=lambda s: s.title.lower()):
                if limit is not None and done >= limit:
                    return outcome
                done += 1
                self.log(f"  [{cat}] {s.title[:90]}")
                chain = all_steps
                if s.annotations and s.all_cloud_copies_local:
                    chain = tuple(step for step in all_steps if step != "copy")
                if not apply:
                    self.log(f"    would: {' → '.join(chain)}")
                    outcome["would_" + cat] += 1
                    continue
                try:
                    for step in chain:
                        getattr(self, step)(s)
                    outcome[cat] += 1
                except Refused as r:
                    self.log(f"    SKIPPED (safety gate): {r}")
                    outcome["refused"] += 1
        return outcome


def lookup_crossref(doi: str) -> dict | None:
    from alexandria.importer import crossref_to_zotero, lookup_crossref_doi
    cr = lookup_crossref_doi(doi)
    return crossref_to_zotero(cr) if cr and cr.get("type") == "journal-article" else None


def main(argv=None):
    from alexandria.config import expand, load_settings
    ap = argparse.ArgumentParser(
        prog="alexandria sync",
        description="Push To Read / Reading papers to Zotero cloud storage and "
                    "archive the rest (highlights exported, cloud copy removed, local "
                    "copy and Zotero item kept). Dry run unless --apply.")
    ap.add_argument("--apply", action="store_true",
                    help="Actually change Zotero / the vault / Sorted-Papers")
    ap.add_argument("--only", choices=("archive", "push"),
                    help="Only archive, or only push")
    ap.add_argument("--limit", type=int,
                    help="Act on at most N papers (start small)")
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

    settings = load_settings()
    pdf_dir, notes_dir = ledger.source_dirs(settings)
    vault = Path(expand(settings.get("obsidian", {}).get("vault_path", "")))
    con = ledger.connect(args.db)
    try:
        plan = doctor.sync_plan(doctor.load_states(con))
        print("Plan:")
        for key, label in doctor.PLAN:
            if plan.get(key):
                note = "  (reported only)" if key in REPORT_ONLY else ""
                print(f"  {len(plan[key]):>4}  {label}{note}")
        print()
        zot = ledger.zotero_client() if args.apply else None
        syncer = Syncer(zot, con, pdf_dir, notes_dir, vault.name,
                        settings.get("obsidian", {}).get("notes_folder", "Papers"),
                        lookup=lookup_crossref)
        print("APPLYING:" if args.apply else "DRY RUN (nothing is changed; add --apply):")
        try:
            outcome = syncer.run(plan, args.apply, args.only, args.limit)
        except Exception as e:
            print(f"\nSTOPPED on an unexpected error: {e!r}")
            print("The step in progress is recorded as a failed event; "
                  "run `alexandria doctor --rebuild` to see the state.")
            raise SystemExit(1)
    finally:
        con.close()

    if any(outcome[c] for c in ("archive_annotated", "no_note_annotated")):
        print("\nAnnotated PDFs are in the Zotero trash. They use quota until you empty "
              "it; until then you can restore them there.")
    print("\nResult: " + (", ".join(f"{v} {k}" for k, v in sorted(outcome.items()))
                          or "nothing to do"))
    if not args.apply:
        print("Safety gates (MD5, annotations, note status) are re-checked live "
              "for each paper when you --apply.")
    if outcome.get("refused"):
        raise SystemExit(1)
