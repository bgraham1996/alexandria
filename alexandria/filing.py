"""File an identified paper without Zotero (storage-tiering phase 2).

After the importer has detected a paper and found its metadata, this module:

1. skips it if a byte-identical PDF is already in Sorted-Papers;
2. finds the paper's existing Obsidian note (by DOI, else a unique exact
   title), e.g. one of the LLM-created ``To Read`` literature notes;
3. moves the PDF into Sorted-Papers, renamed to the title;
4. either adds ``pdf:`` and ``alexandria_id`` to that note (nothing else in it
   changes, including its reading status), or writes a new ``🟥 Not Read``
   note with both fields;
5. records the whole thing in the ledger as a ``pending`` event first, then
   ``done`` or ``failed``.

Nothing goes to Zotero. Pushing a paper to the cloud is ``sync``'s job once
its note says ``To Read`` (phase 3).
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

from alexandria import db as ledger
from alexandria.exporter import build_note, sanitise_filename

STATUS_IMPORTED = "imported"     # new note written
STATUS_LINKED = "linked"         # existing note got pdf: / alexandria_id
STATUS_DUPLICATE = "duplicate"   # already filed; PDF left where it was
STATUS_PARTIAL = "partial"       # PDF moved but the note could not be written


def pdf_filename(title: str, fallback: str) -> str:
    """Sorted-Papers filename for a paper (the importer's long-standing rule).

    Markup in titles (``<i>Drosophila</i>``, common in CrossRef/Zotero) is
    dropped rather than leaving "iDrosophilai", and line breaks are collapsed.
    """
    clean = re.sub(r'<[^>]*>', '', title or '')
    clean = re.sub(r'\s+', ' ', clean)
    clean = re.sub(r'[<>:"/\\|?*]', '', clean).strip('. ')
    if len(clean) > 150:
        clean = clean[:150].rsplit(' ', 1)[0]
    return f"{clean}.pdf" if clean else fallback


def unique_path(path: Path) -> Path:
    """``path``, or ``stem (n).suffix`` for the first n that is free."""
    if not path.exists():
        return path
    for i in range(2, 1000):
        cand = path.with_name(f"{path.stem} ({i}){path.suffix}")
        if not cand.exists():
            return cand
    raise FileExistsError(f"no free name for {path}")


def md5_of(path: Path) -> str:
    h = hashlib.md5()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def find_identical_pdf(pdf: Path, folder: Path) -> Path | None:
    """A PDF under ``folder`` with the same bytes (size check before hashing)."""
    if not folder.is_dir():
        return None
    size, digest = pdf.stat().st_size, None
    for p in folder.rglob("*.pdf"):
        if p.resolve() == pdf.resolve() or p.stat().st_size != size:
            continue
        digest = digest or md5_of(pdf)
        if md5_of(p) == digest:
            return p
    return None


# ---------------------------------------------------------------------------
# Frontmatter editing
# ---------------------------------------------------------------------------

def set_frontmatter_fields(text: str, fields: dict[str, str], quote: bool = True) -> str:
    """Set top-level frontmatter keys to string values.

    An existing ``key:`` line is replaced; a missing key is added just before
    the closing ``---``. Everything else in the note is left byte-for-byte.
    ``quote=False`` writes the value bare, matching the vault's own style for
    plain values such as ``Reading Status: 🟪 To Read``.
    """
    m = ledger.FRONTMATTER.match(text)
    if not m:
        raise ValueError("note has no frontmatter")
    block = m.group(1)
    lines = block.split("\n")
    for key, value in fields.items():
        shown = json.dumps(value, ensure_ascii=False) if quote else value
        line = f"{key}: {shown}"
        pat = re.compile(rf"^{re.escape(key)}:")
        idx = next((i for i, l in enumerate(lines) if pat.match(l)), None)
        if idx is None:
            lines.append(line)
        else:
            lines[idx] = line
    start, end = m.span(1)
    return text[:start] + "\n".join(lines) + text[end:]


# ---------------------------------------------------------------------------
# Finding an existing note
# ---------------------------------------------------------------------------

@dataclass
class NoteIndex:
    """DOI and title lookup over the vault's paper notes (built once per run)."""
    by_doi: dict[str, list[Path]] = field(default_factory=dict)
    by_title: dict[str, list[Path]] = field(default_factory=dict)
    fm: dict[Path, dict] = field(default_factory=dict)

    @classmethod
    def build(cls, notes_dir: Path) -> "NoteIndex":
        idx = cls()
        if notes_dir.is_dir():
            notes, _ = ledger.scan_notes(notes_dir)
            for n in notes:
                idx.add(n.path, n.fm)
        return idx

    def add(self, path: Path, fm: dict) -> None:
        self.fm[path] = fm
        doi = ledger.norm_doi(fm.get("doi"))
        if doi:
            self.by_doi.setdefault(doi, []).append(path)
        title = fm.get("title") or path.stem
        if ledger.matchable_title(title):
            self.by_title.setdefault(ledger.norm_title(title), []).append(path)

    def find(self, doi: str | None, title: str) -> tuple[Path | None, str]:
        """(note, how). DOI wins; a title match must be unique and must not
        contradict the DOI (a note with a different DOI is another paper)."""
        doi = ledger.norm_doi(doi)
        if doi and self.by_doi.get(doi):
            return sorted(self.by_doi[doi])[0], "doi"
        if not ledger.matchable_title(title):
            return None, ""
        cands = [p for p in self.by_title.get(ledger.norm_title(title), [])
                 if not (doi and ledger.norm_doi(self.fm[p].get("doi")))]
        if len(cands) == 1:
            return cands[0], "title"
        return None, ""

    def siblings(self, note: Path) -> list[Path]:
        """Every note of the same paper as ``note`` (itself included): the
        notes sharing its DOI. (A title match is only made when it is unique,
        so a note without a DOI has no siblings.)"""
        doi = ledger.norm_doi(self.fm.get(note, {}).get("doi"))
        return sorted(set(self.by_doi.get(doi, [])) | {note}) if doi else [note]


# ---------------------------------------------------------------------------
# Filing
# ---------------------------------------------------------------------------

@dataclass
class Filer:
    output_dir: Path                  # Sorted-Papers
    notes_dir: Path                   # vault / notes_folder
    vault_name: str = ""
    notes_folder: str = "Papers"
    con: object = None                # ledger connection (None: no events)
    _index: NoteIndex | None = None
    # Dry runs: what earlier files in this run would have done, so the
    # preview matches a real run (which sees the files it already moved).
    _planned_md5: dict = field(default_factory=dict)    # md5 -> planned PDF name
    _planned_names: set = field(default_factory=set)

    @classmethod
    def from_settings(cls, settings: dict, output_dir: str | None = None,
                      db_path: Path | None = None, connect: bool = True) -> "Filer":
        """Build from config.yaml. ``connect=False`` (dry runs) opens no ledger,
        so nothing at all is written."""
        from alexandria.config import expand
        obs = settings.get("obsidian", {})
        vault = Path(expand(obs.get("vault_path", "")))
        out = Path(expand(output_dir or settings.get("import", {}).get("output_dir", "")))
        folder = obs.get("notes_folder", "Papers")
        con = ledger.connect(db_path or ledger.DB_FILE) if connect else None
        return cls(out, vault / folder, vault.name, folder, con)

    @property
    def index(self) -> NoteIndex:
        if self._index is None:
            self._index = NoteIndex.build(self.notes_dir)
        return self._index

    def check(self) -> str | None:
        """A configuration problem, or None."""
        if not str(self.output_dir) or self.output_dir == Path("."):
            return "import.output_dir is not set"
        if not self.notes_dir.parent.is_dir():
            return f"vault folder not found: {self.notes_dir.parent}"
        return None

    def file(self, pdf_path: str, item: dict, dry_run: bool = False,
             log=print) -> dict:
        """File one paper. ``item`` is Zotero-shaped metadata (title, DOI, ...)."""
        src = Path(pdf_path)
        title = item.get("title") or src.stem
        result = {"file": src.name, "title": title}

        problem = self.check()
        if problem:
            return {**result, "status": "error", "message": problem}

        twin = find_identical_pdf(src, self.output_dir)
        twin_name = twin.name if twin else None
        if not twin_name and dry_run and self._planned_md5:
            twin_name = self._planned_md5.get(md5_of(src))
        if twin_name:
            log(f"  Already filed: identical PDF {twin_name} — left in place")
            return {**result, "status": STATUS_DUPLICATE,
                    "message": f"Identical PDF already in Sorted-Papers: {twin_name}"}

        note, how = self.index.find(item.get("DOI"), title)
        fm = self.index.fm.get(note, {}) if note else {}
        has_pdf = lambda name: (self.output_dir / name).exists() or name in self._planned_names
        if note and fm.get("pdf") and has_pdf(Path(str(fm["pdf"])).name):
            log(f"  Note {note.name} already has a PDF ({fm['pdf']}) — left in place")
            return {**result, "status": STATUS_DUPLICATE,
                    "message": f"Note {note.name} already has PDF {fm['pdf']}"}

        dest = unique_path(self.output_dir / pdf_filename(title, src.name))
        while dest.name in self._planned_names:
            dest = unique_path(dest.with_name(f"{dest.stem} (2){dest.suffix}"))
        # One ID per paper: reuse the earliest one on any of its notes.
        siblings = self.index.siblings(note) if note else []
        aid = (ledger.earliest_alexandria_id(
                   self.index.fm.get(p, {}).get("alexandria_id") for p in siblings)
               or ledger.new_alexandria_id())
        if note:
            action = f"link to existing note {note.name} (matched by {how})"
            note_path = note
        else:
            note_path = unique_path(self.notes_dir / (sanitise_filename(title) + ".md"))
            action = f"create note {note_path.name}"

        if dry_run:
            self._planned_md5[md5_of(src)] = dest.name
            self._planned_names.add(dest.name)
            self.index.add(note_path, {**fm, "title": fm.get("title", title),
                                       "doi": fm.get("doi", item.get("DOI")),
                                       "pdf": dest.name})
            log(f"  [DRY RUN] Would move PDF → {dest.name} and {action}")
            return {**result, "status": STATUS_LINKED if note else STATUS_IMPORTED,
                    "message": f"Dry run — would {action}", "dry_run": True}

        detail = {"source": str(src), "pdf": str(dest), "note": str(note_path),
                  "doi": ledger.norm_doi(item.get("DOI")), "title": title,
                  "linked_existing_note": bool(note)}
        event = ledger.start_event(self.con, "imported", aid, detail) if self.con else None

        def fail(status, message):
            if event:
                ledger.finish_event(self.con, event, "failed", {**detail, "error": message})
            log(f"  ERROR: {message}")
            return {**result, "status": status, "message": message}

        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.move(str(src), str(dest))
        except OSError as e:
            return fail("error", f"could not move PDF: {e}")
        log(f"  Moved → {dest}")

        try:
            if note:
                text = note_path.read_text(encoding="utf-8")
                fields = {"pdf": dest.name}
                if str(fm.get("alexandria_id") or "").strip() != aid:
                    fields["alexandria_id"] = aid
                note_path.write_text(set_frontmatter_fields(text, fields), encoding="utf-8")
                fm = {**fm, **fields}
                log(f"  Linked existing note {note_path.name} (pdf, alexandria_id)")
                for sib in siblings:
                    sib_fm = self.index.fm.get(sib, {})
                    if sib == note_path or str(sib_fm.get("alexandria_id") or "").strip() == aid:
                        continue
                    sib.write_text(set_frontmatter_fields(
                        sib.read_text(encoding="utf-8"), {"alexandria_id": aid}),
                        encoding="utf-8")
                    self.index.fm[sib] = {**sib_fm, "alexandria_id": aid}
                    log(f"  Gave {sib.name} the same alexandria_id")
            else:
                note_path.parent.mkdir(parents=True, exist_ok=True)
                note_path.write_text(
                    build_note(item, vault_name=self.vault_name,
                               notes_folder=self.notes_folder,
                               alexandria_id=aid, pdf=dest.name),
                    encoding="utf-8")
                fm = {"title": title, "doi": item.get("DOI"), "pdf": dest.name,
                      "alexandria_id": aid}
                log(f"  Created note {note_path.name} (🟥 Not Read)")
        except (OSError, ValueError) as e:
            return {**fail(STATUS_PARTIAL, f"PDF moved to {dest} but note not "
                                           f"written: {e}"), "moved_to": str(dest)}

        self.index.add(note_path, fm)
        if event:
            ledger.finish_event(self.con, event, "done", detail)
        status = STATUS_LINKED if note else STATUS_IMPORTED
        return {**result, "status": status, "moved_to": str(dest),
                "note": str(note_path), "alexandria_id": aid,
                "message": f"{'Linked' if note else 'Created'} note {note_path.name}"}
