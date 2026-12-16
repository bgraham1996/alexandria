"""Offline tests for filing a paper without Zotero (storage-tiering phase 2)."""

import json

import pytest

from alexandria import db, filing
from alexandria.db import read_frontmatter
from alexandria.exporter import build_note

TITLE = "Dead zones enable flexible phase organisation"
ITEM = {"itemType": "journalArticle", "title": TITLE, "DOI": "10.1/ABC",
        "creators": [{"creatorType": "author", "firstName": "A", "lastName": "B"}],
        "date": "2024", "abstractNote": "An abstract."}


@pytest.fixture
def env(tmp_path):
    inbox, out, notes = tmp_path / "Unsorted", tmp_path / "Sorted", tmp_path / "V" / "Papers"
    for d in (inbox, out, notes):
        d.mkdir(parents=True)
    con = db.connect(tmp_path / "l.db")
    filer = filing.Filer(out, notes, "V", "Papers", con)
    pdf = inbox / "download.pdf"
    pdf.write_bytes(b"%PDF the paper")
    return filer, pdf, out, notes, con


def quiet(*_):
    pass


def events(con):
    return [tuple(r) for r in con.execute("SELECT action, state, ref FROM events")]


# --- helpers -----------------------------------------------------------------

def test_set_frontmatter_fields_adds_and_replaces_only_those_keys():
    text = "---\ntitle: x\npdf: old.pdf\n---\n# Body\n\npdf: not frontmatter\n"
    out = filing.set_frontmatter_fields(text, {"pdf": "new.pdf", "alexandria_id": "01A"})
    assert out == ('---\ntitle: x\npdf: "new.pdf"\nalexandria_id: "01A"\n---\n'
                   "# Body\n\npdf: not frontmatter\n")


def test_set_frontmatter_fields_needs_frontmatter():
    with pytest.raises(ValueError):
        filing.set_frontmatter_fields("# no frontmatter\n", {"pdf": "x"})


def test_build_note_quotes_awkward_titles_and_adds_fields():
    item = {**ITEM, "title": 'The "quoted" \\ title: yes'}
    fm = read_frontmatter(build_note(item, alexandria_id="01ARYZ6S41TSV4RRFFQ69G5FAV",
                                     pdf='A "b".pdf'))
    assert fm["title"] == 'The "quoted" \\ title: yes'
    assert fm["alexandria_id"] == "01ARYZ6S41TSV4RRFFQ69G5FAV"
    assert fm["pdf"] == 'A "b".pdf'
    assert fm["Reading Status"] == "🟥 Not Read"
    assert "zotero_key" not in fm


# --- filing ------------------------------------------------------------------

def test_new_paper_gets_pdf_moved_and_a_not_read_note(env):
    filer, pdf, out, notes, con = env
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "imported"
    assert not pdf.exists() and (out / f"{TITLE}.pdf").exists()
    fm = read_frontmatter((notes / f"{TITLE}.md").read_text())
    assert fm["pdf"] == f"{TITLE}.pdf"
    assert db.is_alexandria_id(fm["alexandria_id"]) and fm["alexandria_id"] == r["alexandria_id"]
    assert fm["Reading Status"] == "🟥 Not Read"
    assert events(con) == [("imported", "done", r["alexandria_id"])]


def test_existing_note_with_same_doi_is_linked_not_duplicated(env):
    filer, pdf, out, notes, con = env
    original = ("---\ntitle: Whatever the LLM called it\nFileType: 📜 Paper\n"
                "doi: 10.1/abc\nReading Status: 🟪 To Read\n---\n# My notes\nkeep me\n")
    note = notes / "LLM note.md"
    note.write_text(original)
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "linked"
    assert sorted(p.name for p in notes.iterdir()) == ["LLM note.md"]
    text = note.read_text()
    assert text.endswith("---\n# My notes\nkeep me\n")
    fm = read_frontmatter(text)
    assert fm["Reading Status"] == "🟪 To Read"          # status untouched
    assert fm["pdf"] == f"{TITLE}.pdf" and db.is_alexandria_id(fm["alexandria_id"])


def test_existing_alexandria_id_is_kept(env):
    filer, pdf, out, notes, con = env
    aid = db.new_alexandria_id()
    (notes / "n.md").write_text(f'---\ntitle: t\ndoi: 10.1/abc\nFileType: 📜 Paper\n'
                                f'alexandria_id: "{aid}"\n---\n')
    assert filer.file(str(pdf), ITEM, log=quiet)["alexandria_id"] == aid


def test_all_notes_of_the_paper_get_the_earliest_id(env):
    filer, pdf, out, notes, con = env
    early = db.new_alexandria_id(ms=1_600_000_000_000)
    late = db.new_alexandria_id()
    (notes / "a.md").write_text(f'---\ntitle: t\ndoi: 10.1/abc\nFileType: 📜 Paper\n'
                                f'alexandria_id: "{late}"\n---\n')
    (notes / "b.md").write_text(f'---\ntitle: t\ndoi: 10.1/ABC\nFileType: 📜 Paper\n'
                                f'alexandria_id: "{early}"\n---\n')
    (notes / "c.md").write_text('---\ntitle: t\ndoi: 10.1/abc\nFileType: 📜 Paper\n---\n# keep\n')
    (notes / "other.md").write_text('---\ntitle: t\ndoi: 10.1/zzz\nFileType: 📜 Paper\n---\n')
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "linked" and r["alexandria_id"] == early
    ids = {n: read_frontmatter((notes / n).read_text()).get("alexandria_id")
           for n in ("a.md", "b.md", "c.md", "other.md")}
    assert ids == {"a.md": early, "b.md": early, "c.md": early, "other.md": None}
    assert (notes / "c.md").read_text().endswith("---\n# keep\n")


def test_title_match_links_a_note_without_doi(env):
    filer, pdf, out, notes, con = env
    (notes / "x.md").write_text(f'---\ntitle: "{TITLE}"\nFileType: 📜 Paper\n---\n')
    assert filer.file(str(pdf), ITEM, log=quiet)["status"] == "linked"


def test_same_title_different_doi_gets_its_own_note(env):
    filer, pdf, out, notes, con = env
    (notes / f"{TITLE}.md").write_text(
        f'---\ntitle: "{TITLE}"\ndoi: 10.1/preprint\nFileType: 📜 Paper\n---\n')
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "imported" and r["note"].endswith(f"{TITLE} (2).md")


def test_identical_pdf_already_filed_is_skipped(env):
    filer, pdf, out, notes, con = env
    (out / "Some other name.pdf").write_bytes(pdf.read_bytes())
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "duplicate" and pdf.exists()
    assert list(notes.iterdir()) == [] and events(con) == []


def test_note_that_already_has_its_pdf_is_skipped(env):
    filer, pdf, out, notes, con = env
    (out / "Filed.pdf").write_bytes(b"%PDF a different version")
    (notes / "n.md").write_text('---\ntitle: t\ndoi: 10.1/abc\nFileType: 📜 Paper\n'
                                'pdf: "Filed.pdf"\n---\n')
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "duplicate" and pdf.exists()


def test_pdf_name_collision_gets_numbered(env):
    filer, pdf, out, notes, con = env
    (out / f"{TITLE}.pdf").write_bytes(b"%PDF something else")
    r = filer.file(str(pdf), {**ITEM, "DOI": "10.1/other"}, log=quiet)
    assert r["moved_to"].endswith(f"{TITLE} (2).pdf")


def test_dry_run_changes_nothing(env):
    filer, pdf, out, notes, con = env
    r = filer.file(str(pdf), ITEM, dry_run=True, log=quiet)
    assert r["status"] == "imported" and r["dry_run"]
    assert pdf.exists() and list(out.iterdir()) == [] and list(notes.iterdir()) == []
    assert events(con) == []


def test_dry_run_preview_matches_a_real_run(env):
    filer, pdf, out, notes, con = env
    copy = pdf.parent / "download (1).pdf"
    copy.write_bytes(pdf.read_bytes())
    rescan = pdf.parent / "rescan.pdf"
    rescan.write_bytes(b"%PDF a different scan of it")
    got = [filer.file(str(p), ITEM, dry_run=True, log=quiet)["status"]
           for p in (pdf, copy, rescan)]
    assert got == ["imported", "duplicate", "duplicate"]
    assert list(out.iterdir()) == [] and list(notes.iterdir()) == []


def test_second_import_in_same_run_sees_the_first_note(env):
    filer, pdf, out, notes, con = env
    filer.file(str(pdf), ITEM, log=quiet)
    again = pdf.parent / "again.pdf"
    again.write_bytes(b"%PDF a different scan of it")
    assert filer.file(str(again), ITEM, log=quiet)["status"] == "duplicate"


def test_note_write_failure_is_partial_and_recorded(env, monkeypatch):
    filer, pdf, out, notes, con = env
    monkeypatch.setattr(filing, "build_note", lambda *a, **k: 1 / 0)
    with pytest.raises(ZeroDivisionError):
        filer.file(str(pdf), ITEM, log=quiet)
    # an unexpected error leaves a pending event behind for doctor to report
    assert [e[1] for e in events(con)] == ["pending"]


def test_unwritable_note_reports_partial(env, monkeypatch):
    filer, pdf, out, notes, con = env

    def boom(*a, **k):
        raise OSError("disk full")
    monkeypatch.setattr(filing.Path, "write_text", boom)
    r = filer.file(str(pdf), ITEM, log=quiet)
    assert r["status"] == "partial" and (out / f"{TITLE}.pdf").exists()
    state, detail = con.execute("SELECT state, detail FROM events").fetchone()
    assert state == "failed" and "disk full" in json.loads(detail)["error"]


def test_ledger_rebuild_links_the_filed_paper(env):
    filer, pdf, out, notes, con = env
    filer.file(str(pdf), ITEM, log=quiet)
    db.rebuild(con, db.ZoteroData([], [], {}), out, notes, log=quiet)
    (matched,) = con.execute("SELECT matched_by FROM files").fetchone()
    assert matched == "pdf-field"


def test_pdf_filename_drops_markup_and_line_breaks():
    title = "Using\n   <i>Drosophila</i>\n amyloid models: a <sub>2</sub> review?"
    assert filing.pdf_filename(title, "x.pdf") == "Using Drosophila amyloid models a 2 review.pdf"
    assert filing.pdf_filename("", "fallback.pdf") == "fallback.pdf"
