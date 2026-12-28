"""Offline tests for `alexandria sync` against a fake Zotero (no network)."""

import hashlib
import json
from collections import defaultdict

import pytest
from pyzotero.errors import ResourceNotFoundError

from alexandria import db, doctor
from alexandria.annotations import Exporter
from alexandria.db import ZoteroData, read_frontmatter
from alexandria.sync import Refused, Syncer


def md5(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


class FakeZot:
    """Just enough of pyzotero for sync and importer._attach_pdf."""

    def __init__(self):
        self.items, self.kids, self.files = {}, defaultdict(list), {}
        self.deleted, self.created, self.n = [], [], 0
        self.delete_works = True
        self.trashed, self.restored, self.on_trash = [], [], None

    def add_item(self, key, title, doi=""):
        self.items[key] = {"key": key, "version": 1, "data": {
            "key": key, "title": title, "DOI": doi, "itemType": "journalArticle"}}

    def add_att(self, key, parent, content: bytes):
        self.items[key] = {"key": key, "version": 1, "data": {
            "key": key, "itemType": "attachment", "parentItem": parent,
            "md5": md5(content), "linkMode": "imported_file",
            "contentType": "application/pdf", "filename": f"{key}.pdf"}}
        self.kids[parent].append(self.items[key])
        self.files[key] = content

    def annotate(self, att_key, key=None, kind="highlight", text="A highlight"):
        """As the live API: the attachment's own version does not change."""
        key = key or f"{att_key}N{len(self.kids[att_key])}"
        self.kids[att_key].append({"key": key, "version": 7, "data": {
            "key": key, "itemType": "annotation", "parentItem": att_key,
            "annotationType": kind, "annotationText": text, "annotationPageLabel": "3",
            "annotationSortIndex": key, "annotationColor": "#ffd400",
            "dateAdded": "2026-01-01T00:00:00Z"}})

    # pyzotero surface
    def item(self, key):
        if key not in self.items:
            raise ResourceNotFoundError("gone")
        return self.items[key]

    def children(self, key):
        return [k for k in self.kids.get(key, []) if not k["data"].get("deleted")]

    def everything(self, first_page):
        return first_page

    def update_item(self, payload):
        """Only what sync uses: moving an item to the trash and back."""
        assert set(payload) == {"key", "version", "deleted"}
        it = self.items[payload["key"]]
        assert payload["version"] == it["version"]
        it["version"] += 1
        if payload["deleted"]:
            it["data"]["deleted"] = 1
            self.trashed.append(payload["key"])
            if self.on_trash:
                self.on_trash()
        else:
            it["data"].pop("deleted", None)
            self.restored.append(payload["key"])

    def file(self, key):
        return self.files[key]

    def delete_item(self, payload):
        self.deleted.append(payload["key"])
        if self.delete_works:
            gone = self.items.pop(payload["key"])
            self.kids[gone["data"]["parentItem"]].remove(gone)

    def create_items(self, items):
        self.n += 1
        key = f"NEW{self.n}"
        self.created.append(items[0])
        self.add_item(key, items[0]["title"], items[0].get("DOI", ""))
        return {"successful": {"0": {"key": key}}}

    def attachment_simple(self, paths, parent):
        self.n += 1
        with open(paths[0], "rb") as f:
            self.add_att(f"UP{self.n}", parent, f.read())

    def zdata(self):
        items, atts, counts = [], [], {}
        for it in self.items.values():
            d = it["data"]
            if d.get("deleted"):
                continue
            (atts if d["itemType"] == "attachment" else items).append(d)
        for key, kids in self.kids.items():
            n = sum(1 for k in kids if k["data"]["itemType"] == "annotation")
            if n:
                counts[key] = n
        return ZoteroData(items, atts, counts)


A, B, C, D, E, F = (f"Paper {x} about something interesting" for x in "ABCDEF")


@pytest.fixture
def lib(tmp_path):
    pdfs, notes = tmp_path / "Sorted", tmp_path / "V" / "Papers"
    pdfs.mkdir(parents=True)
    notes.mkdir(parents=True)
    z = FakeZot()

    def note(title, status, **extra):
        lines = [f'title: "{title}"', "FileType: 📜 Paper", f"Reading Status: {status}"]
        lines += [f'{k}: "{v}"' for k, v in extra.items()]
        (notes / f"{title}.md").write_text("---\n" + "\n".join(lines) + "\n---\n# body\n")

    # A: Not Read, cloud + identical local copy          -> archive
    z.add_item("IA", A, "10.1/a"); z.add_att("AA", "IA", b"%PDF a")
    (pdfs / f"{A}.pdf").write_bytes(b"%PDF a")
    note(A, "🟥 Not Read", zotero_key="IA")
    # B: Read, cloud only                                -> copy, archive
    z.add_item("IB", B, "10.1/b"); z.add_att("AB", "IB", b"%PDF b")
    note(B, "🟩 Read", doi="10.1/b")
    # C: no note, cloud + local                          -> note, archive
    z.add_item("IC", C, "10.1/c"); z.add_att("AC", "IC", b"%PDF c")
    (pdfs / f"{C}.pdf").write_bytes(b"%PDF c")
    # D: Not Read, annotated, cloud + local              -> export, archive (trash)
    z.add_item("ID", D, "10.1/d"); z.add_att("AD", "ID", b"%PDF d"); z.annotate("AD")
    (pdfs / f"{D}.pdf").write_bytes(b"%PDF d")
    note(D, "🟥 Not Read", zotero_key="ID")
    # E: To Read, local only, no Zotero item              -> push (new item)
    (pdfs / f"{E}.pdf").write_bytes(b"%PDF e")
    note(E, "🟪 To Read", doi="10.1/e", pdf=f"{E}.pdf", zotero_key="GONE")  # stale key
    # F: Reading, Zotero item with no PDF, local copy     -> push (existing item)
    z.add_item("IF", F, "10.1/f")
    (pdfs / f"{F}.pdf").write_bytes(b"%PDF f")
    note(F, "🟨 Reading", zotero_key="IF", pdf=f"{F}.pdf")

    con = db.connect(tmp_path / "l.db")

    def rebuild():
        db.rebuild(con, z.zdata(), pdfs, notes, log=lambda *_: None)
        return doctor.sync_plan(doctor.load_states(con))

    syncer = Syncer(z, con, pdfs, notes, "V", "Papers", lookup=None, log=lambda *_: None)
    return z, con, pdfs, notes, rebuild, syncer


def fm(notes, title):
    return read_frontmatter((notes / f"{title}.md").read_text())


def counts(plan):
    return {k: len(v) for k, v in plan.items()}


def test_plan_matches_the_scenario(lib):
    *_, rebuild, _ = lib
    assert counts(rebuild()) == {"archive": 1, "archive_needs_copy": 1,
                                 "no_note_archive": 1, "archive_annotated": 1, "push": 2}


def test_dry_run_changes_nothing(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    syncer.zot = None                       # a dry run must not even talk to Zotero
    before = {p: p.read_bytes() for p in list(pdfs.iterdir()) + list(notes.iterdir())}
    out = syncer.run(rebuild(), apply=False)
    assert out == {"would_archive": 1, "would_archive_needs_copy": 1,
                   "would_no_note_archive": 1, "would_archive_annotated": 1,
                   "would_push": 2}
    assert {p: p.read_bytes() for p in list(pdfs.iterdir()) + list(notes.iterdir())} == before
    assert con.execute("SELECT count(*) FROM events WHERE action != 'rebuilt'").fetchone()[0] == 0


def test_apply_carries_out_the_plan(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    out = syncer.run(rebuild(), apply=True)
    assert out == {"archive": 1, "archive_needs_copy": 1, "no_note_archive": 1,
                   "archive_annotated": 1, "push": 2}

    assert sorted(z.deleted) == ["AA", "AB", "AC"]
    assert z.trashed == ["AD"] and not z.restored            # annotated: trash, not delete
    assert {"IA", "IB", "IC", "ID", "AD"} <= set(z.items)   # items are kept
    assert (pdfs / f"{B}.pdf").read_bytes() == b"%PDF b"     # copied down first
    assert fm(notes, A)["pdf"] == f"{A}.pdf"                 # link written before delete
    assert fm(notes, B)["zotero_key"] == "IB"
    c_note = fm(notes, C)
    assert c_note["Reading Status"] == "🟥 Not Read" and c_note["zotero_key"] == "IC"
    assert db.is_alexandria_id(c_note["alexandria_id"])

    assert z.created[0]["title"] == E and fm(notes, E)["zotero_key"] == "NEW1"  # stale key replaced
    assert fm(notes, F)["zotero_key"] == "IF"                 # a live key is kept
    assert any(k["data"].get("md5") == md5(b"%PDF f") for k in z.children("IF"))

    states = [tuple(r) for r in con.execute(
        "SELECT action, state FROM events WHERE action != 'rebuilt' ORDER BY id")]
    assert all(s == "done" for _, s in states)
    assert sorted(a for a, _ in states) == sorted(
        ["copied", "note_created", "annotations_exported"] + ["archived"] * 4 + ["pushed"] * 2)

    # afterwards the ledger still links everything, and there is nothing left to do
    plan = rebuild()
    assert counts(plan) == {"keep": 2}
    unmatched = con.execute("SELECT count(*) FROM files WHERE paper_id IS NULL").fetchone()[0]
    assert unmatched == 0


def test_running_twice_is_a_no_op(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    syncer.run(rebuild(), apply=True)
    deleted = list(z.deleted)
    assert syncer.run(rebuild(), apply=True) == {}
    assert z.deleted == deleted


def test_gate_status_flipped_to_to_read_after_planning(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    plan = rebuild()
    path = notes / f"{A}.md"
    path.write_text(path.read_text().replace("🟥 Not Read", "🟪 To Read"))
    out = syncer.run(plan, apply=True, only="archive")
    assert "AA" not in z.deleted and out["refused"] == 1


def test_gate_local_copy_changed_after_planning(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    plan = rebuild()
    (pdfs / f"{A}.pdf").write_bytes(b"%PDF a, edited")
    syncer.run(plan, apply=True, only="archive")
    assert "AA" not in z.deleted


def test_gate_annotation_added_after_planning(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    plan = rebuild()
    z.annotate("AA")
    syncer.run(plan, apply=True, only="archive")
    assert "AA" not in z.deleted


def test_gate_corrupt_download_is_not_kept_or_archived(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    plan = rebuild()
    z.files["AB"] = b"truncated"
    syncer.run(plan, apply=True, only="archive")
    assert "AB" not in z.deleted
    assert not any(p.name.startswith(B) for p in pdfs.iterdir())
    failed = con.execute("SELECT count(*) FROM events WHERE action='copied' "
                         "AND state='failed'").fetchone()[0]
    assert failed == 1


def test_delete_that_does_not_take_stops_the_run(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    z.delete_works = False
    with pytest.raises(RuntimeError, match="still present"):
        syncer.run(rebuild(), apply=True, only="archive")
    assert con.execute("SELECT state FROM events WHERE action='archived'").fetchone()[0] == "failed"


def test_limit_and_only(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    assert syncer.run(rebuild(), apply=True, only="archive", limit=1) == {"archive": 1}
    assert z.deleted == ["AA"] and not z.created
    assert syncer.run(rebuild(), apply=True, only="push") == {"push": 2}
    assert z.deleted == ["AA"]


def test_all_notes_of_a_paper_get_one_alexandria_id(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    early = db.new_alexandria_id(ms=1_600_000_000_000)
    late = db.new_alexandria_id()
    # E gets two more notes (same DOI): one with a later ID, one with the earliest.
    for name, aid in (("E copy one", late), ("E copy two", early)):
        (notes / f"{name}.md").write_text(
            f'---\ntitle: "{E}"\nFileType: 📜 Paper\nReading Status: 🟪 To Read\n'
            f'doi: "10.1/e"\nalexandria_id: "{aid}"\n---\n# body\n')
    syncer.run(rebuild(), apply=True)
    ids = {read_frontmatter(p.read_text()).get("alexandria_id")
           for p in notes.iterdir() if read_frontmatter(p.read_text()).get("doi") == "10.1/e"}
    assert ids == {early}                                    # the earliest wins, everywhere
    rebuild()
    checks = dict(doctor.drift(con, doctor.load_states(con)))
    assert checks["Notes for one paper have different alexandria_ids"] == []


# --- annotated papers --------------------------------------------------------

def only_d(plan):
    return {"archive_annotated": plan["archive_annotated"]}


def highlights(notes, title=D):
    return notes / f"{title} - Highlights.md"


def test_annotated_paper_is_exported_then_trashed(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    out = syncer.run(only_d(rebuild()), apply=True)
    assert out == {"archive_annotated": 1}
    rec = json.loads((pdfs / ".annotations" / "AD.json").read_text())
    assert [a["key"] for a in rec["annotations"]] == ["ADN0"]
    assert rec["alexandria_id"] == fm(notes, D)["alexandria_id"]   # ID written first
    assert "> A highlight\n\n^ADN0" in highlights(notes).read_text()
    assert f"[[{D} - Highlights]]" in (notes / f"{D}.md").read_text()
    assert z.trashed == ["AD"] and "AD" not in z.deleted
    detail = json.loads(con.execute(
        "SELECT detail FROM events WHERE action = 'archived'").fetchone()[0])
    assert detail["trashed"] and detail["annotations"] == 1


def test_annotated_cloud_only_paper_is_copied_first(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    (pdfs / f"{D}.pdf").unlink()
    syncer.run(only_d(rebuild()), apply=True)
    assert (pdfs / f"{D}.pdf").read_bytes() == b"%PDF d" and z.trashed == ["AD"]


def test_annotated_paper_without_a_note_gets_one(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    (notes / f"{D}.md").unlink()
    assert syncer.run({"no_note_annotated": rebuild()["no_note_annotated"]},
                      apply=True) == {"no_note_annotated": 1}
    assert f"[[{D} - Highlights]]" in (notes / f"{D}.md").read_text()
    assert z.trashed == ["AD"]


def test_to_read_annotated_paper_stays(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    plan = rebuild()
    path = notes / f"{D}.md"
    path.write_text(path.read_text().replace("🟥 Not Read", "🟪 To Read"))
    assert syncer.run(only_d(plan), apply=True) == {"refused": 1}   # changed after planning
    assert "archive_annotated" not in rebuild()
    assert not z.trashed and not highlights(notes).exists()


@pytest.mark.parametrize("kind", ["image", "ink", "something-new"])
def test_annotation_we_cannot_export_keeps_the_pdf(lib, kind):
    z, con, pdfs, notes, rebuild, syncer = lib
    z.annotate("AD", kind=kind)
    assert syncer.run(only_d(rebuild()), apply=True) == {"refused": 1}
    assert not z.trashed and not z.deleted


def break_new_highlight(z, pdfs, notes):
    z.annotate("AD")


def break_edited_highlight(z, pdfs, notes):
    z.kids["AD"][0]["version"] += 1


def break_record(z, pdfs, notes):
    (pdfs / ".annotations" / "AD.json").write_text("{oops")


def break_file(z, pdfs, notes):
    highlights(notes).write_text(highlights(notes).read_text().replace("^ADN0", ""))


def break_file_gone(z, pdfs, notes):
    highlights(notes).unlink()


def break_link(z, pdfs, notes):
    p = notes / f"{D}.md"
    p.write_text(p.read_text().replace(f"[[{D} - Highlights]]", ""))


@pytest.mark.parametrize("damage", [break_new_highlight, break_edited_highlight, break_record,
                                    break_file, break_file_gone, break_link])
def test_gate_refuses_when_export_is_not_intact(lib, damage):
    """Whatever goes wrong between the export and the archive, the PDF stays."""
    z, con, pdfs, notes, rebuild, syncer = lib
    s = rebuild()["archive_annotated"][0]
    syncer.annotations(s)
    damage(z, pdfs, notes)
    with pytest.raises(Refused):
        syncer.archive(s)
    assert not z.trashed and not z.deleted


def test_highlight_arriving_during_the_trash_is_restored_then_retried(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    z.on_trash = lambda: z.annotate("AD", text="just in time")
    assert syncer.run(only_d(rebuild()), apply=True) == {"refused": 1}
    assert z.restored == ["AD"] and not z.items["AD"]["data"].get("deleted")
    z.on_trash = None
    assert syncer.run(only_d(rebuild()), apply=True) == {"archive_annotated": 1}
    assert "just in time" in highlights(notes).read_text()


def test_late_highlight_on_a_trashed_pdf_is_still_exported(lib):
    # Zotero keeps listing a trashed attachment's annotations.
    z, con, pdfs, notes, rebuild, syncer = lib
    syncer.run(only_d(rebuild()), apply=True)
    z.annotate("AD", text="synced late")
    rebuild()
    out = Exporter(con, pdfs, notes, log=lambda *_: None).run({"AD": z.kids["AD"]}, True)
    assert out == {"exported": 1}
    assert "synced late" in highlights(notes).read_text()
    rec = json.loads((pdfs / ".annotations" / "AD.json").read_text())
    assert rec["item_key"] == "ID"


def test_archived_annotated_paper_can_be_read_again(lib):
    z, con, pdfs, notes, rebuild, syncer = lib
    syncer.run(only_d(rebuild()), apply=True)
    path = notes / f"{D}.md"
    path.write_text(path.read_text().replace("🟥 Not Read", "🟪 To Read"))
    plan = rebuild()
    syncer.run({"push": [s for s in plan["push"] if s.title == D]}, apply=True)
    z.annotate("UP1", text="second reading")
    path.write_text(path.read_text().replace("🟪 To Read", "🟩 Read"))
    assert syncer.run(only_d(rebuild()), apply=True) == {"archive_annotated": 1}
    text = highlights(notes).read_text()
    assert "A highlight" in text and "second reading" in text
    assert z.trashed == ["AD", "UP1"]
