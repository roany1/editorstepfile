"""Transactional history: undo, redo, checkpoints and an operation log.

Every modelling operation runs inside :meth:`HistoryManager.transaction`.
The document state is snapshotted before the operation; if the operation
raises, the snapshot is restored, so a failed operation never leaves the
model half-modified. On success the snapshot is pushed on the undo stack and
a :class:`HistoryEntry` is appended to the persistent log (saved in the
``.tcad`` project).
"""

from __future__ import annotations

import contextlib
import datetime as _dt
import logging
from dataclasses import asdict, dataclass, field
from typing import Iterator

from tcad.core.model import Document

log = logging.getLogger(__name__)


@dataclass
class HistoryEntry:
    operation: str
    targets: list[str] = field(default_factory=list)
    parameters: dict = field(default_factory=dict)
    status: str = "ok"  # ok | failed | undone
    message: str = ""
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    timestamp: str = field(default_factory=lambda: _dt.datetime.now().isoformat(timespec="seconds"))

    def to_dict(self) -> dict:
        return asdict(self)


class HistoryManager:
    def __init__(self, document: Document, max_depth: int = 100) -> None:
        self.document = document
        self.max_depth = max_depth
        self._undo: list[tuple[dict, HistoryEntry]] = []
        self._redo: list[tuple[dict, HistoryEntry]] = []
        self.checkpoints: dict[str, dict] = {}
        self.log: list[HistoryEntry] = []
        self.original: dict | None = None
        self.dirty = False

    def mark_original(self) -> None:
        """Remember the state right after import (for 'Restore original')."""
        self.original = self.document.snapshot()

    @contextlib.contextmanager
    def transaction(self, operation: str, targets: list[str] | None = None,
                    parameters: dict | None = None) -> Iterator[HistoryEntry]:
        snap = self.document.snapshot()
        entry = HistoryEntry(operation=operation, targets=list(targets or []), parameters=dict(parameters or {}))
        try:
            yield entry
        except Exception as exc:
            self.document.restore(snap)
            entry.status = "failed"
            entry.message = f"{type(exc).__name__}: {exc}"
            self.log.append(entry)
            log.warning("Operation %s failed, model rolled back: %s", operation, exc)
            self.document.notify("rollback")
            raise
        else:
            self._undo.append((snap, entry))
            if len(self._undo) > self.max_depth:
                self._undo.pop(0)
            self._redo.clear()
            self.log.append(entry)
            self.dirty = True
            self.document.notify(operation)

    def can_undo(self) -> bool:
        return bool(self._undo)

    def can_redo(self) -> bool:
        return bool(self._redo)

    def undo(self) -> HistoryEntry | None:
        if not self._undo:
            return None
        snap, entry = self._undo.pop()
        self._redo.append((self.document.snapshot(), entry))
        self.document.restore(snap)
        self.log.append(HistoryEntry(operation="undo", parameters={"of": entry.operation}))
        self.dirty = True
        self.document.notify("undo")
        return entry

    def redo(self) -> HistoryEntry | None:
        if not self._redo:
            return None
        snap, entry = self._redo.pop()
        self._undo.append((self.document.snapshot(), entry))
        self.document.restore(snap)
        self.log.append(HistoryEntry(operation="redo", parameters={"of": entry.operation}))
        self.dirty = True
        self.document.notify("redo")
        return entry

    def checkpoint(self, name: str) -> None:
        self.checkpoints[name] = self.document.snapshot()
        self.log.append(HistoryEntry(operation="checkpoint", parameters={"name": name}))

    def rollback(self, name: str) -> None:
        if name not in self.checkpoints:
            raise KeyError(f"No checkpoint named {name!r}")
        with self.transaction("rollback", parameters={"checkpoint": name}):
            self.document.restore(self.checkpoints[name])

    def restore_original(self) -> None:
        if self.original is None:
            raise RuntimeError("No original model recorded")
        with self.transaction("restore_original"):
            self.document.restore(self.original)

    def undo_labels(self) -> list[str]:
        return [e.operation for _, e in self._undo]

    def redo_labels(self) -> list[str]:
        return [e.operation for _, e in self._redo]
