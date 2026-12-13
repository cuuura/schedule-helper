"""Native capture, local source recovery, and reviewed task registration."""
from __future__ import annotations

from pathlib import Path
from sqlite3 import DatabaseError

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QTimer, Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut, QPixmap
from PySide6.QtWidgets import (
    QApplication, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QFrame, QLabel, QLineEdit, QMessageBox, QPlainTextEdit, QScrollArea, QSizePolicy, QTextBrowser, QToolButton, QVBoxLayout,
    QWidget,
)

from . import theme
from .attachments import describe_files
from .desktop_store import MAX_MEMO, MAX_SOURCE_TEXT, _bounded
from .qt_ai_request import composed_prompt, find_agent_guide_opener, item_prompt, request_ai, target_label
from .qt_common import button, fit_window_to_screen, heading, manual_fields

INBOX_HINT = 'AI 앱에서 "업무 비서 입력함 정리해줘"라고 말하거나, 바로 등록하려면 직접 등록을 누르세요.'
SHORTCUT_HINT = "Enter AI에게 보내기  ·  Ctrl+Enter 입력함에 보관  ·  Shift+Enter 줄바꿈"
SAVE_FIRST_NOTE = "캡처와 글은 먼저 이 PC의 입력함에 저장하고, AI 창에는 입력함 번호만 미리 써서 보냅니다. 이미지는 링크로 보낼 수 없기 때문입니다."
STORED_MESSAGE = "입력함에 보관했습니다. AI 앱에서 \"업무 비서 입력함 정리해줘\"라고 말하면 정리해 등록합니다."
# A source in one of these states is shown like a pending one: nothing is analysed inside the app any more.
OPEN_STATES = ("pending", "ready", "analysing", "failed")


_QUICK_INPUT_STYLE = """
QDialog#quickInput {background:@bg@;color:@ink_strong@;}
QScrollArea#quickViewport {border:0;}
QWidget#quickCanvas {background:@bg@;}
QWidget#quickFooter {background:@bg@;border-top:1px solid @line@;}
QFrame#quickSource {background:@surface@;border:1px solid @line@;border-radius:12px;}
QFrame#quickSource[dropping="true"] {background:@surface_hover@;border:2px dashed @focus@;}
QLabel#quickSourceTitle {color:@ink_strong@;font-size:12pt;font-weight:700;}
QLabel#quickSection {color:@ink_soft@;font-size:11pt;font-weight:700;}
QLabel#quickSourceMeta, QLabel#quickEvidence {color:@ink_muted@;}
QLabel#quickDuplicate {color:@warning_ink@;}
QLabel#quickNotice {color:@ink_muted@;padding:3px 0;}
QTextBrowser#quickOriginal {background:@surface_alt@;border:1px solid @line@;border-radius:8px;padding:5px;}
QScrollArea#quickImages {background:transparent;border:0;}
QWidget#quickImageStrip {background:@surface@;}
QLabel#quickThumb {background:@surface_hover@;border:1px solid @line@;border-radius:4px;}
QFrame#quickChip {background:@surface_alt@;border:1px solid @line@;border-radius:8px;}
QFrame#quickChip:hover {background:@surface_hover@;}
QFrame#quickChip:focus {border:2px solid @focus@;}
QPushButton[chipX="true"] {border:0;background:transparent;padding:0 6px;min-width:18px;}
QFrame#quickDetails {background:transparent;}
QLabel#quickTarget {color:@ink_muted@;}
"""

SENT_CLOSE_MS = 2000  # how long the window stays after the request was written into the AI app


class _SourceLineEdit(QLineEdit):
    def __init__(self):
        super().__init__()
        self.composing = False

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            if self.composing:
                QApplication.inputMethod().commit()
            else:
                super().keyPressEvent(event)
            # Enter in the field owns the action and cannot activate a second button.
            event.accept()
            return
        super().keyPressEvent(event)


class _ChipFrame(QFrame):
    """An attachment chip that opens its preview: a click, or Enter / Space while it has the keyboard focus."""
    activated = Signal()

    def __init__(self):
        super().__init__()
        self.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.setCursor(Qt.CursorShape.PointingHandCursor)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton and self.rect().contains(event.position().toPoint()):
            self.activated.emit()
            event.accept()
            return
        super().mouseReleaseEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter, Qt.Key.Key_Space):
            self.activated.emit()
            event.accept()
            return
        super().keyPressEvent(event)


def _size_text(count):
    if count < 1024:
        return f"{count}바이트"
    if count < 1024 * 1024:
        return f"{count / 1024:.1f}KB"
    return f"{count / 1024 / 1024:.1f}MB"


class _ComposerEdit(QPlainTextEdit):
    """One multi-line text area with a QLineEdit-like surface (text/setText/insert/setMaxLength) for code written for the old line.

    Enter sends, Ctrl+Enter keeps in the inbox, Shift+Enter is a newline; Enter during Korean IME composition only commits it.
    """
    send_requested = Signal()
    store_requested = Signal()

    def __init__(self):
        super().__init__()
        self.composing = False
        self.max_length = 0
        self.setTabChangesFocus(True)
        self.textChanged.connect(self._limit)

    def text(self):
        return self.toPlainText()

    def setText(self, value):
        self.setPlainText(value)

    def insert(self, value):
        self.insertPlainText(value)

    def setMaxLength(self, value):
        self.max_length = value

    def maxLength(self):
        return self.max_length

    def _limit(self):
        text = self.toPlainText()
        if self.max_length and len(text) > self.max_length:
            position = self.textCursor().position()
            self.blockSignals(True)
            self.setPlainText(text[:self.max_length])
            self.blockSignals(False)
            cursor = self.textCursor()
            cursor.setPosition(min(position, self.max_length))
            self.setTextCursor(cursor)

    def inputMethodEvent(self, event):
        self.composing = bool(event.preeditString())
        super().inputMethodEvent(event)

    def keyPressEvent(self, event):
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            modifiers = event.modifiers()
            if self.composing:
                QApplication.inputMethod().commit()
            elif modifiers & Qt.KeyboardModifier.ShiftModifier:
                super().keyPressEvent(event)
                return
            elif modifiers & Qt.KeyboardModifier.ControlModifier:
                self.store_requested.emit()
            else:
                self.send_requested.emit()
            event.accept()
            return
        super().keyPressEvent(event)


class QuickInput(QDialog):
    updated = Signal()

    def __init__(self, store, parent=None, source_id=None, voice=None):
        super().__init__(parent)
        self.store = store
        self.source_id = source_id
        self.voice = voice
        self._editing_voice = False
        self.attachment_job = None
        self.last_preview = None
        self.setWindowTitle("빠른 입력 · 업무 비서")
        self.setObjectName("quickInput")
        theme.styled(self, _QUICK_INPUT_STYLE)
        self.resize(760, 640)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        self.scroll = QScrollArea()
        self.scroll.setObjectName("quickViewport")
        self.scroll.setAccessibleName("빠른 입력 화면")
        self.scroll.setWidgetResizable(True)
        outer.setSpacing(0)
        outer.addWidget(self.scroll, 1)
        canvas = QWidget()
        canvas.setObjectName("quickCanvas")
        self.workspace = QHBoxLayout(canvas)
        self.workspace.setContentsMargins(0, 0, 0, 0)
        self.scroll.setWidget(canvas)
        self._track_screen = False
        content = QWidget()
        content.setMinimumWidth(500)
        self.workspace.addWidget(content, 1)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(24, 21, 24, 20)
        layout.setSpacing(13)
        header = QHBoxLayout()
        self.title_label = heading("빠른 입력")
        header.addWidget(self.title_label, 1)
        layout.addLayout(header)

        # --- the composer card: chips, one text area, add-file, target AI, send
        source_card = QFrame()
        source_card.setObjectName("quickSource")
        self._source_card = source_card
        card = QVBoxLayout(source_card)
        card.setContentsMargins(15, 12, 15, 12)
        card.setSpacing(8)
        self._live = None  # whether the source was still open when this window first showed it
        self._stale = QFrame()
        self._stale.setObjectName("quick.staleNotice")
        stale_row = QHBoxLayout(self._stale)
        stale_row.setContentsMargins(0, 0, 0, 0)
        self.stale_text = QLabel()
        self.stale_text.setObjectName("quick.staleText")
        self.stale_text.setTextFormat(Qt.PlainText)
        self.stale_text.setWordWrap(True)
        theme.styled(self.stale_text, "color:@warning_ink@;font-weight:600;")
        self.stale_restore = button("제외 취소", self._restore_stale)
        self.stale_restore.setObjectName("quick.staleRestore")
        self.stale_close = button("닫기", self._close_stale)
        self.stale_close.setObjectName("quick.staleClose")
        stale_row.addWidget(self.stale_text, 1)
        stale_row.addWidget(self.stale_restore)
        stale_row.addWidget(self.stale_close)
        self._stale.hide()
        card.addWidget(self._stale)
        self.setAcceptDrops(True)
        self.previews = QScrollArea()
        self.previews.setObjectName("quickImages")
        self.previews.setAccessibleName("원본 캡처 목록")
        self.previews.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.previews.setWidgetResizable(True)
        self.previews.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.previews.setFixedHeight(54)
        thumbnails = QWidget()
        thumbnails.setObjectName("quickImageStrip")
        self.preview = QHBoxLayout(thumbnails)
        self.preview.setContentsMargins(0, 0, 0, 0)
        self.preview.setSpacing(8)
        self.preview.setAlignment(Qt.AlignLeft)
        self.previews.setWidget(thumbnails)
        card.addWidget(self.previews)
        self.typed = _ComposerEdit()
        self.typed.setObjectName("quick.originalInput")
        self.typed.setMaxLength(MAX_SOURCE_TEXT)
        self.typed.setPlaceholderText("할 일이나 공문 내용을 입력하세요. 캡처는 Ctrl+V로 붙여넣습니다.")
        self.typed.setAccessibleName("직접 입력할 원문")
        self.typed.setMinimumHeight(150)
        self.typed.installEventFilter(self)
        self.typed.viewport().installEventFilter(self)
        self.typed.send_requested.connect(self.submit_typed)
        self.typed.store_requested.connect(self.store_in_inbox)
        self.typed.textChanged.connect(self.typed_changed)
        card.addWidget(self.typed, 1)
        composer_row = QHBoxLayout()
        self.attach_button = button("＋ 파일 추가", self.attach)
        self.attach_button.setObjectName("quick.attach")
        composer_row.addWidget(self.attach_button)
        composer_row.addStretch()
        self.target_label = QLabel()
        self.target_label.setObjectName("quickTarget")
        self.target_label.setAccessibleName("보낼 AI")
        composer_row.addWidget(self.target_label)
        self.send_button = button("AI에게 보내기", self.send_to_ai, True)
        self.send_button.setObjectName("quick.send")
        composer_row.addWidget(self.send_button)
        card.addLayout(composer_row)
        layout.addWidget(source_card, 1)
        self.save_note = QLabel(SAVE_FIRST_NOTE)
        self.save_note.setObjectName("quickNotice")
        self.save_note.setWordWrap(True)
        layout.addWidget(self.save_note)
        self.hint = QLabel(SHORTCUT_HINT)
        self.hint.setObjectName("quickNotice")
        self.hint.setWordWrap(True)
        layout.addWidget(self.hint)

        # --- 자세히: source facts the inbox needs (origin, document identity, files, memo, original preview, voice)
        self.details_button = button("자세히", self.toggle_details)
        self.details_button.setObjectName("quick.details")
        self.details_button.setCheckable(True)
        self.details_button.setAccessibleName("자세히 (원본 정보, 첨부 목록, 메모)")
        layout.addWidget(self.details_button, alignment=Qt.AlignLeft)
        self.details = QFrame()
        self.details.setObjectName("quickDetails")
        source = self.source_layout = QVBoxLayout(self.details)
        source.setContentsMargins(0, 0, 0, 0)
        source.setSpacing(8)
        toolbar = self.source_toolbar = QHBoxLayout()
        self.paste_button = button("붙여넣기", self.paste)
        toolbar.addWidget(self.paste_button)
        toolbar.addStretch()
        self.inspect_button = button("원본·공문 정보", self.inspect)
        self.dismiss_button = button("처리 제외", self.dismiss)
        self.inspect_button.setToolTip("보관한 원본의 출처, 공문 번호, 첨부 파일을 확인하고 캡처를 확대합니다.")
        self.dismiss_button.setToolTip("이 자료를 처리 대기열에서 뺍니다. 미처리 자료함의 제외함에서 되돌릴 수 있습니다.")
        toolbar.addWidget(self.inspect_button)
        toolbar.addWidget(self.dismiss_button)
        source.addLayout(toolbar)
        self.sources = QLabel()
        self.sources.setTextFormat(Qt.PlainText)
        self.sources.setWordWrap(True)
        self.sources.setObjectName("quickSourceTitle")
        source.addWidget(self.sources)
        self.source_metadata = self._source_label(source, "quickSourceMeta")
        self.source_identity = self._source_label(source, "quickSourceMeta")
        self.source_evidence = self._source_label(source, "quickEvidence")
        self.source_broken = self._source_label(source, "quickDuplicate")
        self.source_broken.setObjectName("quick.brokenSources")
        theme.styled(self.source_broken, "color:@warning_ink@;")
        self.attachment_list = QVBoxLayout()
        self.attachment_list.setSpacing(3)
        source.addLayout(self.attachment_list)
        self.thumb_remove_buttons = []
        self.work_groups_button = button("업무 묶음 보기…", self.show_work_groups)
        source.addWidget(self.work_groups_button, alignment=Qt.AlignLeft)
        self.memo = _SourceLineEdit()
        self.memo.setPlaceholderText("이 자료에 덧붙일 메모")
        self.memo.setAccessibleName("자료 메모")
        self.memo.setMaxLength(MAX_MEMO)
        self.memo.installEventFilter(self)
        source.addWidget(self.memo)
        self.voice_controls = voice.controls(self.receive_voice, self.can_capture_voice, self) if voice is not None else None
        if self.voice_controls is not None:
            source.addWidget(self.voice_controls)

        duplicate_row = QHBoxLayout()
        self.duplicate_notice = QLabel()
        self.duplicate_notice.setObjectName("quickDuplicate")
        self.duplicate_notice.setTextFormat(Qt.PlainText)
        self.duplicate_notice.setWordWrap(True)
        self.duplicate_link = button("기존 업무에 연결…", self.inspect)
        duplicate_row.addWidget(self.duplicate_notice, 1)
        duplicate_row.addWidget(self.duplicate_link)
        source.addLayout(duplicate_row)
        self.content_label = QLabel()
        self.content_label.setObjectName("quickSection")
        source.addWidget(self.content_label)
        self.original = QTextBrowser()
        self.original.setObjectName("quickOriginal")
        self.original.setAccessibleName("보관할 원문")
        self.original.setOpenExternalLinks(False)
        self.original.setMinimumHeight(96)
        for target in (self.original, self.original.viewport(), self.previews, self.previews.viewport()):
            target.installEventFilter(self)
        source.addWidget(self.original, 1)
        self.voice_correction = button("받아쓰기 교정…", self.edit_voice)
        source.addWidget(self.voice_correction, alignment=Qt.AlignLeft)
        self.result_area = QWidget()
        result_layout = QVBoxLayout(self.result_area)
        result_layout.setContentsMargins(0, 0, 0, 0)
        self.reference_notice = self._source_label(result_layout, "quickSourceMeta")
        self.dropped_notice = self._source_label(result_layout, "quickNotice")
        self.dropped_notice.hide()
        result_layout.addStretch()
        source.addWidget(self.result_area, 1)
        self._capture_space = QWidget()
        self._capture_space.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        source.addWidget(self._capture_space, 1)
        layout.addWidget(self.details, 0)
        # An opened inbox item is the processing screen: its source facts start visible. A new input starts compact.
        self._opened_with_source = source_id is not None
        self.details_button.setChecked(self._opened_with_source)
        self.details.setVisible(self._opened_with_source)
        self.toggle_details()
        self._sent = False
        footer = QWidget()
        footer.setObjectName("quickFooter")
        footer_layout = QVBoxLayout(footer)
        footer_layout.setContentsMargins(24, 8, 24, 15)
        footer_layout.setSpacing(6)
        outer.addWidget(footer)
        self.message = QLabel()
        self.message.setObjectName("quickNotice")
        self.message.setTextFormat(Qt.PlainText)
        self.message.setWordWrap(True)
        footer_layout.addWidget(self.message)
        actions = QHBoxLayout()
        self.manual = button("직접 등록…", self.manual_task)
        self.manual.setObjectName("quick.manual")
        self.store_button = button("입력함에 보관", self.store_in_inbox)
        self.store_button.setObjectName("quick.submit")
        actions.addWidget(self.manual)
        actions.addStretch()
        actions.addWidget(self.store_button)
        footer_layout.addLayout(actions)
        for paste_scope in (content, footer):
            paste_key = QShortcut(QKeySequence.StandardKey.Paste, paste_scope)
            paste_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            paste_key.activated.connect(self.paste)
        self.memo.editingFinished.connect(self.save_memo)
        self.memo.textChanged.connect(self.typed_changed)
        self.typed.textChanged.connect(self.typed_changed)
        self.reload()
        self._content, self._footer = content, footer
        self._fit_height()

    def _fit_height(self):
        """Grow or shrink to the content (an empty window has neither a scrollbar nor a gap above the footer)."""
        content = self._content.layout()
        body = max(content.totalHeightForWidth(max(self.width(), 500)), content.sizeHint().height())
        needed = body + self._footer.sizeHint().height() + 24
        self.resize(self.width(), needed)
        self._fit_to_screen()  # never taller than the work area; moves up if the bottom would leave it (the viewport scrolls)

    @staticmethod
    def _source_label(layout, name):
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    @staticmethod
    def _chip():
        chip = _ChipFrame()
        chip.setObjectName("quickChip")
        row = QHBoxLayout(chip)
        row.setContentsMargins(6, 3, 2, 3)
        row.setSpacing(6)
        return chip, row

    def preview_capture(self, number, data):
        """A capture chip was pressed: the picture, scaled to fit the screen, in its own small window."""
        picture = QPixmap()
        if not picture.loadFromData(data):
            QMessageBox.information(self, "캡처 미리보기", "이 캡처를 그림으로 읽지 못했습니다.")
            return None
        dialog = QDialog(self)
        dialog.setObjectName("quick.capturePreview")
        dialog.setWindowTitle(f"캡처 {number} 미리보기")
        layout = QVBoxLayout(dialog)
        screen = self.screen() or QApplication.primaryScreen()
        area = screen.availableGeometry() if screen is not None else None
        limit_w, limit_h = (int(area.width() * 0.7), int(area.height() * 0.7)) if area else (900, 600)
        shown = picture if picture.width() <= limit_w and picture.height() <= limit_h else picture.scaled(
            limit_w, limit_h, Qt.KeepAspectRatio, Qt.SmoothTransformation)
        label = QLabel()
        label.setObjectName("quick.captureImage")
        label.setAccessibleName(f"캡처 {number}")
        label.setPixmap(shown)
        label.setAlignment(Qt.AlignCenter)
        layout.addWidget(label)
        note = QLabel(f"{picture.width()}x{picture.height()}" + (" · 화면에 맞춰 줄였습니다" if shown is not picture else ""))
        note.setObjectName("quickNotice")
        layout.addWidget(note)
        close = button("닫기", dialog.accept)
        close.setObjectName("quick.previewClose")
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(close)
        layout.addLayout(row)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.chip_preview = dialog
        dialog.open()
        close.setFocus()
        return dialog

    def preview_file(self, entry, record):
        """A file chip was pressed: its name, kind, size and a button that opens it with the program Windows chose for it."""
        from .qt_details import open_source_file

        stored = next((item for item in record.get("attachment_files", ())
                       if (item["kind"], item["position"]) == (entry["kind"], entry["position"])), None)
        if stored is None and entry["kind"] == "document":
            # a document kept in the database itself: open it from the stored bytes
            positions = record.get("document_positions", range(len(record["documents"])))
            held = next((d for p, d in zip(positions, record["documents"]) if p == entry["position"]), None)
            if held is not None and held.get("data"):
                stored = {"kind": "document", "position": entry["position"], "state": "available", "mode": "copy",
                          "name": entry["name"], "data": held["data"], "locator": None}
        size = None
        if stored is not None and stored["state"] == "available":
            if stored["data"]:
                size = len(stored["data"])
            elif stored["mode"] == "path" and stored["locator"]:
                try:
                    size = Path(stored["locator"]).stat().st_size
                except OSError:
                    size = None
        dialog = QDialog(self)
        dialog.setObjectName("quick.filePreview")
        dialog.setWindowTitle("파일 미리보기")
        layout = QVBoxLayout(dialog)
        name = QLabel(entry["name"])
        name.setObjectName("quickSourceTitle")
        name.setTextFormat(Qt.PlainText)
        name.setWordWrap(True)
        layout.addWidget(name)
        facts = " · ".join(part for part in (entry["kind_label"], entry["status"],
                                              _size_text(size) if size is not None else "") if part)
        meta = QLabel(facts)
        meta.setObjectName("quickSourceMeta")
        layout.addWidget(meta)
        if entry["hint"]:
            hint = QLabel(entry["hint"])
            hint.setObjectName("quickNotice")
            hint.setWordWrap(True)
            layout.addWidget(hint)
        opener = button("열기", lambda: open_source_file(dialog, stored, entry["name"]))
        opener.setObjectName("quick.previewOpen")
        opener.setAccessibleName("파일 열기")
        if stored is None:
            opener.setEnabled(False)
            opener.setToolTip("원본 파일은 보관되지 않아 열 수 없습니다.")
        close = button("닫기", dialog.accept)
        close.setObjectName("quick.previewClose")
        row = QHBoxLayout()
        row.addStretch()
        row.addWidget(opener)
        row.addWidget(close)
        layout.addLayout(row)
        dialog.setMinimumWidth(360)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.chip_preview = dialog
        dialog.open()
        (opener if opener.isEnabled() else close).setFocus()
        return dialog

    def toggle_details(self, *_):
        shown = self.details_button.isChecked()
        self.details.setVisible(shown)
        self.details_button.setText("자세히 닫기" if shown else "자세히")
        if hasattr(self, "_content"):
            self._fit_height()
            if shown:
                self._reveal_details()

    def _reveal_details(self):
        """Scroll the (possibly shorter than its content) viewport so the expanded details, memo first, are in view."""
        target = self.memo if self.memo.isVisibleTo(self.details) else self.details
        self.scroll.ensureWidgetVisible(target, 0, 24)
        QTimer.singleShot(0, self, lambda: self.scroll.ensureWidgetVisible(target, 0, 24))

    def typed_changed(self):
        ready = bool(self.source_id or self.typed.text().strip() or self.memo.text().strip()) and not self._sent
        self.store_button.setEnabled(ready)
        self.send_button.setEnabled(ready)

    def commit_typed(self):
        text = self.typed.text().strip()
        if text and self.add(text=text):
            self.typed.clear()
            return True
        return not text

    def submit_typed(self):
        """Enter in the text area: save to the inbox first, then open the AI with a prompt that names the new item."""
        if self.typed.composing:
            return
        self.send_to_ai()

    def send_to_ai(self):
        if self._sent or not self._store(close=False):
            return False
        ident = self.source_id
        prompt = item_prompt(ident) if self._opened_with_source else composed_prompt(ident)
        result = request_ai(self.store, prompt, open_guide=find_agent_guide_opener(self.parent() or self))
        self._sent = True
        for control in (self.typed, self.send_button, self.store_button, self.attach_button, self.memo, self.manual):
            control.setEnabled(False)
        self.message.setText(f"입력함 #{ident}에 저장했습니다. {result.message}")
        if result.outcome == "opened":
            QTimer.singleShot(SENT_CLOSE_MS, self, self.accept)
        return True

    def store_in_inbox(self, *_):
        """Keep what was typed, pasted or attached in the inbox for the AI app (or a later manual registration)."""
        return self._store(close=True)

    def _store(self, close):
        if self.sync_source_state():
            return False
        if self.typed.composing or self.memo.composing:
            self.message.setText("한글 입력을 마친 뒤 보관하세요.")
            return False
        if self.voice_capture_active() or self._editing_voice or self.attachment_job is not None:
            self.message.setText("받아쓰기나 파일 읽기를 마친 뒤 보관하세요.")
            return False
        if not self.commit_typed():
            return False
        try:
            self.save_memo()
        except (DatabaseError, ValueError):
            self.message.setText("메모를 저장하지 못했습니다.")
            return False
        if not self.source_id:
            self.message.setText("보관할 내용이 없습니다. 글을 입력하거나 캡처·파일을 추가하세요.")
            return False
        self.updated.emit()
        if close:
            self.message.setText(STORED_MESSAGE)
            self.accept()
        return True

    def has_work(self):
        """Typed text, a memo, an attachment or any saved source: closing this window would hide work."""
        return bool(self.source_id is not None or self.attachment_job is not None
                    or self.typed.text().strip() or self.memo.text().strip())

    def showEvent(self, event):
        super().showEvent(event)
        if self.typed.isVisible() and self.workspace.count() == 1:
            self.typed.setFocus()
        if not self._track_screen and self.windowHandle() is not None:
            self.windowHandle().screenChanged.connect(self._fit_to_screen)
            self._track_screen = True
        self._fit_to_screen()
        QTimer.singleShot(0, self, self._fit_visible_window)

    def _fit_visible_window(self):
        if self.isVisible():
            self._fit_to_screen()

    def _fit_to_screen(self, screen=None):
        fit_window_to_screen(self, screen)

    def reload(self):
        record = self.store.source(self.source_id) if self.source_id else None
        pending = not record or record["state"] in OPEN_STATES
        self.title_label.setText("빠른 입력")
        editable = not record or record["state"] == "pending"
        self.paste_button.setVisible(editable)
        self.attach_button.setVisible(editable)
        if pending and self.source_toolbar.indexOf(self.sources) >= 0:
            self.source_toolbar.removeWidget(self.sources)
            self.source_layout.insertWidget(1, self.sources)
        elif not pending and self.source_layout.indexOf(self.sources) >= 0:
            self.source_layout.removeWidget(self.sources)
            self.source_toolbar.insertWidget(0, self.sources, 1)
        if self.voice_controls is not None:
            self.voice_controls.setVisible(editable)
        self.typed.setVisible(editable)
        self.target_label.setText("보낼 AI  " + target_label(self.store))
        preview_key = (self.source_id,record["revision"],len(record["images"])) if record else None
        if preview_key != self.last_preview:
            self.last_preview = preview_key
            while self.preview.count():
                stale = self.preview.takeAt(0).widget()
                stale.setParent(None)
                stale.deleteLater()
            self.thumb_remove_buttons = []
            positions = record.get("image_positions", ()) if record else ()
            for idx, (_,data) in enumerate(record["images"] if record else (),1):
                chip, chip_layout = self._chip()
                thumb = QLabel()
                thumb.setObjectName("quickThumb")
                thumb.setFixedSize(40, 26)
                thumb.setAlignment(Qt.AlignCenter)
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    thumb.setPixmap(pixmap.scaled(38, 24, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                    size = f"  ({pixmap.width()}x{pixmap.height()})"
                else:
                    size = ""
                thumb.setAccessibleName(f"원본 캡처 {idx}")
                chip.setToolTip(f"캡처 {idx} · 눌러서 미리보기")
                chip.setAccessibleName(f"캡처 {idx} 미리보기")
                chip.activated.connect(lambda number=idx, picture=data: self.preview_capture(number, picture))
                chip_layout.addWidget(thumb)
                chip_layout.addWidget(QLabel(f"캡처 {idx}{size}"))
                remove = button("×", lambda _=False, position=positions[idx - 1]: self.remove_attachment("image", position))
                remove.setProperty("chipX", True)
                remove.setObjectName("quick.thumbRemove")
                remove.setAccessibleName(f"캡처 {idx} 빼기")
                self.thumb_remove_buttons.append(remove)
                chip_layout.addWidget(remove)
                self.preview.addWidget(chip)
            for entry in describe_files(record) if record else ():
                if entry["kind"] != "document":
                    continue
                chip, chip_layout = self._chip()
                chip.setToolTip(f"{entry['name']} · 눌러서 미리보기")
                chip.setAccessibleName(f"{entry['name']} 미리보기")
                chip.activated.connect(lambda found=entry, current=record: self.preview_file(found, current))
                chip_layout.addWidget(QLabel(entry["name"]))
                remove = button("×", lambda _=False, position=entry["position"]: self.remove_attachment("document", position))
                remove.setProperty("chipX", True)
                remove.setObjectName("quick.chipRemove")
                remove.setAccessibleName(f"{entry['name']} 빼기")
                self.thumb_remove_buttons.append(remove)
                chip_layout.addWidget(remove)
                self.preview.addWidget(chip)
        self.previews.setVisible(self.preview.count() > 0)
        self.inspect_button.setEnabled(bool(record))
        self.dismiss_button.setEnabled(bool(record) and record["state"] in OPEN_STATES)
        self.voice_correction.setVisible(bool(record and record["voice_segments"]))
        self.voice_correction.setEnabled(bool(record and record["voice_segments"] and not record["has_receipt"]
                                               and self.attachment_job is None))
        show_original = pending
        if pending:
            contents = [record["input"], *(d["file_name"]+"\n"+(d["extracted_text"] or d["detail"]) for d in record["documents"])] if record else []
            original_text = "\n\n".join(value for value in contents if value.strip())
            show_original = bool(original_text or not record or not record["images"])
            self.original.setPlainText(original_text)
            self.original.setPlaceholderText("Win + Shift + S로 캡처한 뒤 Ctrl + V로 붙여넣거나 공문 파일을 추가하세요.")
        self.original.setVisible(show_original)
        self._capture_space.setVisible(pending and not show_original)
        self.result_area.setVisible(not pending)
        self.memo.setText(record.get("memo", "") if record else "")
        self.memo.setReadOnly(not editable)
        self.memo.setVisible(pending or bool(self.memo.text()))
        self._show_source(record)
        duplicates = self._duplicates() if record and pending else []
        self.duplicate_notice.setText(f"공문번호·발신처·시행일이 일치하는 기존 업무 {len(duplicates)}건")
        self.duplicate_notice.setVisible(bool(duplicates))
        self.duplicate_link.setVisible(bool(duplicates))
        reference = (record["no_action_required"] or "") if record else ""
        self.content_label.setText("원문 미리보기" if show_original else "참고 자료" if reference else "")
        self.content_label.setVisible(bool(self.content_label.text()))
        self.reference_notice.setText(reference)
        self.reference_notice.setVisible(bool(reference))
        self.dropped_notice.setText((record or {}).get("dropped_notice") or "")
        self.dropped_notice.setVisible(bool(self.dropped_notice.text()))
        self.manual.setEnabled(True)
        self.typed_changed()
        self.sync_source_state()

    def sync_source_state(self):
        """True (and every action disabled) when this window's source was excluded, deleted or filed from somewhere else."""
        controls = (self.manual, self.store_button, self.send_button, self.dismiss_button, self.inspect_button,
                    self.paste_button, self.attach_button, self.typed, self.memo)
        if not self.source_id:
            return False
        record = self.store.source(self.source_id)
        state = record["state"] if record else None
        if self._live is None:
            self._live = state in OPEN_STATES
        gone = record is None or (self._live and state not in OPEN_STATES)
        if gone:
            self.stale_text.setText("이 자료는 다른 곳에서 이미 업무로 등록되었습니다." if state == "approved"
                                    else "이 자료는 다른 곳에서 처리 제외되었습니다.")
            self.stale_restore.setVisible(state == "dismissed")
            self._stale.show()
            for control in controls:
                control.setEnabled(False)
        elif self._stale.isVisible():
            self._stale.hide()
            for control in controls:
                control.setEnabled(True)
            self.typed_changed()
        return bool(gone)

    def _restore_stale(self):
        if self.store.restore_source(self.source_id):
            self._live = True
            self.updated.emit()
            self._stale.hide()
            self.reload()
        else:
            self.stale_text.setText("이 자료는 제외를 취소할 수 없습니다. 입력함에서 확인하세요.")
            self.stale_restore.hide()

    def _close_stale(self):
        self._stale.hide()
        if self.typed.text().strip():
            self.reject()
        else:
            QDialog.reject(self)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.ActivationChange and self.isActiveWindow() and self.isVisible():
            self.sync_source_state()

    def _show_source(self, record):
        title = "원본 자료"
        summary = "공문 텍스트나 캡처를 추가하면 이 PC에 먼저 저장됩니다."
        identity = evidence = ""
        broken = 0
        if record:
            lines = [line.strip() for line in record["input"].splitlines() if line.strip()]
            documents = record["documents"]
            title = next((line for line in lines if not line.startswith(("공문번호:", "발신처:", "시행일:"))),
                         lines[0] if lines else "")[:70]
            files = record.get("attachment_files", ())
            shots = max(len(record["images"]), sum(item["kind"] == "image" for item in files))
            broken = sum(item["state"] in ("changed", "unavailable") for item in files)
            title = title or (documents[0]["file_name"] if documents else "캡처 자료" if shots else "원본 자료")
            amounts = []
            if shots:
                amounts.append(f"캡처 {shots}장")
            if documents:
                amounts.append(f"문서 {len(documents)}개")
            summary = " · ".join(["원본 보관됨", *amounts])
            key = self.store._connection.execute(
                "SELECT number,sender,issued FROM source_document_keys WHERE request_id=?", (self.source_id,)
            ).fetchone()
            if key or record.get("suggested_evidence"):
                if key:
                    number, sender, issued = key
                    state = "공문 확인됨"
                else:
                    number, sender, issued = (record["suggested_" + name] for name in ("number", "sender", "issued"))
                    state = "공문 정보 제안"
                    evidence = "공문 근거 · " + record["suggested_evidence"]
                identity = " · ".join(value for value in (state, number, sender, issued) if value)
        self.sources.setText(title)
        self.source_metadata.setText(summary)
        self.source_identity.setText(identity)
        self.source_identity.setVisible(bool(identity))
        self.source_evidence.setText(evidence)
        self.source_evidence.setVisible(bool(evidence))
        self.source_broken.setText(f"변경되었거나 연결이 끊긴 원본 {broken}개 · 원본·공문 정보에서 확인")
        self.source_broken.setVisible(broken > 0)
        self._show_attachment_rows(record)
        self.work_groups_button.setVisible(bool(record and self.store.work_groups_for_source(record["id"])))

    def _remove_block(self, record):
        """Why [빼기] is unavailable ("" when it is available)."""
        if self.attachment_job is not None:
            return "파일을 읽는 중에는 뺄 수 없습니다."
        if record["state"] not in OPEN_STATES or record["has_receipt"]:
            return "이미 처리된 자료라 뺄 수 없습니다. 새 빠른 입력에서 다시 추가하세요."
        return ""

    def _show_attachment_rows(self, record):
        """DI-04: one line per capture or document (name, kind, read state); DI-01: [빼기] before analysis."""
        while self.attachment_list.count():
            item = self.attachment_list.takeAt(0)
            stale = item.widget()
            if stale is not None:
                stale.setParent(None)
                stale.deleteLater()
        block = self._remove_block(record) if record else ""
        for entry in describe_files(record) if record else ():
            row = QWidget()
            row.setObjectName("quick.attachmentRow")
            layout = QHBoxLayout(row)
            layout.setContentsMargins(0, 0, 0, 0)
            label = QLabel(f"{entry['name']} · {entry['kind_label']} · {entry['status']}")
            label.setObjectName("quickEvidence" if entry["hint"] else "quickSourceMeta")
            label.setTextFormat(Qt.PlainText)
            label.setWordWrap(True)
            if entry["hint"]:
                label.setToolTip(entry["hint"])
                theme.styled(label, "color:@warning_ink@;")
            layout.addWidget(label, 1)
            remove = button("빼기", lambda _=False, kind=entry["kind"], position=entry["position"]:
                            self.remove_attachment(kind, position))
            remove.setObjectName("quick.attachmentRemove")
            remove.setAccessibleName(f"{entry['name']} 빼기")
            remove.setEnabled(not block)
            remove.setToolTip(block or ("연결만 해제합니다. 원본 파일은 그대로 남습니다." if entry["mode"] == "path"
                                        else "이 자료에서 뺍니다. 보관한 사본도 지웁니다."))
            layout.addWidget(remove)
            self.attachment_list.addWidget(row)
        for remove in self.thumb_remove_buttons:
            remove.setEnabled(not block)
            remove.setToolTip(block or "이 캡처를 자료에서 뺍니다.")

    def remove_attachment(self, kind, position):
        record = self.store.source(self.source_id) if self.source_id else None
        if not record or self._remove_block(record):
            return False
        name = next((entry["name"] for entry in describe_files(record)
                     if (entry["kind"], entry["position"]) == (kind, position)), "자료")
        linked = any(item["mode"] == "path" and (item["kind"], item["position"]) == (kind, position)
                     for item in record.get("attachment_files", ()))
        try:
            removed = self.store.remove_source_attachment(self.source_id, kind, position,
                                                          expected_revision=record["revision"])
        except (DatabaseError, OSError, ValueError, RuntimeError) as error:
            self.message.setText(f"자료에서 빼지 못했습니다. {error}")
            return False
        pending_memo = self.memo.text()
        self.reload()
        self.memo.setText(pending_memo)
        if not removed:
            self.message.setText("자료가 변경되었습니다. 목록을 다시 확인하세요.")
            return False
        self.updated.emit()
        self.message.setText(f"{name}을(를) 자료에서 뺐습니다."
                             + (" 연결만 해제했고 원본 파일은 그대로 있습니다." if linked else ""))
        return True

    def show_work_groups(self):
        if self.source_id:
            from .qt_workspace_metadata import show_work_groups

            show_work_groups(self, self.store, self.store.work_groups_for_source(self.source_id))

    def save_memo(self):
        if self.source_id and not self.store.closed and not self.memo.isReadOnly():
            record = self.store.source(self.source_id)
            if record and record["memo"] != self.memo.text():
                self.store.set_source_memo(self.source_id, self.memo.text())

    def can_capture_voice(self):
        return self.isVisible() and not self._editing_voice and not self.memo.isReadOnly()

    def voice_capture_active(self):
        return getattr(self.voice, "session", None) is not None

    def receive_voice(self, text):
        if not text.strip() or self.store.closed:
            return
        try:
            if self.source_id is None and not self._editing_voice:
                self.source_id = self.store.create_source(text, memo=self.memo.text(), voice=True)
            elif (self.source_id is not None and not self._editing_voice
                  and self.store.append_source(self.source_id, text, voice=True)):
                pending_memo = self.memo.text()
                self.reload()
                self.memo.setText(pending_memo)
                self.updated.emit()
                self.message.setText("받아쓰기를 저장했습니다. 교정한 뒤 보관할 수 있습니다.")
                return
            else:
                self.store.create_source(text, voice=True)
                self.updated.emit()
                self.message.setText("받아쓰기를 별도 미처리 자료로 저장했습니다.")
                return
        except (DatabaseError, OSError, ValueError, RuntimeError) as error:
            self.message.setText(f"받아쓰기를 저장하지 못했습니다. {error}")
            return
        self.reload()
        self.updated.emit()
        self.message.setText("받아쓰기를 저장했습니다. 교정한 뒤 보관할 수 있습니다.")

    def edit_voice(self):
        from PySide6.QtWidgets import QInputDialog

        if (not self.source_id or self.voice_capture_active() or self.attachment_job is not None
                or self._editing_voice):
            return
        ident = self.source_id
        record = self.store.source(ident)
        if not record or record["state"] != "pending" or record["has_receipt"] or not record["voice_segments"]:
            return
        segments = record["voice_segments"]
        labels = [f"받아쓰기 {index}" for index in range(1, len(segments) + 1)]
        self._editing_voice = True
        try:
            if len(segments) == 1:
                selected = segments[0]
            else:
                chosen, ok = QInputDialog.getItem(self, "받아쓰기 교정", "교정할 받아쓰기를 선택하세요.",
                                                 labels, len(labels) - 1, False)
                if not ok:
                    return
                selected = segments[labels.index(chosen)]
            corrected, ok = QInputDialog.getMultiLineText(self, "받아쓰기 교정",
                                                         "받아쓴 본문을 수정하세요.", selected["text"])
            if not ok or self.source_id != ident or self.store.closed:
                return
            if not self.store.correct_voice_input(ident, selected["ordinal"], corrected,
                                                  expected_revision=record["revision"]):
                self.reload()
                self.message.setText("자료가 변경됐습니다. 자료를 다시 확인하세요.")
                return
        except (DatabaseError, OSError, ValueError, RuntimeError) as error:
            self.message.setText(str(error))
            return
        finally:
            self._editing_voice = False
        pending_memo = self.memo.text()
        self.reload()
        self.memo.setText(pending_memo)
        self.updated.emit()
        self.message.setText("교정한 받아쓰기를 저장했습니다.")

    def add(self, text="", images=(), documents=(), *, attachment_paths=None):
        try:
            record = self.store.source(self.source_id) if self.source_id else None
            if record and record["state"] != "pending":
                raise ValueError("이미 정리 중인 자료입니다. 새 빠른 입력에서 추가하세요.")
            if self.source_id:
                self.save_memo()
                if not self.store.append_source(self.source_id, text, images, documents=documents,
                                                attachment_paths=attachment_paths):
                    raise ValueError("자료가 변경되었습니다. 다시 여세요.")
            else:
                self.source_id = self.store.create_source(text, images, self.memo.text(), documents=documents,
                                                          attachment_paths=attachment_paths)
        except DatabaseError:
            self.message.setText("자료를 저장하지 못했습니다. 데이터베이스 상태를 확인하세요.")
            return False
        except (OSError, ValueError, RuntimeError) as exc:
            self.message.setText(str(exc))
            return False
        self.reload()
        self.updated.emit()
        return True

    def eventFilter(self, watched, event):
        # A focused QLineEdit takes the standard paste shortcut before QShortcut.
        # Keep its ordinary text editing, but use the capture path for files, an image or text that cannot fit.
        kind = event.type()
        if kind == QEvent.Type.KeyPress and event.matches(QKeySequence.StandardKey.Paste):
            mime = QApplication.clipboard().mimeData()
            what, value = self._clip(mime) if mime is not None else ("none", None)
            if what in ("files", "image") or (what == "text" and self._overflow(watched, value)):
                self.paste()
                return True
        elif kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return self._drag_event(event, watched in (self.typed, self.typed.viewport(), self.memo))
        elif kind == QEvent.Type.DragLeave:
            self._set_dropping(False)
        return super().eventFilter(watched, event)

    def dragEnterEvent(self, event):
        self._drag_event(event)

    def dragMoveEvent(self, event):
        self._drag_event(event)

    def dragLeaveEvent(self, event):
        self._set_dropping(False)

    def dropEvent(self, event):
        self._drag_event(event)

    def _set_dropping(self, on):
        if self.property("dropping") != on:
            self.setProperty("dropping", on)
            self._source_card.setProperty("dropping", on)
            self._source_card.style().unpolish(self._source_card)
            self._source_card.style().polish(self._source_card)

    def _drag_event(self, event, line_edit=False):
        """Files (and text outside the entry boxes, which take text themselves) dropped on the window follow the paste path."""
        mime = event.mimeData()
        files = self._local_files(mime)
        text = "" if files or line_edit or not mime.hasText() else mime.text()
        if not files and not text.strip():
            return False
        event.setDropAction(Qt.DropAction.CopyAction)
        event.accept()
        if event.type() == QEvent.Type.Drop:
            self._set_dropping(False)
            if files:
                self._attach_paths(files)
            else:
                self.add(text=text)
        else:
            self._set_dropping(True)
        return True

    @staticmethod
    def _local_files(mime):
        return [Path(url.toLocalFile()) for url in mime.urls() if url.isLocalFile()] if mime.hasUrls() else []

    @classmethod
    def _clip(cls, mime):
        """What a paste takes: ("text", str) when real text exists, else ("files", [Path]), ("image", None) or ("none", None)."""
        text = mime.text() if mime.hasFormat("text/plain") else ""
        if text.strip():
            return "text", text
        files = cls._local_files(mime)
        if files:
            return "files", files
        if mime.hasImage():
            return "image", None
        return ("text", mime.text()) if mime.hasText() else ("none", None)

    @staticmethod
    def _multiline(text):
        return "\n" in text.replace("\r", "\n").strip()

    def _overflow(self, field, text):
        """The limit notice when ``text`` pasted into the focused entry box would not fit (otherwise it is cut silently)."""
        limit, label = (MAX_SOURCE_TEXT, "원문") if field is self.typed else (MAX_MEMO, "메모") if field is self.memo else (0, "")
        if not limit:
            return ""
        try:
            _bounded(field.text() + text, limit, label)
        except ValueError as problem:
            return str(problem)
        return ""

    def paste(self):
        mime = QApplication.clipboard().mimeData()
        if mime is None:
            return
        what, value = self._clip(mime)
        field = self.typed if self.typed.hasFocus() else (self.memo if self.memo.hasFocus() else None)
        if what == "text" and field is not None:
            if problem := self._overflow(field, value):
                self.message.setText(problem)
            else:
                field.insert(value)
        elif what == "files":
            self._attach_paths(value)
        elif what == "image":
            data = QByteArray()
            buffer = QBuffer(data)
            buffer.open(QIODevice.OpenModeFlag.WriteOnly)
            if QApplication.clipboard().image().save(buffer, "PNG"):
                self.add(images=[("image/png", bytes(data))])
        elif what == "text":
            self.add(text=value)

    def attach(self):
        from .documents import DOCUMENT_SUFFIXES

        if self.attachment_job is not None:
            return
        patterns = " ".join(f"*{suffix}" for suffix in sorted(DOCUMENT_SUFFIXES | {".png", ".jpg", ".jpeg"}))
        paths, _ = QFileDialog.getOpenFileNames(self, "원본 선택", "", f"지원 형식 ({patterns});;모든 파일 (*.*)")
        if paths:
            self._attach_paths(list(map(Path, paths)))

    def _attach_paths(self, paths):
        from .documents import DOCUMENT_SUFFIXES
        from .qt_attachment_loader import IMAGE_SUFFIXES, AttachmentIntake

        if self.attachment_job is not None:
            self.message.setText("앞서 고른 파일을 읽는 중입니다. 끝난 뒤 추가하세요.")
            return
        supported = DOCUMENT_SUFFIXES | set(IMAGE_SUFFIXES)
        usable = tuple(path for path in paths if path.suffix.lower() in supported)
        refused = [f"{path.name} · 지원하지 않는 형식입니다." for path in paths if path.suffix.lower() not in supported]
        if not usable:
            self.message.setText("\n".join([*refused, "지원 형식: " + " ".join(sorted(supported))]))
            return
        job = self.attachment_job = AttachmentIntake(self, usable)
        job.notices.extend(refused)
        job.total = len(paths)
        job.loaded.connect(lambda path, kind, payload, failure: self._attachment_loaded(job, path, kind, payload, failure),
                           Qt.QueuedConnection)
        self.attach_button.setEnabled(False)
        self.message.setText("선택한 파일을 읽고 있습니다.")
        job.read_next()

    def _attachment_loaded(self, job, path, kind, payload, error):
        if job is not self.attachment_job or self.store.closed:
            return
        if not error:
            arguments = {"images": [payload]} if kind == "image" else {"documents": [payload]}
            if self.add(**arguments, attachment_paths={(kind, 0): path}):
                job.saved += 1
                if kind == "document" and payload["status"] != "extracted":
                    job.notices.append(f"{path.name} · {payload['detail']}")
            else:
                error = self.message.text()
        if error:
            job.notices.append(error if error.startswith("같은 파일이 이미 있습니다") else f"{path.name} · {error}")
        job.index += 1
        if job.index < len(job.paths):
            job.read_next()
            return
        summary = f"파일 {job.saved}개 저장"
        if job.saved < job.total:
            summary += f" · {job.total - job.saved}개 미저장"
        self.attachment_job = None
        self.attach_button.setEnabled(True)
        self.message.setText("\n".join([summary, *job.notices]))
        job.deleteLater()

    def dismiss(self):
        if self.sync_source_state():
            return
        if (self.source_id and self.attachment_job is None
                and not self.voice_capture_active() and not self._editing_voice
                and QMessageBox.question(self, "처리 제외", "이 자료를 처리 대기열에서 제외할까요?") == QMessageBox.Yes):
            self.store.dismiss_source(self.source_id)
            self.updated.emit()
            self.accept()

    def inspect(self, *, selected_positions=None):
        from .qt_details import source_view
        from .operations import confirm_key, header_document_fields, matches, link_source
        from .source_corrections import apply_source_correction, has_correction_text, preview_source_correction
        from PySide6.QtWidgets import QComboBox
        record = self.store.source(self.source_id)
        if not record:
            return
        dialog = QDialog(self)
        dialog.resize(630, 600)
        dialog.setWindowTitle("원본·공문 정보")
        layout = QVBoxLayout(dialog)
        layout.addWidget(source_view(record, self.store, on_relink=lambda: (self.reload(), dialog.reject())), 1)
        key = self.store._connection.execute("SELECT number,sender,issued FROM source_document_keys WHERE request_id=?", (self.source_id,)).fetchone()
        # 공문 정보 is optional (it only helps find the same 공문 again): folded away unless the user opens it.
        header = None if key else header_document_fields([record["input"], *(d["extracted_text"] or "" for d in record["documents"])])
        info_toggle = QToolButton()
        info_toggle.setObjectName("inspect.documentToggle")
        info_toggle.setCheckable(True)
        info_toggle.setToolButtonStyle(Qt.ToolButtonTextOnly)
        info_toggle.setAccessibleName("공문 정보 (선택)")
        info_toggle.setToolTip("같은 공문이 다시 들어왔을 때 찾거나 정정 공문의 마감을 반영하려면 공문번호·발신처·시행일을 확인해 두세요.")
        info_toggle.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
        layout.addWidget(info_toggle)
        info = QWidget()
        info.setObjectName("inspect.documentInfo")
        info_layout = QVBoxLayout(info)
        info_layout.setContentsMargins(0, 0, 0, 0)
        fields = QFormLayout()
        inputs = []
        for idx, (title, name) in enumerate((("공문번호","number"),("발신처","sender"),("시행일","issued"))):
            field = QLineEdit(key[idx] if key else header[idx] if header else record.get("suggested_" + name) or "")
            field.setAccessibleName(title)
            fields.addRow(title, field)
            inputs.append(field)
        info_layout.addLayout(fields)
        info.setVisible(False)

        def sync_info(opened):
            state = "확인됨" if key else "원문 머리글에서 채움" if header else ""
            info_toggle.setText("공문 정보 (선택)" + (f" · {state}" if state else "") + (" · 접기" if opened else " · 펼치기"))
            info.setVisible(opened)
        info_toggle.toggled.connect(sync_info)
        sync_info(False)
        layout.addWidget(info)
        choices = QComboBox()
        def refresh_matches():
            choices.clear()
            linked = {r["id"]: r for r in matches(self.store, self.source_id)}
            for task in sorted(self.store.tasks(), key=lambda t: t["id"] not in linked):
                choices.addItem(("공문 일치 · " if task["id"] in linked else "") + task["title"], task["id"])
                if match := linked.get(task["id"]):
                    choices.setItemData(choices.count() - 1, f"{match['reason']} · 연결된 원본 #{match['source_id']}", Qt.ToolTipRole)
        def save_key():
            try:
                confirm_key(self.store, self.source_id, *(field.text() for field in inputs))
                refresh_matches()
            except ValueError as exc:
                QMessageBox.information(dialog, "공문 정보", str(exc))
        info_layout.addWidget(button("공문 정보 확인", save_key))
        refresh_matches()
        choices.setAccessibleName("연결할 기존 업무")
        layout.addWidget(choices)
        proposal_choice = QComboBox()
        proposal_choice.setAccessibleName("연결할 제안")
        proposals = [proposal for proposal in record["proposals"] if not proposal["approved"] and
                     (selected_positions is None or proposal["position"] in selected_positions)]
        if len(proposals) > 1:
            proposal_choice.addItem("연결할 제안을 선택하세요", None)
        for proposal in proposals:
            proposal_choice.addItem(proposal["title"], proposal["position"])
        if record["proposals"]:
            layout.addWidget(proposal_choice)

        def link():
            task = choices.currentData()
            position = proposal_choice.currentData()
            if task is None or (record["proposals"] and position is None):
                return
            prompt = (f"‘{proposal_choice.currentText()}’ 제안의 원본을 ‘{choices.currentText()}’ 업무에 연결할까요?"
                      if position is not None else f"‘{choices.currentText()}’ 업무에 이 원본을 연결할까요?")
            if QMessageBox.question(dialog, "원본 연결", prompt, QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            try:
                link_source(self.store, self.source_id, task, position)
            except ValueError as exc:
                QMessageBox.information(dialog,"원본 연결",str(exc))
                return
            self.updated.emit()
            dialog.accept()
            self.reload()
            if self.store.source(self.source_id)["state"] == "approved":
                self.accept()
        connect_source = button("선택 업무에 원본 연결", link)

        def correct():
            try:
                approval = preview_source_correction(self.store, self.source_id, choices.currentData(), proposal_choice.currentData())
                if approval is None:
                    raise ValueError("정정 표현과 새 마감이 원문에서 확인되고, 공문과 업무명이 일치하는 미완료 업무를 선택하세요.")
                def deadline(day, clock):
                    return f"{day} {clock}" if clock else f"{day} (시각 미명시)"
                message = (f"{approval.title}\n{deadline(approval.before, approval.before_clock)} → "
                           f"{deadline(approval.after, approval.after_clock)}\n\n원문 근거 · {approval.evidence}")
                prompt = QMessageBox(QMessageBox.Question, "정정 공문의 마감 반영", message,
                                     QMessageBox.Yes | QMessageBox.No, dialog)
                prompt.setTextFormat(Qt.TextFormat.PlainText)
                prompt.setDefaultButton(QMessageBox.No)
                if prompt.exec() != QMessageBox.Yes:
                    return
                transaction = apply_source_correction(self.store, approval)
            except (OSError, ValueError, DatabaseError) as error:
                QMessageBox.information(dialog, "정정 공문의 마감 반영", str(error))
                return
            owner = self.parentWidget()
            if transaction and owner is not None and hasattr(owner.window(), "offer_task_undo"):
                owner.window().offer_task_undo(transaction)
            self.updated.emit()
            dialog.accept()
            self.reload()
            if self.store.source(self.source_id)["state"] == "approved":
                self.accept()

        correction = button("정정 공문의 마감 반영…", correct)
        correction.setVisible(record["state"] == "ready" and bool(proposals) and has_correction_text(self.store, self.source_id))

        def sync_link():
            connect_source.setEnabled(record["state"] in ("ready", "pending") and choices.currentData() is not None and
                                      (not record["proposals"] or proposal_choice.currentData() is not None))
            correction.setEnabled(choices.currentData() is not None and proposal_choice.currentData() is not None)

        choices.currentIndexChanged.connect(sync_link)
        proposal_choice.currentIndexChanged.connect(sync_link)
        sync_link()
        layout.addWidget(connect_source)
        layout.addWidget(correction)
        dialog.exec()

    def _duplicates(self):
        from .operations import matches

        return matches(self.store, self.source_id) if self.source_id else []

    def _annual_choice(self, title, due, position, *, category=None, clock=None):
        from PySide6.QtWidgets import QInputDialog
        from .annual_intake import options

        candidates = options(self.store, self.source_id, title, due, category, position, clock)
        if not candidates:
            return True, None
        clear = [item for item in candidates if item["clear"]]
        if len(clear) == 1:
            return True, clear[0]["token"]
        choices = ["연결 방식을 선택하세요", "새 업무로 등록"]
        for item in candidates:
            previous = item["existing_due"]
            if previous and item["existing_time"]:
                previous += " " + item["existing_time"]
            caption = f"{item['year']}년 · {item['title']} · {item['category'] or '구분 없음'}"
            caption += f" · 준비 {item['preparation']}"
            if previous:
                changed = " ".join(filter(None, (due, clock))) or previous
                caption += f" · 실제 기한 {previous} → {changed}"
            choices.append(caption)
        label = f"{title}의 연간 예상 업무 연결을 확인하세요."
        selected, applied = QInputDialog.getItem(self, "연간 예상 업무 연결", label, choices, 0, False)
        if not applied or selected == choices[0]:
            return False, None
        if selected == choices[1]:
            return True, None
        return True, candidates[choices.index(selected) - 2]["token"]

    def _confirm_registration(self, text, *, selected_positions, ordinary_confirmation=True):
        duplicates = self._duplicates()
        if not duplicates:
            return not ordinary_confirmation or QMessageBox.question(
                self, "선택 업무 등록", text, QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
            ) == QMessageBox.Yes
        dialog = QMessageBox(self)
        dialog.setWindowTitle("공문 중복 후보 확인")
        dialog.setTextFormat(Qt.PlainText)
        shown = "\n".join(f"• {candidate['title']}" for candidate in duplicates[:5])
        dialog.setText(f"공문번호·발신처·시행일이 일치하는 기존 업무 {len(duplicates)}건\n{shown}")
        dialog.setInformativeText(text)
        link = dialog.addButton("기존 업무에 연결…", QMessageBox.ActionRole)
        create = dialog.addButton("새 업무로 등록", QMessageBox.AcceptRole)
        back = dialog.addButton("돌아가기", QMessageBox.RejectRole)
        dialog.setDefaultButton(back)
        dialog.exec()
        if dialog.clickedButton() is link:
            self.inspect(selected_positions=selected_positions)
        return dialog.clickedButton() is create

    def manual_task(self):
        if self.sync_source_state():
            return
        typed = bool(self.typed.text().strip())
        if (self.voice_capture_active() or self._editing_voice
                or self.attachment_job is not None or not self.commit_typed()):
            return
        record = self.store.source(self.source_id) if self.source_id else None
        # An old build may have left unapproved AI proposals on the source; a manual registration uses the first one.
        leftovers = [p for p in (record["proposals"] if record else ()) if not p.get("approved")]
        proposal = leftovers[0] if leftovers else {}
        pos = proposal.get("position") if proposal else None
        first_line = next((line.strip() for line in (record["input"] if record else "").splitlines() if line.strip()), "")
        source_text = "\n".join([record["input"] or "", *(d["extracted_text"] or "" for d in record.get("documents", ()))]) if record else ""
        fields = manual_fields(self, proposal.get("title") or " ".join(first_line.split())[:200],
                               proposal.get("due_date") if proposal.get("date_grounded") else None, source_text)
        if fields:
            title, due = fields[:2]
            extra = getattr(fields, "extra", {})
            if self.source_id:
                if not self._confirm_registration("\n".join(filter(None, (title, due))),
                                                  selected_positions=(pos,) if pos is not None else (),
                                                  ordinary_confirmation=False):
                    return
                keep_going, annual = self._annual_choice(title, due, pos)
                if not keep_going:
                    return
                try:
                    added = self.store.register_source_manually(
                        self.source_id, title, due, position=pos, annual_choice=annual, **extra,
                    )
                except ValueError as exc:
                    self.message.setText(str(exc))
                    return
                if not added:
                    self.message.setText("이 자료는 이미 등록되었거나 다른 곳에서 처리되었습니다. 입력함에서 확인하세요.")
                    self.sync_source_state()
                    return
            else:
                self.store.add_manual(title, due, **extra)
            self.updated.emit()
            self.accept()
        elif typed and self.source_id:
            self.message.setText("입력한 글은 미처리 자료함에 저장했습니다.")

    def reject(self):
        if self.attachment_job is not None:
            self.attachment_job.deleteLater()
            self.attachment_job = None
            self.attach_button.setEnabled(True)
        kept_text = bool(self.typed.text().strip())
        saved = self.commit_typed()
        if saved:
            try:
                self.save_memo()
            except (DatabaseError, ValueError):
                saved = False
            if saved and kept_text:  # closing is not cancelling: the text is now an inbox item, and the user is told so
                owner = self.parent()
                if owner is not None and hasattr(owner, "statusBar"):
                    owner.statusBar().showMessage("입력한 글을 입력함에 보관했습니다.", 10000)
                    owner.statusBar().show()
        if not saved:
            box = QMessageBox(QMessageBox.Question, "저장하지 못한 글", "저장하지 못한 글이 있습니다. 버리고 닫을까요?",
                              QMessageBox.Discard | QMessageBox.Cancel, self)
            box.button(QMessageBox.Discard).setText("버리고 닫기")
            box.button(QMessageBox.Cancel).setText("취소")
            box.setDefaultButton(QMessageBox.Cancel)
            box.exec()
            if box.clickedButton() is not box.button(QMessageBox.Discard):
                return
        super().reject()
