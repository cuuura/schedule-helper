"""Track pasted chat text in the Qt document, including native undo and redo."""

from dataclasses import dataclass
import re

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QTextCharFormat, QTextFormat
from PySide6.QtWidgets import QApplication, QPlainTextEdit


_PASTED = int(QTextFormat.Property.UserProperty) + 1


@dataclass(frozen=True)
class ChatDraft:
    parts: tuple[tuple[str, bool], ...] = ()
    pasted_document: str | None = None

    @property
    def text(self):
        return "".join(text for text, _ in self.parts)

    @property
    def has_material(self):
        return any(pasted for _, pasted in self.parts)

    def split(self):
        # An authorization must be one contiguous direct fragment; never join across a paste.
        direct = [text.strip() for text, pasted in self.parts if not pasted and text.strip()]
        if len(direct) != 1:
            return "", self.text.strip()
        materials = "\n".join(text.strip() for text, pasted in self.parts if pasted and text.strip())
        return direct[0], materials


def _format(pasted):
    result = QTextCharFormat()
    if pasted:
        result.setProperty(_PASTED, True)
    return result


class ChatInput(QPlainTextEdit):
    paste_capture = Signal()
    pasted_document_changed = Signal()
    returnPressed = Signal()

    def __init__(self):
        super().__init__()
        self._pasted_document = None

    def text(self):
        return self.toPlainText()

    def setText(self, value, *, pasted=False):
        self.restore(ChatDraft(((value, pasted),)))

    def draft(self):
        parts = []

        def append(text, pasted):
            text = text.replace("\u00a0", " ").replace("\u2028", "\n").replace("\u2029", "\n")
            if not text:
                return
            if parts and parts[-1][1] == pasted:
                parts[-1][0].append(text)
            else:
                parts.append(([text], pasted))

        block = self.document().begin()
        while block.isValid():
            if block.blockNumber():
                append("\n", bool(block.charFormat().property(_PASTED)))
            fragment = block.begin()
            while not fragment.atEnd():
                span = fragment.fragment()
                append(span.text(), bool(span.charFormat().property(_PASTED)))
                fragment += 1
            block = block.next()
        return ChatDraft(tuple(("".join(chunk), pasted) for chunk, pasted in parts), self._pasted_document)

    def restore(self, draft):
        self._pasted_document = None
        self.setPlainText("")
        cursor = self.textCursor()
        for text, pasted in draft.parts:
            cursor.insertText(text, _format(pasted))
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(_format(False))
        self.document().clearUndoRedoStacks()
        self._pasted_document = draft.pasted_document
        self.pasted_document_changed.emit()

    def insertFromMimeData(self, mime):
        if not mime.hasText():
            return
        raw = mime.text().replace("\r\n", "\n").replace("\r", "\n")
        self._insert(raw, pasted=True)
        text = self.toPlainText().strip()
        raw = raw.strip()
        if raw and text == raw:
            head = raw.splitlines()[0]
            request = re.search(r"[?？]|(?:해\s*줘|해\s*주세요|알려줘|보여줘|바꿔줘)\s*[.!]?$", head)
            heading = re.search(r"^(?:제목|문서번호|시행일)\s*[:：]|(?:안내|공고|통지|공문)$", head)
            deadline = re.search(r"(?:마감|기한)(?:일)?\s*[:：]?\s*\d{4}-\d{2}-\d{2}", head)
            self._pasted_document = raw if not request and (heading or deadline) else None
        self.pasted_document_changed.emit()

    def is_pasted_document(self):
        if self._pasted_document is None or self.text().strip() != self._pasted_document:
            return False
        # Undo restores the clipboard formats. Retyping the same text restores only its spelling.
        return all(pasted for text, pasted in self.draft().parts if text.strip())

    def clear(self):
        self._pasted_document = None
        super().clear()

    def _insert(self, text, *, pasted):
        cursor = self.textCursor()
        cursor.insertText(text, _format(pasted))
        self.setTextCursor(cursor)
        self.setCurrentCharFormat(_format(False))

    def inputMethodEvent(self, event):
        replacement = event.replacementStart() or event.replacementLength()
        if self.textCursor().hasSelection() and event.commitString() and not event.preeditString() and not replacement:
            self._insert(event.commitString(), pasted=False)
            event.accept()
            return
        if not self.textCursor().hasSelection() and not replacement:
            self.setCurrentCharFormat(_format(False))
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if (event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter)
                and not event.modifiers() & ~Qt.KeyboardModifier.KeypadModifier):
            self.returnPressed.emit()
            event.accept()
            return
        mime = QApplication.clipboard().mimeData() if event.matches(QKeySequence.StandardKey.Paste) else None
        if mime is not None and mime.hasImage():
            self.paste_capture.emit()
            event.accept()
            return
        # A format change on a selection would retag existing pasted text. Replace it atomically instead.
        modifiers = Qt.KeyboardModifier.ControlModifier | Qt.KeyboardModifier.MetaModifier | Qt.KeyboardModifier.AltModifier
        if not event.modifiers() & modifiers and event.text().isprintable():
            if self.textCursor().hasSelection():
                self._insert(event.text(), pasted=False)
                event.accept()
                return
            self.setCurrentCharFormat(_format(False))
        super().keyPressEvent(event)
