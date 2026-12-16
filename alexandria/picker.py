"""Paper picker logic behind the TUI's Papers screen (storage-tiering phase 4).

Kept free of Textual so it can be tested directly. It lists the papers that
have a PDF somewhere (Sorted-Papers or the Zotero cloud), shows what ``sync``
would do to each, and changes a paper's reading status by rewriting the
``Reading Status`` line of each of its notes. Obsidian stays the source of
truth; the in-memory row is updated so the table reflects the change at once,
and ``sync`` rebuilds the ledger before acting.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from alexandria import db as ledger
from alexandria import doctor
from alexandria.filing import set_frontmatter_fields

# The vault's vocabulary (Infrastructure/Vault Structure.md), keyed by the
# normalised form the ledger uses.
STATUS_LABELS = {
    ledger.STATUS_NOT_READ: "🟥 Not Read",
    ledger.STATUS_TO_READ: "🟪 To Read",
    ledger.STATUS_READING: "🟨 Reading",
    ledger.STATUS_READ: "🟩 Read",
    ledger.STATUS_NOTE_READ: "Note Read",
}

# Short labels for the sync-plan column.
PLAN_SHORT = {
    "push": "↑ push",
    "push_blocked": "! no PDF to push",
    "keep": "☁ stays",
    "archive": "↓ archive",
    "archive_needs_copy": "↓ copy+archive",
    "keep_annotated": "✎ stays (annotated)",
    "no_note_archive": "↓ note+archive",
    "no_note_needs_copy": "↓ copy+note+archive",
    "no_note_annotated": "✎ stays (no note)",
    None: "",
}

FILTERS = ("all", "changes", "cloud", "local")
CHANGE_KINDS = {"push", "archive", "archive_needs_copy", "no_note_archive",
                "no_note_needs_copy"}


@dataclass
class Row:
    state: doctor.PaperState

    @property
    def key(self) -> str:
        return str(self.state.id)

    @property
    def title(self) -> str:
        return self.state.title

    @property
    def status(self) -> str:
        """Display status. Several notes that disagree are all shown."""
        if not self.state.note_paths:
            return "(no note)"
        if not self.state.statuses:
            return "(none)"
        order = list(STATUS_LABELS)
        return " / ".join(STATUS_LABELS.get(s, s) for s in
                          sorted(self.state.statuses,
                                 key=lambda s: order.index(s) if s in order else 99))

    @property
    def in_cloud(self) -> bool:
        return bool(self.state.stored)

    @property
    def local(self) -> bool:
        return bool(self.state.local_md5)

    @property
    def plan(self) -> str | None:
        return doctor.classify(self.state)

    def cells(self) -> tuple[str, str, str, str, str]:
        cloud = "☁" if self.in_cloud else ""
        if self.state.annotations:
            cloud += f" ✎{self.state.annotations}"
        return (self.status, cloud, "✓" if self.local else "",
                PLAN_SHORT.get(self.plan, self.plan or ""), self.title)


def load_rows(con) -> list[Row]:
    """Papers with a PDF in Sorted-Papers or in the cloud, sorted by title."""
    states = doctor.load_states(con)
    rows = [Row(s) for s in states.values() if s.local_md5 or s.stored]
    return sorted(rows, key=lambda r: r.title.lower())


def filter_rows(rows: list[Row], text: str = "", mode: str = "all") -> list[Row]:
    words = text.lower().split()
    out = []
    for r in rows:
        if words and not all(w in r.title.lower() for w in words):
            continue
        if mode == "changes" and r.plan not in CHANGE_KINDS:
            continue
        if mode == "cloud" and not r.in_cloud:
            continue
        if mode == "local" and r.in_cloud:
            continue
        out.append(r)
    return out


def set_status(row: Row, status: str) -> list[Path]:
    """Write ``status`` (a key of STATUS_LABELS) into every note of the paper.

    Returns the notes changed. Raises ValueError for a paper with no note
    (``sync`` writes notes for those when it archives them).
    """
    if status not in STATUS_LABELS:
        raise ValueError(f"unknown status {status!r}")
    if not row.state.note_paths:
        raise ValueError("this paper has no note yet")
    label = STATUS_LABELS[status]
    changed = []
    for p in row.state.note_paths:
        path = Path(p)
        text = path.read_text(encoding="utf-8")
        new = set_frontmatter_fields(text, {"Reading Status": label}, quote=False)
        if new != text:
            path.write_text(new, encoding="utf-8")
            changed.append(path)
    row.state.statuses = {status}
    return changed


def summary(rows: list[Row]) -> str:
    plan = [r.plan for r in rows]
    n = lambda *kinds: sum(1 for p in plan if p in kinds)
    return (f"{len(rows)} papers with a PDF · ☁ {sum(r.in_cloud for r in rows)} in cloud · "
            f"sync would push {n('push')}, archive "
            f"{n('archive', 'archive_needs_copy', 'no_note_archive', 'no_note_needs_copy')}")
