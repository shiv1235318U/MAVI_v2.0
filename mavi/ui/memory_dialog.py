# -*- coding: utf-8 -*-
"""What MAVI remembers: browse and search the stored conversation, export it, switch memory off, or forget everything.
Everything shown here lives only on this PC (MAVI's data folder)."""
from __future__ import annotations

import html
import time
from typing import Any

from PySide6.QtWidgets import (QCheckBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QTextBrowser,
                               QVBoxLayout)


class MemoryDialog(QDialog):
    def __init__(self, core: Any, parent=None) -> None:
        super().__init__(parent)
        self.core, self.mem, self.cfg = core, core.memory, core.cfg
        self.setWindowTitle("What MAVI remembers")
        self.resize(560, 560)
        lay = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        lay.addWidget(self.info)
        self.enabled = QCheckBox("Remember our conversations")
        self.enabled.setChecked(bool(self.cfg.memory_enabled))
        self.enabled.toggled.connect(self._toggle)
        lay.addWidget(self.enabled)
        self.search = QLineEdit()
        self.search.setPlaceholderText("Search what we talked about...")
        self.search.textChanged.connect(lambda _t: self.refresh())
        lay.addWidget(self.search)
        self.summary = QLabel()
        self.summary.setWordWrap(True)
        self.summary.setStyleSheet("color:#9c7a47;")
        lay.addWidget(self.summary)
        self.view = QTextBrowser()
        lay.addWidget(self.view, 1)
        row = QHBoxLayout()
        self.btn_export = QPushButton("Export...")
        self.btn_forget = QPushButton("Forget everything")
        self.btn_close = QPushButton("Close")
        self.btn_export.clicked.connect(self._export_dialog)
        self.btn_forget.clicked.connect(self.forget)
        self.btn_close.clicked.connect(self.accept)
        for b in (self.btn_export, self.btn_forget):
            row.addWidget(b)
        row.addStretch(1)
        row.addWidget(self.btn_close)
        lay.addLayout(row)
        self.refresh()

    # ------------------------------------------------------------------
    def refresh(self) -> None:
        n = self.mem.count()
        where = str(self.mem.path) if self.mem.available else "(unavailable)"
        self.info.setText(f"MAVI remembers {n} message{'s' if n != 1 else ''} from your conversations, kept for up to "
                          f"{self.cfg.memory_days} days. They are stored only on this PC:\n{where}")
        self.summary.setText(("Summary of older conversations: " + self.mem.summary()) if self.mem.summary() else "")
        q = self.search.text().strip()
        turns = self.mem.search(q, limit=80) if q else self.mem.recent(300)
        turns = sorted(turns, key=lambda t: t.id)
        if not turns:
            self.view.setHtml("<p style='color:#8a6a3a'>" + ("Nothing matches." if q else "Nothing is stored yet.") + "</p>")
            return
        parts = []
        for t in turns:
            who = "<b style='color:#ffb347'>You</b>" if t.role == "user" else "<b style='color:#ffd98a'>MAVI</b>"
            when = time.strftime("%d %b %H:%M", time.localtime(t.ts))
            parts.append(f"<p><span style='color:#7b5d33'>{when}</span> {who}: {html.escape(t.text)}</p>")
        self.view.setHtml("".join(parts))
        bar = self.view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _toggle(self, on: bool) -> None:
        self.cfg.memory_enabled = bool(on)
        self.mem.enabled = bool(on)
        self.cfg.save()
        self.refresh()

    def forget(self, confirm: bool = True) -> int:
        n = self.mem.count()
        if not n:
            return 0
        if confirm and QMessageBox.question(self, "Forget everything?", f"Permanently erase the {n} messages MAVI remembers?\nThis cannot be undone.") \
                != QMessageBox.StandardButton.Yes:
            return 0
        self.mem.forget()
        self.core.ai.clear()
        if self.parent() is not None and hasattr(self.parent(), "clear_chat"):
            self.parent().clear_chat()
        self.refresh()
        return n

    def export_to(self, path: str) -> int:
        text = self.mem.export_text()
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        return text.count("\n") + 1 if text else 0

    def _export_dialog(self) -> None:
        path, _ = QFileDialog.getSaveFileName(self, "Export conversation", "MAVI conversation.txt", "Text (*.txt)")
        if path:
            self.export_to(path)
