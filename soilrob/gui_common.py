"""Small UI helpers and compact, read-only inventory entries."""
from __future__ import annotations

import json
from pathlib import Path
from threading import Event

import numpy as np
from PySide6 import QtCore as C, QtWidgets as W
from . import batch, science


class Signals(C.QObject):
    item = C.Signal(object)
    progress = C.Signal(int, int, str)
    finished = C.Signal(object)
    failed = C.Signal(str)


class Job(C.QRunnable):
    def __init__(self, func):
        super().__init__()
        self.func = func
        self.signals = Signals()
        self.stop = Event()

    def run(self):
        try:
            self.signals.finished.emit(self.func(self.signals, self.stop))
        except Exception as exc:
            self.signals.failed.emit(f"{type(exc).__name__} · {exc}")


def button(text, fn, tip=None):
    b = W.QPushButton(text)
    b.clicked.connect(fn)
    if tip:
        b.setToolTip(tip)
    return b


def row(*widgets):
    w = W.QWidget()
    layout = W.QHBoxLayout(w)
    layout.setContentsMargins(0, 0, 0, 0)
    layout.setSpacing(5)
    for child in widgets:
        layout.addWidget(child)
    return w


def combo(options):
    box = W.QComboBox()
    box.addItems(options)
    return box


def label(text="", name=None):
    w = W.QLabel(text)
    w.setWordWrap(True)
    w.setTextFormat(C.Qt.PlainText)
    w.setTextInteractionFlags(C.Qt.TextSelectableByMouse)
    if name:
        w.setObjectName(name)
    return w


def details():
    w = W.QPlainTextEdit()
    w.setReadOnly(True)
    w.setMinimumHeight(70)
    return w


def table(headings):
    t = W.QTableWidget(0, len(headings))
    t.setHorizontalHeaderLabels(headings)
    t.verticalHeader().hide()
    t.horizontalHeader().setSectionResizeMode(W.QHeaderView.ResizeToContents)
    t.horizontalHeader().setStretchLastSection(True)
    t.setEditTriggers(W.QAbstractItemView.NoEditTriggers)
    t.setSelectionBehavior(W.QAbstractItemView.SelectRows)
    return t


def fill(t, rows):
    t.setRowCount(0)
    for i, values in enumerate(rows):
        t.insertRow(i)
        for j, value in enumerate(values):
            t.setItem(i, j, W.QTableWidgetItem("—" if value is None else str(value)))


def page(tabs, title):
    scroll = W.QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setFrameShape(W.QFrame.NoFrame)
    inner = W.QWidget()
    layout = W.QVBoxLayout(inner)
    layout.setContentsMargins(10,12,10,12)
    layout.setSpacing(8)
    scroll.setWidget(inner)
    tabs.addTab(scroll, title)
    return layout


def section(layout, text):
    layout.addWidget(label(text, "section"))


def displaynum(v, digits=2):
    if v is None:
        return "—"
    try:
        return f"{v:.{digits}f}" if np.isfinite(v) else "—"
    except TypeError:
        return str(v)


def scientific(frame, spec=None):
    spec = spec or {}
    try:
        prof = science.profile(frame.settings, spec.get("overrides"), spec.get("name", "As recorded"),
                               spec.get("scope", "image"),camera_info=frame.metadata.get("camera_info"))
    except (ValueError,TypeError) as exc:
        return None,None,None,str(exc)
    try:
        grid, mask = batch.calculate(frame, prof)
        return prof, grid, mask, ""
    except (ValueError, KeyError) as exc:
        return prof, None, None, str(exc)


def compact(frame):
    thumb = frame.display.copy() if frame.display is not None else None
    if thumb is not None:
        thumb.thumbnail((72,54))
    plane = frame.counts if frame.counts is not None else frame.candidate_counts
    prof, grid, mask, reason = scientific(frame)
    return dict(path=frame.path, sha=frame.sha256, size=frame.size, thumb=thumb,
                statuses=dict(frame.statuses), warnings=list(frame.warnings), model=frame.model,
                times=dict(frame.times), tools=len(frame.tools), orientation=frame.orientation,
                shape=plane.shape if plane is not None else None, temp=grid is not None,
                display_size=frame.display.size if frame.display is not None else None,
                embedded_bytes=len(frame.embedded or b""), raw_bytes=len(frame.raw_payload or b""),
                visible_size=frame.visible.size if frame.visible is not None else None,
                counts=frame.counts is not None, reason=reason,encoding=frame.encoding,
                settings=dict(frame.settings),calibration=dict(frame.calibration))


def save_new_json(parent, title, payload):
    name, _ = W.QFileDialog.getSaveFileName(parent, title, "", "JSON (*.json)",
                                             options=W.QFileDialog.DontConfirmOverwrite)
    if not name:
        return
    path = Path(name)
    if path.suffix.lower() != ".json":
        path = path.with_name(path.name+".json")
    parent.guard_output(path)
    # Exclusive publication also protects pre-existing files in a concurrent session.
    import os
    import tempfile
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            json.dump(payload, file, ensure_ascii=False, indent=2, allow_nan=False)
        if os.name == "nt":
            os.rename(tmp,path)  # Atomic, fails if the destination exists on Windows.
        else:
            os.link(tmp,path)
    finally:
        Path(tmp).unlink(missing_ok=True)

