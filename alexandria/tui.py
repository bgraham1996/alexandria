"""Interactive terminal UI for Alexandria (Textual).

A small dashboard: shows the resolved configuration, lets you run the import /
export / library stages with a click, and streams their output into a log
pane. Launch with ``alexandria tui``.

``p`` opens the **Papers** screen (storage-tiering phase 4): every paper with a
PDF, its reading status, whether it is in the Zotero cloud and what ``sync``
would do. Number keys set the reading status in the paper's notes; ``s`` runs a
``sync`` dry run and ``A`` applies it after a confirmation.
"""

import io
import sys
from pathlib import Path

try:
    from textual.app import App, ComposeResult
    from textual.binding import Binding
    from textual.containers import Horizontal, Vertical
    from textual.screen import ModalScreen, Screen
    from textual.widgets import (Button, Checkbox, DataTable, Footer, Header, Input,
                                 RichLog, Static)
except ImportError:  # pragma: no cover
    App = None


from alexandria import config as cfg


def _gather_status() -> dict:
    """Collect a snapshot of the current configuration for display."""
    cfg.load_env()
    settings = cfg.load_settings()
    imp = settings.get("import", {})
    obs = settings.get("obsidian", {})
    exp = settings.get("export", {})

    import os
    source = cfg.expand(imp.get("source_dir"))
    pdf_count = None
    if source and Path(source).is_dir():
        pdf_count = len(list(Path(source).glob("*.pdf")))

    return {
        "config_home": str(cfg.CONFIG_HOME),
        "keys_set": bool(os.environ.get("ZOTERO_LIBRARY_ID")
                         and os.environ.get("ZOTERO_API_KEY")),
        "source": source or "(unset)",
        "pdf_count": pdf_count,
        "output": cfg.expand(imp.get("output_dir")) or "(unset)",
        "vault": cfg.expand(obs.get("vault_path")) or "(unset)",
        "notes": obs.get("notes_folder", "Papers"),
        "import_tag": imp.get("tag", "obs"),
        "export_tag": exp.get("tag", "obs"),
        "threshold": imp.get("threshold", 45),
    }


def _status_markup(s: dict) -> str:
    keys = "[green]set[/]" if s["keys_set"] else "[red]NOT set[/] (edit .env)"
    pdfs = "" if s["pdf_count"] is None else f"  [cyan]{s['pdf_count']} PDF(s)[/]"
    return (
        f"[b]Config home[/]  {s['config_home']}\n"
        f"[b]Zotero keys[/]  {keys}\n"
        f"[b]Source[/]       {s['source']}{pdfs}\n"
        f"[b]Output[/]       {s['output']}\n"
        f"[b]Vault[/]        {s['vault']}  →  {s['notes']}/\n"
        f"[b]Tags[/]         import=[yellow]{s['import_tag']}[/] "
        f"export=[yellow]{s['export_tag']}[/]   "
        f"[b]Threshold[/] {s['threshold']}"
    )


if App is not None:

    class _LogWriter(io.TextIOBase):
        """File-like object that streams written text into a RichLog widget."""

        def __init__(self, app, log):
            self._app = app
            self._log = log
            self._buf = ""

        def write(self, text):
            self._buf += text
            while "\n" in self._buf:
                line, self._buf = self._buf.split("\n", 1)
                self._app.call_from_thread(self._log.write, line)
            return len(text)

        def flush(self):
            if self._buf:
                self._app.call_from_thread(self._log.write, self._buf)
                self._buf = ""

    def _run_captured(app, log, fn) -> None:
        """Run ``fn`` (in a worker thread) with stdout/stderr streamed to ``log``."""
        writer = _LogWriter(app, log)
        old_out, old_err = sys.stdout, sys.stderr
        sys.stdout = sys.stderr = writer
        try:
            fn()
        except SystemExit as e:
            if e.code not in (None, 0):
                print(f"[exit {e.code}]")
        except Exception as e:  # noqa: BLE001
            print(f"[error] {e!r}")
        finally:
            writer.flush()
            sys.stdout, sys.stderr = old_out, old_err

    class ConfirmScreen(ModalScreen[bool]):
        """Yes/No dialog. Dismisses with True only on an explicit Yes."""

        CSS = """
        ConfirmScreen { align: center middle; }
        #dialog { width: 72; height: auto; padding: 1 2; border: thick $error;
                  background: $surface; }
        #dialog Horizontal { height: auto; margin-top: 1; }
        #dialog Button { margin-right: 2; }
        """
        BINDINGS = [("escape", "no", "Cancel")]

        def __init__(self, message: str):
            super().__init__()
            self.message = message

        def compose(self) -> ComposeResult:
            with Vertical(id="dialog"):
                yield Static(self.message)
                with Horizontal():
                    yield Button("Cancel", id="no", variant="primary")
                    yield Button("Yes, apply", id="yes", variant="error")

        def on_mount(self) -> None:
            self.query_one("#no", Button).focus()       # the safe default

        def on_button_pressed(self, event: "Button.Pressed") -> None:
            self.dismiss(event.button.id == "yes")

        def action_no(self) -> None:
            self.dismiss(False)

    class PapersScreen(Screen):
        """Browse papers with a PDF, change reading status, run sync."""

        CSS = """
        #summary { padding: 0 1; height: auto; color: $text-muted; }
        #filter { margin: 0 1; }
        #papers { height: 1fr; margin: 0 1; }
        #plog { height: 12; border: round $secondary; margin: 0 1; }
        """
        BINDINGS = [
            Binding("1", "status('not read')", "Not Read"),
            Binding("2", "status('to read')", "To Read"),
            Binding("3", "status('reading')", "Reading"),
            Binding("4", "status('read')", "Read"),
            Binding("5", "status('note read')", "Note Read", show=False),
            Binding("f", "cycle_filter", "Filter"),
            Binding("slash", "focus_filter", "Search"),
            Binding("s", "sync(False)", "Sync (dry run)"),
            Binding("A", "sync(True)", "Apply sync"),
            Binding("R", "rebuild", "Rebuild ledger"),
            Binding("escape", "back", "Back"),
        ]

        def __init__(self, db_path=None):
            super().__init__()
            from alexandria import db as ledger
            self.db_path = Path(db_path or ledger.DB_FILE)
            self.rows = []
            self.mode = "all"
            self.busy = False

        def compose(self) -> ComposeResult:
            yield Header()
            yield Static(id="summary")
            yield Input(placeholder="Filter by title words (Enter to return to the list)",
                        id="filter")
            yield DataTable(id="papers", cursor_type="row", zebra_stripes=True)
            yield RichLog(id="plog", markup=False, wrap=True)
            yield Footer()

        def on_mount(self) -> None:
            table = self.query_one("#papers", DataTable)
            table.add_columns("Status", "Cloud", "Local", "Sync would", "Title")
            self.load()
            table.focus()

        # -- data -------------------------------------------------------------

        def load(self) -> None:
            from alexandria import db as ledger
            from alexandria import picker
            if not self.db_path.exists():
                self.rows = []
                self.query_one("#summary", Static).update(
                    "No ledger yet. Press R to build it (reads Zotero, about a minute).")
                self.render_table()
                return
            con = ledger.connect(self.db_path)
            try:
                self.rows = picker.load_rows(con)
                built = con.execute(
                    "SELECT value FROM meta WHERE key='last_rebuild'").fetchone()
            finally:
                con.close()
            self.built = built[0] if built else "never"
            self.render_table()

        def visible(self):
            from alexandria import picker
            text = self.query_one("#filter", Input).value
            return picker.filter_rows(self.rows, text, self.mode)

        def render_table(self) -> None:
            from alexandria import picker
            table = self.query_one("#papers", DataTable)
            keep = self.current_key()
            table.clear()
            shown = self.visible()
            for r in shown:
                table.add_row(*r.cells(), key=r.key)
            if keep is not None:
                for i, r in enumerate(shown):
                    if r.key == keep:
                        table.move_cursor(row=i)
                        break
            if self.rows:
                self.query_one("#summary", Static).update(
                    f"{picker.summary(self.rows)}   ·   filter: {self.mode} "
                    f"({len(shown)} shown)   ·   ledger built {getattr(self, 'built', '?')}")

        def current_key(self):
            table = self.query_one("#papers", DataTable)
            if not table.row_count:
                return None
            try:
                return table.coordinate_to_cell_key(table.cursor_coordinate).row_key.value
            except Exception:  # noqa: BLE001
                return None

        def current_row(self):
            key = self.current_key()
            return next((r for r in self.rows if r.key == key), None)

        # -- actions ----------------------------------------------------------

        def action_status(self, status: str) -> None:
            from alexandria import picker
            row = self.current_row()
            log = self.query_one("#plog", RichLog)
            if row is None:
                return
            try:
                changed = picker.set_status(row, status)
            except (ValueError, OSError) as e:
                log.write(f"Not changed: {e}")
                return
            log.write(f"{picker.STATUS_LABELS[status]} ← {row.title[:70]}"
                      f"  ({len(changed)} note(s) updated)")
            self.render_table()

        def action_cycle_filter(self) -> None:
            from alexandria import picker
            self.mode = picker.FILTERS[(picker.FILTERS.index(self.mode) + 1)
                                       % len(picker.FILTERS)]
            self.render_table()

        def action_focus_filter(self) -> None:
            self.query_one("#filter", Input).focus()

        def on_input_changed(self, event: "Input.Changed") -> None:
            self.render_table()

        def on_input_submitted(self, event: "Input.Submitted") -> None:
            self.query_one("#papers", DataTable).focus()

        def action_back(self) -> None:
            if self.focused is self.query_one("#filter", Input):
                self.query_one("#papers", DataTable).focus()
            else:
                self.app.pop_screen()

        def action_rebuild(self) -> None:
            from alexandria import db as ledger
            self.run_job("db rebuild", lambda: ledger.run_rebuild(self.db_path))

        def action_sync(self, apply: bool) -> None:
            from alexandria import picker
            if not apply:
                self.run_job("sync (dry run)", lambda: self._sync([]))
                return
            changes = [r.plan for r in self.rows]
            archive = sum(1 for p in changes if p in picker.CHANGE_KINDS - {"push"})
            push = changes.count("push")
            msg = (f"Apply sync?\n\nFrom the current ledger: archive {archive} paper(s) "
                   f"(their cloud PDFs are DELETED from Zotero, or moved to its trash "
                   f"once their highlights are exported; the items and local copies "
                   f"stay) and push {push}.\n\nsync rebuilds the ledger first "
                   f"and re-checks every safety gate live, so the real numbers may "
                   f"differ. Run a dry run (s) first if you have not.")

            def confirmed(yes: bool) -> None:
                if yes:
                    self.run_job("sync --apply", lambda: self._sync(["--apply"], rebuild_after=True))
                else:
                    self.query_one("#plog", RichLog).write("Apply cancelled.")

            self.app.push_screen(ConfirmScreen(msg), confirmed)

        def _sync(self, args, rebuild_after: bool = False) -> None:
            from alexandria import db as ledger
            from alexandria import sync
            from alexandria.cli import _run
            _run(sync.main, ["--db", str(self.db_path)] + args)
            if rebuild_after:
                print("\nRefreshing the ledger after the changes ...")
                ledger.run_rebuild(self.db_path)

        def run_job(self, label: str, fn) -> None:
            log = self.query_one("#plog", RichLog)
            if self.busy:
                log.write("Busy: wait for the current job to finish.")
                return
            self.busy = True
            log.write(f"\n$ alexandria {label}")

            def work():
                _run_captured(self.app, log, fn)
                self.app.call_from_thread(self._job_done, label)

            self.run_worker(work, thread=True, exclusive=True, name=label)

        def _job_done(self, label: str) -> None:
            self.busy = False
            self.query_one("#plog", RichLog).write(f"✓ {label} finished")
            self.load()

    class AlexandriaApp(App):
        TITLE = "Alexandria"
        SUB_TITLE = "Zotero ↔ Obsidian paper pipeline"
        CSS = """
        #status { padding: 1 2; border: round $primary; height: auto; margin: 1 1 0 1; }
        #controls { height: auto; padding: 0 1; }
        #controls Button { margin: 1 1 0 0; }
        #dry { margin: 1 1 0 1; }
        RichLog { border: round $secondary; margin: 1; }
        """
        BINDINGS = [
            ("i", "run('import')", "Import"),
            ("e", "run('export')", "Export"),
            ("l", "run('library')", "Library"),
            ("p", "papers", "Papers"),
            ("r", "refresh_status", "Refresh"),
            ("q", "quit", "Quit"),
        ]

        def compose(self) -> ComposeResult:
            yield Header(show_clock=True)
            yield Static(id="status")
            with Horizontal(id="controls"):
                yield Button("Import", id="import", variant="primary")
                yield Button("Export", id="export", variant="primary")
                yield Button("Library", id="library", variant="success")
                yield Button("Backfill (dry-run)", id="backfill")
                yield Button("Papers", id="papers", variant="warning")
                yield Button("Refresh", id="refresh")
            yield Checkbox("Dry run", id="dry")
            yield RichLog(id="log", highlight=True, markup=False, wrap=True)
            yield Footer()

        def on_mount(self) -> None:
            self.refresh_status()
            self.query_one("#log", RichLog).write("Ready. Pick a stage above.")

        def refresh_status(self) -> None:
            self.action_refresh_status()

        def action_refresh_status(self) -> None:
            try:
                s = _gather_status()
                self.query_one("#status", Static).update(_status_markup(s))
            except Exception as e:  # noqa: BLE001
                self.query_one("#status", Static).update(f"[red]Config error: {e}[/]")

        def on_button_pressed(self, event: "Button.Pressed") -> None:
            bid = event.button.id
            if bid == "papers":
                self.action_papers()
            elif bid == "refresh":
                self.action_refresh_status()
                self.query_one("#log", RichLog).write("— status refreshed —")
            elif bid in ("import", "export", "library", "backfill"):
                self.action_run(bid)

        def action_papers(self) -> None:
            self.push_screen(PapersScreen())

        def action_run(self, stage: str) -> None:
            dry = self.query_one("#dry", Checkbox).value
            log = self.query_one("#log", RichLog)
            self._set_buttons(disabled=True)
            label = stage + (" (dry-run)" if dry and stage != "backfill" else "")
            log.write(f"\n$ alexandria {label}\n{'=' * 40}")
            self.run_worker(
                lambda: self._run_stage(stage, dry),
                thread=True,
                exclusive=True,
                name=stage,
            )

        def _run_stage(self, stage: str, dry: bool) -> None:
            """Runs in a worker thread: redirect stdout and invoke the stage."""
            from alexandria.cli import _run

            log = self.query_one("#log", RichLog)
            writer = _LogWriter(self, log)
            old_out, old_err = sys.stdout, sys.stderr
            sys.stdout = sys.stderr = writer
            try:
                if stage == "import":
                    from alexandria import importer
                    _run(importer.main, ["--dry-run"] if dry else [])
                elif stage == "export":
                    from alexandria import exporter
                    _run(exporter.main, ["--dry-run"] if dry else [])
                elif stage == "library":
                    from alexandria import importer, exporter
                    extra = ["--dry-run"] if dry else []
                    print("=== Import ===")
                    _run(importer.main, list(extra))
                    print("\n=== Export ===")
                    _run(exporter.main, list(extra))
                elif stage == "backfill":
                    from alexandria import backfill
                    _run(backfill.main, [])  # dry-run only from the TUI
            except Exception as e:  # noqa: BLE001
                print(f"[error] {e}")
            finally:
                writer.flush()
                sys.stdout, sys.stderr = old_out, old_err
                self.call_from_thread(self._stage_done, stage)

        def _stage_done(self, stage: str) -> None:
            self.query_one("#log", RichLog).write(f"{'=' * 40}\n✓ {stage} finished")
            self._set_buttons(disabled=False)
            self.action_refresh_status()

        def _set_buttons(self, disabled: bool) -> None:
            for bid in ("import", "export", "library", "backfill"):
                self.query_one(f"#{bid}", Button).disabled = disabled


def run() -> int:
    """Launch the TUI. Returns a process exit code."""
    if App is None:
        print("The TUI needs Textual. Run `uv sync` (or `uv tool install` the "
              "project) to install it.", file=sys.stderr)
        return 1
    cfg.ensure_config()
    AlexandriaApp().run()
    return 0


if __name__ == "__main__":
    sys.exit(run())
