"""Offline tests for the SQLite ledger (db) and doctor. No network, no Zotero."""

import hashlib

from alexandria import db, doctor
from alexandria.db import FileInfo, NoteInfo, ZoteroData, link


def md5(b: bytes) -> str:
    return hashlib.md5(b).hexdigest()


def item(key, title, doi=None):
    return {"key": key, "title": title, "DOI": doi or "", "itemType": "journalArticle"}


def att(key, parent, md5_=None, mode="imported_file"):
    return {"key": key, "parentItem": parent, "md5": md5_, "linkMode": mode,
            "filename": f"{key}.pdf", "contentType": "application/pdf"}


def finfo(path, data: bytes):
    return FileInfo(path, hashlib.sha256(data).hexdigest(), md5(data), len(data), 1.0)


def note(path, **fm):
    fm.setdefault("FileType", "📜 Paper")
    return NoteInfo(path, fm)


TITLE_A = "Dead zones enable flexible phase organisation"
TITLE_B = "Mechanisms and pathways in molecular biology"


# --- normalisers -------------------------------------------------------------

def test_norm_doi_strips_resolver_and_case():
    assert db.norm_doi("https://doi.org/10.7554/eLife.1") == "10.7554/elife.1"
    assert db.norm_doi("doi: 10.1/X") == "10.1/x"
    assert db.norm_doi("") is None


def test_norm_status_drops_emoji():
    assert db.norm_status("🟪 To Read") == "to read"
    assert db.norm_status("🟩 Read") == "read"
    assert db.norm_status(None) is None


# --- alexandria_id (ULID) ----------------------------------------------------

def test_new_alexandria_id_is_a_valid_ulid():
    ids = {db.new_alexandria_id() for _ in range(500)}
    assert len(ids) == 500
    assert all(len(i) == 26 and db.is_alexandria_id(i) for i in ids)


def test_alexandria_id_encodes_and_sorts_by_time():
    early = db.new_alexandria_id(ms=1_700_000_000_000)
    late = db.new_alexandria_id(ms=1_700_000_000_001)
    assert early < late
    assert db.alexandria_id_time(early).timestamp() == 1_700_000_000.0


def test_known_ulid_vector():
    # Timestamp part of the ULID spec's example: 1469918176385 -> 01ARYZ6S41
    assert db.new_alexandria_id(ms=1469918176385)[:10] == "01ARYZ6S41"


def test_is_alexandria_id_rejects_bad_values():
    for bad in (None, 123, "", "01ARYZ6S41", "8" * 26, "01ARYZ6S41TSV4RRFFQ69G5FAI"):
        assert not db.is_alexandria_id(bad)


def test_doctor_flags_duplicate_and_invalid_ids(tmp_path):
    good = db.new_alexandria_id()
    notes = [note(tmp_path / "a.md", title="Paper one about things", alexandria_id=good),
             note(tmp_path / "b.md", title="Paper two about things", alexandria_id=good),
             note(tmp_path / "c.md", title="Paper three about things", alexandria_id="oops")]
    con = db.connect(tmp_path / "l.db")
    db.write_linked(con, link(ZoteroData([], [], {}), [], notes), {})
    checks = dict(doctor.drift(con, doctor.load_states(con)))
    assert len(checks["alexandria_id shared by different papers (copied note?)"]) == 1
    assert checks["alexandria_id that is not a valid ULID"] == ["c.md  [oops]"]


def test_doctor_wants_one_id_per_paper(tmp_path):
    # Two notes of one paper sharing an ID is fine; differing IDs are flagged.
    early, late = db.new_alexandria_id(ms=1_600_000_000_000), db.new_alexandria_id()
    shared = [note(tmp_path / "a1.md", title=TITLE_A, doi="10.1/a", alexandria_id=early),
              note(tmp_path / "a2.md", title=TITLE_A, doi="10.1/a", alexandria_id=early),
              note(tmp_path / "b1.md", title=TITLE_B, doi="10.1/b", alexandria_id=early),
              note(tmp_path / "b2.md", title=TITLE_B, doi="10.1/b", alexandria_id=late)]
    con = db.connect(tmp_path / "l.db")
    db.write_linked(con, link(ZoteroData([], [], {}), [], shared), {})
    checks = dict(doctor.drift(con, doctor.load_states(con)))
    # early is on A's notes and on one of B's: shared across two papers
    assert len(checks["alexandria_id shared by different papers (copied note?)"]) == 1
    assert checks["Notes for one paper have different alexandria_ids"] == [f"{TITLE_B}  (2 IDs)"]


# --- link --------------------------------------------------------------------

def test_items_with_same_doi_are_one_paper(tmp_path):
    z = ZoteroData([item("K1", TITLE_A, "10.1/a"), item("K2", TITLE_A, "10.1/A")], [], {})
    linked = link(z, [], [])
    assert len(linked.papers) == 1
    assert {i["paper_id"] for i in linked.items} == {1}


def test_file_links_by_md5_even_when_renamed(tmp_path):
    data = b"%PDF a"
    z = ZoteroData([item("K1", TITLE_A, "10.1/a")], [att("A1", "K1", md5(data))], {"A1": 3})
    linked = link(z, [finfo(tmp_path / "whatever.pdf", data)], [])
    f = linked.files[0]
    assert (f["paper_id"], f["matched_by"]) == (1, "md5")
    assert linked.attachments[0]["annotation_count"] == 3


def test_file_links_by_title_when_bytes_differ(tmp_path):
    z = ZoteroData([item("K1", TITLE_A)], [], {})
    linked = link(z, [finfo(tmp_path / f"{TITLE_A} (2).pdf", b"x")], [])
    assert (linked.files[0]["paper_id"], linked.files[0]["matched_by"]) == (1, "title")


def test_generic_title_never_matches_a_file(tmp_path):
    title = "Proceedings of the National Academy of Sciences"
    z = ZoteroData([item("K1", title)], [], {})
    linked = link(z, [finfo(tmp_path / f"{title}.pdf", b"x")], [])
    assert linked.files[0]["paper_id"] is None


def test_ambiguous_title_does_not_match(tmp_path):
    z = ZoteroData([item("K1", TITLE_A, "10.1/a"), item("K2", TITLE_A, "10.1/b")], [], {})
    linked = link(z, [finfo(tmp_path / f"{TITLE_A}.pdf", b"x")], [])
    assert linked.files[0]["paper_id"] is None


def test_note_links_by_zotero_key_then_doi_then_new(tmp_path):
    z = ZoteroData([item("K1", TITLE_A, "10.1/a"), item("K2", TITLE_B, "10.1/b")], [], {})
    notes = [note(tmp_path / "1.md", title="x", zotero_key="K1"),
             note(tmp_path / "2.md", title="y", doi="10.1/B"),
             note(tmp_path / "3.md", title="An LLM literature note", doi="10.9/z")]
    linked = link(z, [], notes)
    got = [(n["paper_id"], n["matched_by"]) for n in linked.notes]
    assert got == [(1, "zotero_key"), (2, "doi"), (3, "new")]
    assert linked.papers[2]["doi"] == "10.9/z"


def test_note_with_dead_zotero_key_falls_back_to_doi(tmp_path):
    z = ZoteroData([item("K2", TITLE_A, "10.1/a")], [], {})
    linked = link(z, [], [note(tmp_path / "n.md", zotero_key="GONE", doi="10.1/a")])
    assert (linked.notes[0]["paper_id"], linked.notes[0]["matched_by"]) == (1, "doi")
    assert linked.notes[0]["zotero_key"] == "GONE"


def test_note_pdf_field_links_a_file_with_no_zotero_item(tmp_path):
    f = finfo(tmp_path / "Some Paper.pdf", b"x")
    linked = link(ZoteroData([], [], {}), [f],
                  [note(tmp_path / "n.md", title="Totally different", pdf="Some Paper.pdf")],
                  pdf_root=tmp_path)
    assert linked.files[0]["paper_id"] == linked.notes[0]["paper_id"] == 1
    assert linked.files[0]["matched_by"] == "pdf-field"


# --- rebuild + DB ------------------------------------------------------------

def make_sources(tmp_path):
    pdfs, notes = tmp_path / "Sorted-Papers", tmp_path / "Vault" / "Papers"
    pdfs.mkdir(parents=True)
    notes.mkdir(parents=True)
    (pdfs / f"{TITLE_A}.pdf").write_bytes(b"%PDF A")
    (notes / f"{TITLE_A}.md").write_text(
        f'---\ntitle: "{TITLE_A}"\nFileType: 📜 Paper\n'
        f"Reading Status: 🟥 Not Read\nzotero_key: K1\n---\n# body\n")
    (notes / "MOC.md").write_text("---\nFileType: 🗺️ MOC\n---\n")
    z = ZoteroData([item("K1", TITLE_A, "10.1/a")],
                   [att("A1", "K1", md5(b"%PDF A"))], {})
    return z, pdfs, notes


def test_rebuild_writes_ledger_and_keeps_events(tmp_path):
    z, pdfs, notes = make_sources(tmp_path)
    con = db.connect(tmp_path / "l.db")
    info = db.rebuild(con, z, pdfs, notes, exported={"K1"}, log=lambda *_: None)
    assert (info["papers"], info["files"], info["notes"]) == (1, 1, 1)
    assert con.execute("SELECT exported FROM zotero_items").fetchone()[0] == 1
    db.rebuild(con, z, pdfs, notes, log=lambda *_: None)
    assert con.execute("SELECT count(*) FROM papers").fetchone()[0] == 1
    assert con.execute(
        "SELECT count(*) FROM events WHERE action='rebuilt'").fetchone()[0] == 2


def test_rebuild_reuses_hashes_of_unchanged_files(tmp_path, monkeypatch):
    z, pdfs, notes = make_sources(tmp_path)
    con = db.connect(tmp_path / "l.db")
    db.rebuild(con, z, pdfs, notes, log=lambda *_: None)
    calls = []
    monkeypatch.setattr(db, "hash_file", lambda p: calls.append(p) or ("s", "m"))
    db.rebuild(con, z, pdfs, notes, log=lambda *_: None)
    assert calls == []
    db.rebuild(con, z, pdfs, notes, use_cache=False, log=lambda *_: None)
    assert len(calls) == 1


# --- doctor ------------------------------------------------------------------

def state(statuses=(), notes=1, local=None, cloud=()):
    s = doctor.PaperState(1, "t", None, set(statuses), ["n.md"] * notes)
    s.local_md5 = local or {}
    s.cloud = list(cloud)
    return s


def test_classify_follows_the_agreed_rules():
    c = doctor.classify
    assert c(state(["to read"], local={"m": 10})) == "push"
    assert c(state(["reading"])) is None                         # no PDF anywhere
    assert c(state(["to read"], cloud=[("A", None, 0)])) == "push_blocked"
    assert c(state(["to read"], cloud=[("A", "m", 0)])) == "keep"
    assert c(state(["not read"], local={"m": 10}, cloud=[("A", "m", 0)])) == "archive"
    assert c(state(["read"], cloud=[("A", "m", 0)])) == "archive_needs_copy"
    assert c(state(["read"], local={"m": 1}, cloud=[("A", "m", 2)])) == "archive_annotated"
    assert c(state(["to read"], local={"m": 1}, cloud=[("A", "m", 2)])) == "keep"
    assert c(state(notes=0, local={"m": 1}, cloud=[("A", "m", 0)])) == "no_note_archive"
    assert c(state(notes=0, cloud=[("A", "m", 0)])) == "no_note_needs_copy"
    assert c(state(notes=0, local={"m": 1}, cloud=[("A", "m", 5)])) == "no_note_annotated"
    assert c(state(notes=0, local={"m": 1})) is None             # phase 2's job


def test_any_active_note_keeps_paper_in_cloud():
    s = state(["read", "to read"], local={"m": 1}, cloud=[("A", "m", 0)])
    assert doctor.classify(s) == "keep"


def test_doctor_report_end_to_end(tmp_path, capsys):
    z, pdfs, notes = make_sources(tmp_path)
    con = db.connect(tmp_path / "l.db")
    db.rebuild(con, z, pdfs, notes, log=lambda *_: None)
    counts = doctor.report(con)
    assert counts["plan"] == {"archive": 1}
    assert all(n == 0 for n in counts["drift"].values())
    assert "Archive: remove cloud copy" in capsys.readouterr().out


def test_extra_copy_with_same_bytes_joins_the_paper(tmp_path):
    # Once the cloud attachment is archived, only the note's pdf: links the
    # file; a byte-identical "(2)" copy must still belong to the same paper.
    one = finfo(tmp_path / "Real name.pdf", b"%PDF same")
    two = finfo(tmp_path / "Something else (2).pdf", b"%PDF same")
    linked = link(ZoteroData([], [], {}), [one, two],
                  [note(tmp_path / "n.md", title="A paper title here", pdf="Real name.pdf")],
                  pdf_root=tmp_path)
    assert [f["matched_by"] for f in linked.files] == ["pdf-field", "same-bytes"]
    assert {f["paper_id"] for f in linked.files} == {1}
