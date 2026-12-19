# -*- coding: utf-8 -*-
"""Scrollable conversation: rounded bubbles (you on the right, MAVI on the left), Markdown and code blocks rendered, a Copy button on
MAVI's replies, timestamps, and a quiet "Earlier" divider for conversation remembered from previous sessions."""
from __future__ import annotations

import math
import time
from typing import Optional

from PySide6.QtCore import QAbstractAnimation, QEasingCurve, QPropertyAnimation, QTimer, Qt, Signal
from PySide6.QtGui import QBrush, QColor, QGuiApplication, QTextBlockFormat, QTextCursor, QTextFormat
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QScrollArea, QSizePolicy, QTextBrowser, QToolButton, QVBoxLayout, QWidget)

MAX_BUBBLES = 160


class _Text(QTextBrowser):
    """A text browser that is exactly as tall as its text (the scrolling belongs to the ChatView) and, optionally, as wide."""

    def __init__(self, md: str) -> None:
        super().__init__()
        self.md = md
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setOpenExternalLinks(False)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse | Qt.TextInteractionFlag.LinksAccessibleByMouse)
        self.document().setDocumentMargin(0)
        self.setMarkdown(md)
        self._style_code_blocks()

    def _style_code_blocks(self) -> None:
        """Markdown code blocks become a dark, padded box (Qt leaves them as bare monospace lines)."""
        doc = self.document()
        block = doc.begin()
        cur = QTextCursor(doc)
        while block.isValid():
            if block.blockFormat().hasProperty(QTextFormat.Property.BlockCodeFence):      # how Qt marks a ``` code block
                fmt = QTextBlockFormat(block.blockFormat())
                fmt.setBackground(QBrush(QColor("#1d1208")))
                fmt.setLeftMargin(8)
                fmt.setRightMargin(8)
                fmt.setTopMargin(2)
                fmt.setBottomMargin(2)
                cur.setPosition(block.position())
                cur.setBlockFormat(fmt)
            block = block.next()

    def fit(self, max_width: int) -> None:
        """Hug short text, wrap long text at ``max_width``; then take exactly the height the text needs."""
        self.ensurePolished()                               # measure with the stylesheet's font, not the default
        doc = self.document()
        doc.setDefaultFont(self.font())
        doc.setTextWidth(max_width)
        width = min(max_width, int(math.ceil(doc.idealWidth())) + 4)
        doc.setTextWidth(width)
        self.setFixedWidth(width)
        self.setFixedHeight(int(math.ceil(doc.size().height())) + 2)


class Bubble(QFrame):
    def __init__(self, kind: str, md: str, ts: float) -> None:
        super().__init__()
        self.kind, self.md, self.ts = kind, md, ts
        self.setObjectName("bubble")
        self.setProperty("kind", kind)
        v = QVBoxLayout(self)
        v.setContentsMargins(12, 8, 12, 6)
        v.setSpacing(3)
        self.text = _Text(md)
        self.text.setObjectName("bubbletext")
        v.addWidget(self.text)
        foot = QHBoxLayout()
        foot.setContentsMargins(0, 0, 0, 0)
        stamp = QLabel(time.strftime("%H:%M", time.localtime(ts)))
        stamp.setObjectName("stamp")
        foot.addWidget(stamp)
        foot.addStretch(1)
        self.copy_btn: Optional[QToolButton] = None
        if kind in ("mavi", "error"):
            self.copy_btn = QToolButton()
            self.copy_btn.setObjectName("copy")
            self.copy_btn.setText("Copy")
            self.copy_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.copy_btn.clicked.connect(self._copy)
            foot.addWidget(self.copy_btn)
        self.edit_btn: Optional[QToolButton] = None
        if kind == "user":
            self.edit_btn = QToolButton()
            self.edit_btn.setObjectName("copy")
            self.edit_btn.setText("Edit")
            self.edit_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            foot.addWidget(self.edit_btn)
        v.addLayout(foot)

    def _copy(self) -> None:
        QGuiApplication.clipboard().setText(self.md)
        if self.copy_btn is not None:
            self.copy_btn.setText("Copied")
            QTimer.singleShot(1400, lambda: self.copy_btn is not None and self.copy_btn.setText("Copy"))

    def relayout(self, view_width: int) -> None:
        self.text.fit(max(120, int(view_width * 0.84) - 26))


class ChatView(QScrollArea):
    """Drop-in successor of the old single response panel: add_message(kind, text), clear_messages(), toPlainText()."""

    edit_requested = Signal(str)

    def __init__(self) -> None:
        super().__init__()
        self.setObjectName("chat")
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.Shape.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.body = QWidget()
        self.body.setObjectName("chatbody")
        self.col = QVBoxLayout(self.body)
        self.col.setContentsMargins(4, 4, 6, 4)
        self.col.setSpacing(8)
        self.col.addStretch(1)
        self.setWidget(self.body)
        self.items: list[QWidget] = []
        self._pin = True                                   # follow the newest message unless the user scrolled up
        bar = self.verticalScrollBar()
        bar.rangeChanged.connect(lambda _lo, _hi: self._pin and self._follow())
        self._glide = QPropertyAnimation(bar, b"value", self)
        self._glide.setDuration(240)
        self._glide.setEasingCurve(QEasingCurve.Type.OutCubic)
        bar.valueChanged.connect(self._on_scrolled)
        bar.sliderPressed.connect(self._glide.stop)

    def _on_scrolled(self, v: int) -> None:
        if self._glide.state() != QAbstractAnimation.State.Running:      # our own glide must not un-pin the view
            self._pin = v >= self.verticalScrollBar().maximum() - 6

    def wheelEvent(self, e) -> None:
        self._glide.stop()                                 # the user takes over at once
        super().wheelEvent(e)

    # ---- content
    def add_message(self, kind: str, text: str, ts: Optional[float] = None) -> Optional[Bubble]:
        ts = ts or time.time()
        if kind == "user":
            self._pin = True                                 # you just said something: show it (and the answer that follows)
        if kind in ("muted", "system"):
            note = QLabel(text.strip())
            note.setObjectName("note")
            note.setWordWrap(True)
            note.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._append(note, Qt.AlignmentFlag.AlignHCenter, text)
            return None
        bubble = Bubble(kind, text, ts)
        if bubble.edit_btn is not None:
            bubble.edit_btn.clicked.connect(lambda _=False, t=text: self.edit_requested.emit(t))
        self._append(bubble, Qt.AlignmentFlag.AlignRight if kind == "user" else Qt.AlignmentFlag.AlignLeft, text)
        bubble.relayout(self.viewport().width())
        return bubble

    def add_divider(self, text: str) -> None:
        line = QLabel(text)
        line.setObjectName("divider")
        line.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._append(line, Qt.AlignmentFlag.AlignHCenter, text)

    def _append(self, w: QWidget, align: Qt.AlignmentFlag, plain: str) -> None:
        w.setProperty("plain", plain)
        self.col.insertWidget(self.col.count() - 1, w, 0, align)
        self.items.append(w)
        while len(self.items) > MAX_BUBBLES:
            old = self.items.pop(0)
            self.col.removeWidget(old)
            old.deleteLater()
        QTimer.singleShot(0, self._follow)

    def clear_messages(self) -> None:
        self._pin = True
        for w in self.items:
            self.col.removeWidget(w)
            w.deleteLater()
        self.items.clear()

    def count(self) -> int:
        return len(self.items)

    def toPlainText(self) -> str:
        out = []
        for w in self.items:
            if isinstance(w, Bubble):
                out.append(("You: " if w.kind == "user" else "") + w.text.toPlainText().strip())
            else:
                out.append(str(w.property("plain")))
        return "\n".join(out)

    # ---- layout
    def _follow(self) -> None:
        if not self._pin:
            return
        bar = self.verticalScrollBar()
        distance = bar.maximum() - bar.value()
        if not self.isVisible() or distance <= 0 or distance > self.viewport().height():
            self.scroll_to_end()                           # long jumps (history, hidden panel) are instant
            return
        self._glide.stop()
        self._glide.setStartValue(bar.value())
        self._glide.setEndValue(bar.maximum())
        self._glide.start()

    def scroll_to_end(self) -> None:
        self._glide.stop()
        bar = self.verticalScrollBar()
        bar.setValue(bar.maximum())

    def resizeEvent(self, e) -> None:
        super().resizeEvent(e)
        w = self.viewport().width()
        for it in self.items:
            if isinstance(it, Bubble):
                it.relayout(w)
        QTimer.singleShot(0, self._follow)
