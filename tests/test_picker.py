"""Tests for the Papers picker: logic (picker.py) and the Textual screen,
driven headless through Textual's test pilot. Offline."""

import asyncio
import hashlib

import pytest

from alexandria import db, picker
from alexandria.db import ZoteroData, read_frontmatter


def md5(b):
    return hashlib.md5(b).hexdigest()


A = "Alpha paper on circadian dead zones"
B = "Beta paper on mushroom body development"
C = "Gamma paper with no PDF anywhere at all"


@pytest.fixture
def ledger(tmp_path):
    pdfs, notes = tmp_path / "Sorted", tmp_path / "V" / "Papers"
    pdfs.mkdir(parents=True)
    notes.mkdir(parents=True)
    # A: in the cloud with a local twin, Not Read -> archive
    (pdfs / f"{A}.pdf").write_bytes(b"%PDF a")
    (notes / f"{A}.md").write_text(
        f'---\ntitle: "{A}"\nFileType: 📜 Paper\nReading Status: 🟥 Not Read\n'
        f"zotero_key: IA\n---\n# Body stays\n")
    # B: local only, two notes that disagree
    (pdfs / f"{B}.pdf").write_bytes(b"%PDF b")
    for i, st in enumerate(("🟥 Not Read", "🟪 To Read")):
        (notes / f"{B} {i}.md").write_text(
            f'---\ntitle: "{B}"\nFileType: 📜 Paper\nReading Status: {st}\n'
            f'doi: "10.1/b"\n---\n')
    # C: note, no PDF -> not listed
    (notes / f"{C}.md").write_text(f'---\ntitle: "{C}"\nFileType: 📜 Paper\n---\n')
    z = ZoteroData(
        [{"key": "IA", "title": A, "DOI": "10.1/a", "itemType": "journalArticle"}],
        [{"key": "AA", "parentItem": "IA", "md5": md5(b"%PDF a"),
          "linkMode": "imported_file", "contentType": "application/pdf"}], {})
    path = tmp_path / "l.db"
    con = db.connect(path)
    db.rebuild(con, z, pdfs, notes, log=lambda *_: None)
    con.close()
    return path, notes


def rows_of(path):
    con = db.connect(path)
    try:
        return {r.title: r for r in picker.load_rows(con)}
    finally:
        con.close()


# --- logic -------------------------------------------------------------------

def test_rows_are_papers_with_a_pdf(ledger):
    rows = rows_of(ledger[0])
    assert sorted(rows) == [A, B]
    a, b = rows[A], rows[B]
    assert a.cells()[:4] == ("🟥 Not Read", "☁", "✓", "↓ archive")
    assert b.status == "🟥 Not Read / 🟪 To Read" and b.plan == "push"


def test_filters(ledger):
    rows = list(rows_of(ledger[0]).values())
    assert [r.title for r in picker.filter_rows(rows, "mushroom")] == [B]
    assert [r.title for r in picker.filter_rows(rows, mode="cloud")] == [A]
    assert [r.title for r in picker.filter_rows(rows, mode="local")] == [B]
    assert {r.title for r in picker.filter_rows(rows, mode="changes")} == {A, B}


def test_set_status_rewrites_every_note_and_keeps_the_rest(ledger):
    path, notes = ledger
    b = rows_of(path)[B]
    changed = picker.set_status(b, "read")
    assert len(changed) == 2
    for p in changed:
        text = p.read_text()
        assert "Reading Status: 🟩 Read\n" in text            # bare, vault style
        assert read_frontmatter(text)["doi"] == "10.1/b"
    assert b.status == "🟩 Read" and b.plan is None             # local only: nothing to do


def test_set_status_flips_the_sync_plan(ledger):
    path, notes = ledger
    a = rows_of(path)[A]
    picker.set_status(a, "to read")
    assert a.plan == "keep"
    assert (notes / f"{A}.md").read_text().endswith("---\n# Body stays\n")


def test_set_status_rejects_unknown_status(ledger):
    with pytest.raises(ValueError):
        picker.set_status(rows_of(ledger[0])[A], "skimmed")


# --- the Textual screen ------------------------------------------------------

def run_screen(path, script):
    from textual.app import App
    from alexandria.tui import PapersScreen

    class Harness(App):
        def on_mount(self):
            self.push_screen(PapersScreen(path))

    async def main():
        app = Harness()
        async with app.run_test(size=(140, 40)) as pilot:
            await pilot.pause()
            await script(app, pilot)

    asyncio.run(main())


def test_screen_lists_papers_and_sets_status_by_key(ledger):
    path, notes = ledger

    async def script(app, pilot):
        screen = app.screen
        table = screen.query_one("#papers")
        assert table.row_count == 2
        await pilot.press("2")                                # first row (Alpha) -> To Read
        await pilot.pause()
        assert "🟪 To Read" in (notes / f"{A}.md").read_text()
        assert "stays" in str(table.get_row_at(0)[3])
        await pilot.press("f")                                 # filter: changes only
        await pilot.pause()
        assert screen.mode == "changes" and table.row_count == 1

    run_screen(path, script)


def test_screen_filter_box(ledger):
    path, _ = ledger

    async def script(app, pilot):
        await pilot.press("slash")
        await pilot.press(*"beta")
        await pilot.press("enter")
        await pilot.pause()
        assert app.screen.query_one("#papers").row_count == 1

    run_screen(path, script)


def test_apply_needs_explicit_yes(ledger, monkeypatch):
    path, _ = ledger
    from alexandria.tui import ConfirmScreen, PapersScreen
    calls = []
    monkeypatch.setattr(PapersScreen, "_sync",
                        lambda self, args, rebuild_after=False: calls.append(args))

    async def script(app, pilot):
        await pilot.press("A")
        await pilot.pause()
        assert isinstance(app.screen, ConfirmScreen)
        await pilot.press("enter")                             # focus starts on Cancel
        await pilot.pause()
        assert calls == []
        await pilot.press("A")
        await pilot.pause()
        await pilot.click("#yes")
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert calls == [["--apply"]]
        await pilot.press("s")                                 # dry run needs no confirm
        await app.workers.wait_for_complete()
        await pilot.pause()
        assert calls == [["--apply"], []]

    run_screen(path, script)
