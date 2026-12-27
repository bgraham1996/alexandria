"""Offline tests for `alexandria annotations` (no network, no Zotero)."""

import json

import pytest

from alexandria import annotations as ann
from alexandria import db, doctor
from alexandria.db import ZoteroData

TITLE = "How ants find their way home"


def a(key, text="Some text", comment="", page="1", kind="highlight",
      colour="#ffd400", sort="00000|000000|00000", version=5, parent="ATT1"):
    return {"key": key, "version": version, "data": {
        "key": key, "itemType": "annotation", "parentItem": parent,
        "annotationType": kind, "annotationText": text, "annotationComment": comment,
        "annotationColor": colour, "annotationPageLabel": page,
        "annotationSortIndex": sort, "dateAdded": "2026-01-02T03:04:05Z",
        "annotationPosition": json.dumps({"pageIndex": 6, "rects": []})}}


class Lib:
    def __init__(self, tmp_path):
        self.pdfs, self.notes = tmp_path / "Sorted", tmp_path / "Papers"
        self.pdfs.mkdir(), self.notes.mkdir()
        self.con = db.connect(tmp_path / "l.db")
        self.atts, self.standalone, self.lines = ["ATT1"], [], []

    def note(self, name=TITLE, body="# body\n", **fm):
        fm = {"title": TITLE, "doi": "10.1/a", "FileType": "📜 Paper",
              "Reading Status": "🟩 Read", **fm}
        p = self.notes / f"{name}.md"
        p.write_bytes(("---\n" + "\n".join(f"{k}: {v}" for k, v in fm.items())
                       + "\n---\n" + body).encode())
        return p

    def run(self, live, apply=True, **kw):
        z = ZoteroData(
            [{"key": "ITEM", "title": TITLE, "DOI": "10.1/a", "itemType": "journalArticle"}],
            [{"key": k, "parentItem": "ITEM", "md5": k} for k in self.atts],
            {}, self.standalone)
        db.rebuild(self.con, z, self.pdfs, self.notes, log=lambda *_: None)
        self.lines = []
        return dict(ann.Exporter(self.con, self.pdfs, self.notes,
                                 log=self.lines.append).run(live, apply, **kw))

    @property
    def out(self):
        return self.notes / f"{TITLE} - Highlights.md"

    def record(self, key="ATT1"):
        return self.pdfs / ".annotations" / f"{key}.json"

    def snapshot(self):
        return {p: (p.read_bytes(), p.stat().st_mtime_ns)
                for d in (self.pdfs, self.notes) for p in d.rglob("*") if p.is_file()}


@pytest.fixture
def lib(tmp_path):
    return Lib(tmp_path)


# --- rendering ---------------------------------------------------------------

@pytest.mark.parametrize("raw, shown", [
    ("p < 0.001 and x > 2", r"p \< 0.001 and x > 2"),
    ("#1 a_b *c* `d` $e$", r"\#1 a\_b \*c\* \`d\` \$e\$"),
    ("see [[note]] ==x== %%y%%", r"see \[\[note]] \=\=x\=\= \%\%y\%\%"),
    ("cited [12], 5% = fine", "cited [12], 5% = fine"),
    ("- item\n2. two\n> three", "\\- item\n2\\. two\n\\> three"),
    ("H<sub>2</sub>O <script>", r"H<sub>2</sub>O \<script>"),
    ("back\\slash", r"back\\slash"),
])
def test_escape(raw, shown):
    assert ann.escape(raw) == shown


def test_render_order_pages_comments_and_colours():
    rec = {"attachment": "ATT1", "annotations": [
        a("K3", "third", page="1124", sort="2", colour="#a28ae5"),
        a("K2", "tie b", page="1123", sort="1"),
        a("K1", "tie a", page="1123", sort="1", comment="why?"),
        a("K4", "", comment="sticky", page="", sort="3", kind="note"),
        a("K5", "", page="9", sort="4", kind="ink")]}
    text = ann.render(TITLE, "note", [rec])
    body = text.split("Paper: [[note]]\n\n")[1]
    assert body == (
        "## p. 1123\n\n> tie a\n\n^K1\n\n**Comment:** why?\n\n> tie b\n\n^K2\n\n"
        "## p. 1124\n\n> 🟣 third\n\n^K3\n\n"
        "## p. 7\n\n**Note:** sticky ^K4\n\n"
        "## p. 9\n\n> (ink annotation: not exported, see it in Zotero)\n\n^K5\n")


# --- fetch -------------------------------------------------------------------

def test_fetch_reads_every_page_and_skips_trashed():
    class Zot:
        def items(self, itemType):
            assert itemType == "annotation"
            return "first page only"

        def everything(self, query):
            assert query == "first page only"
            trashed = a("T")
            trashed["data"]["deleted"] = 1
            return [a(f"K{i}") for i in range(150)] + [trashed]

    assert len(ann.fetch_annotations(Zot())["ATT1"]) == 150


# --- export ------------------------------------------------------------------

def test_dry_run_writes_nothing(lib):
    lib.note()
    before = lib.snapshot()
    assert lib.run({"ATT1": [a("K1")]}, apply=False) == {"exported": 1}
    assert lib.snapshot() == before
    assert not lib.con.execute(
        "SELECT 1 FROM events WHERE action = 'annotations_exported'").fetchone()


def test_export_writes_record_file_and_link(lib):
    note = lib.note(body="# body\r\nno newline at end")
    before = note.read_bytes()
    live = [a("K1", "Ants count steps", comment="wow")]
    assert lib.run({"ATT1": live}) == {"exported": 1}
    rec = json.loads(lib.record().read_text())
    assert rec["annotations"] == live                       # raw, as returned
    assert (rec["item_key"], rec["doi"]) == ("ITEM", "10.1/a")
    assert "> Ants count steps" in lib.out.read_text()
    assert note.read_bytes() == before + (
        f"\n\n## Highlights\n\n[[{lib.out.stem}]]\n").encode()   # append only
    assert lib.con.execute("SELECT state FROM events WHERE "
                           "action = 'annotations_exported'").fetchone()[0] == "done"


def test_second_run_changes_nothing(lib):
    lib.note()
    lib.run({"ATT1": [a("K1")]})
    before = lib.snapshot()
    assert lib.run({"ATT1": [a("K1")]}) == {"unchanged": 1}
    assert lib.snapshot() == before


def test_edited_highlight_updates_without_a_second_link(lib):
    note = lib.note()
    lib.run({"ATT1": [a("K1", "old")]})
    linked = note.read_bytes()
    assert lib.run({"ATT1": [a("K1", "new", version=6)]}) == {"exported": 1}
    assert "> new" in lib.out.read_text() and "> old" not in lib.out.read_text()
    assert note.read_bytes() == linked


def test_highlights_file_is_not_a_paper_note(lib):
    lib.note()
    lib.run({"ATT1": [a("K1")]})
    notes, skipped = db.scan_notes(lib.notes)
    assert (len(notes), skipped) == (1, 1)


def test_second_reading_keeps_the_first_ones_highlights(lib):
    lib.note()
    lib.run({"ATT1": [a("K1", "first reading")]})
    lib.atts = ["ATT2"]                                    # archived, pushed again
    lib.run({"ATT2": [a("K2", "second reading", parent="ATT2")]})
    text = lib.out.read_text()
    assert "first reading" in text and "second reading" in text
    assert lib.record("ATT1").exists() and lib.record("ATT2").exists()
    lib.atts = []                                          # both gone from the cloud
    assert lib.run({}) == {"unchanged": 1}


def test_renamed_files_are_followed(lib):
    note = lib.note()
    lib.run({"ATT1": [a("K1")]})
    moved = lib.notes / "Ants.md"
    lib.out.rename(moved)                                  # Obsidian updates the link
    note.write_text(note.read_text().replace(lib.out.stem, "Ants"))
    assert lib.run({"ATT1": [a("K1"), a("K2", "more")]}) == {"exported": 1}
    assert not lib.out.exists() and "> more" in moved.read_text()


def test_every_note_of_the_paper_is_linked(lib):
    n1, n2 = lib.note(), lib.note("Another note")
    lib.run({"ATT1": [a("K1")]})
    made = list(lib.notes.glob("* - Highlights.md"))
    assert len(made) == 1
    assert all(f"[[{made[0].stem}]]" in n.read_text() for n in (n1, n2))


def test_users_own_file_with_that_name_is_not_overwritten(lib):
    lib.note()
    lib.out.write_text("mine")
    lib.run({"ATT1": [a("K1")]})
    assert lib.out.read_text() == "mine"
    assert (lib.notes / f"{TITLE} - Highlights (2).md").exists()


@pytest.mark.parametrize("damage", ["corrupt", "missing"])
def test_lost_record_never_drops_highlights(lib, damage):
    lib.note()
    lib.run({"ATT1": [a("K1", "first")]})
    lib.atts = ["ATT2"]
    both = {"ATT2": [a("K2", "second", parent="ATT2")]}
    lib.run(both)
    before = lib.out.read_bytes()
    if damage == "corrupt":
        lib.record("ATT1").write_text("{oops")
    else:
        lib.record("ATT1").unlink()
    result = lib.run({"ATT2": [*both["ATT2"], a("K3", parent="ATT2")]})
    assert result["skipped"] == 1
    assert lib.out.read_bytes() == before


def test_corrupt_record_is_rebuilt_while_the_pdf_is_in_the_cloud(lib):
    lib.note()
    lib.run({"ATT1": [a("K1")]})
    lib.record().write_text("{oops")
    assert lib.run({"ATT1": [a("K1")]}) == {"exported": 1}
    assert ann.read_record(lib.record())["annotations"] == [a("K1")]


def test_paper_without_a_note_saves_only_the_record(lib):
    assert lib.run({"ATT1": [a("K1")]}) == {"record only": 1}
    assert lib.record().exists() and not list(lib.notes.iterdir())


def test_limit_counts_only_papers_that_need_writing(lib):
    lib.note()
    assert lib.run({"ATT1": [a("K1")]}, limit=0) == {}
    assert not lib.record().exists()


def test_standalone_pdf_is_reported_not_exported(lib):
    lib.standalone = [{"key": "LONE", "title": "lone.pdf"}]
    assert lib.run({"LONE": [a("K1", parent="LONE")]}) == {"not in ledger": 1}
    assert any("lone.pdf" in l and "Create Parent Item" in l for l in lib.lines)
    checks = dict(doctor.drift(lib.con, doctor.load_states(lib.con)))
    assert checks["Zotero PDF with no parent item (not tracked)"] == ["lone.pdf  [LONE]"]


def test_fetch_zotero_separates_standalone_pdfs():
    pdf = {"itemType": "attachment", "contentType": "application/pdf"}
    data = [{"key": "I", "itemType": "book"}, {"key": "P", "parentItem": "I", **pdf},
            {"key": "S", **pdf}, {"key": "H", "itemType": "attachment",
                                  "contentType": "text/html"}]

    class Zot:
        items = staticmethod(lambda: None)
        everything = staticmethod(lambda _: [{"data": d} for d in data])

    z = db.fetch_zotero(Zot())
    assert [d["key"] for d in z.attachments] == ["P"]
    assert [d["key"] for d in z.standalone] == ["S"]
