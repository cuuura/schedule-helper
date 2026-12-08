"""Native capture, local source recovery, and reviewed task registration."""
from __future__ import annotations

import threading
import types
import json
from dataclasses import dataclass, field
from html import escape
from pathlib import Path
from sqlite3 import DatabaseError

from PySide6.QtCore import QBuffer, QByteArray, QEvent, QIODevice, QSize, QTimer, Qt, Signal, Slot
from PySide6.QtGui import QColor, QKeySequence, QPainter, QPen, QShortcut, QPixmap, QTextDocument, QTextOption
from PySide6.QtWidgets import (
    QApplication, QBoxLayout, QCheckBox, QDialog, QFileDialog, QFormLayout, QHBoxLayout,
    QFrame, QLabel, QLineEdit, QListView, QListWidget, QListWidgetItem, QMessageBox, QPushButton,
    QScrollArea, QSizePolicy, QStyle, QStyledItemDelegate, QStyleOptionViewItem, QTextBrowser, QVBoxLayout, QWidget,
)

from .claude import ClaudeError, build_source_prompt, disable_ai_for_session, session_block_reason
from .attachments import describe_files
from .display_text import current_day, schedule_from_iso
from .deadline_evidence import requires_date_confirmation
from .transmission import TransmissionError, authorize
from .desktop_store import MAX_MEMO, MAX_SOURCE_TEXT, _bounded
from .ai_selection import CLAUDE, CODEX, SELECTION_CHANGED, codex_diagnostic_notice, engine_label, engine_problem, selection_snapshot
from . import ai_trace


def button(label, action, primary=False):
    widget = QPushButton(label)
    widget.setProperty("primary", primary)
    widget.clicked.connect(action)
    return widget


def fit_window_to_screen(window, screen=None):
    screen = screen or window.screen()
    if screen is None:
        return
    area = screen.availableGeometry()
    # Platform frame/title bar measurements can still be empty on first show.
    chrome = window.frameGeometry().size() - window.size()
    width = max(1, area.width() - max(14, chrome.width()))
    height = max(1, area.height() - max(40, chrome.height()))
    window.resize(min(window.width(), width), min(window.height(), height))
    frame = window.frameGeometry()
    window.move(max(area.left(), min(frame.left(), area.right() - frame.width() + 1)),
              max(area.top(), min(frame.top(), area.bottom() - frame.height() + 1)))


class ManualFields(tuple):
    """``(title, due)`` of the manual registration form; ``extra`` holds the optional fields (due_time, category, importance)."""
    extra: dict


def manual_fields(parent, title="", due=""):
    from datetime import date
    from PySide6.QtCore import QDate
    from PySide6.QtWidgets import (QCalendarWidget, QComboBox, QDialogButtonBox, QMenu, QToolButton,
                                   QWidgetAction)
    from .relative_dates import parse_typed_date
    from .task_semantics import IMPORTANCE_LABELS
    store = getattr(parent, "store", None)
    dialog = QDialog(parent)
    dialog.setWindowTitle("직접 등록")
    form = QFormLayout(dialog)
    name = QLineEdit(title)
    name.setMinimumWidth(320)
    name.setMaxLength(200)
    deadline = QLineEdit(due or "")
    deadline.setObjectName("manual.due")
    deadline.setPlaceholderText("2027-01-05 · 1/5 · 2027년 1월 5일 · 기한이 없으면 비워 두세요")
    form.addRow("업무명", name)
    date_row = QHBoxLayout()
    date_row.addWidget(deadline)
    picker = QToolButton()
    picker.setText("달력")
    picker.setAccessibleName("마감일 달력 열기")
    menu = QMenu(picker)
    calendar = QCalendarWidget()
    calendar_action = QWidgetAction(menu)
    calendar_action.setDefaultWidget(calendar)
    menu.addAction(calendar_action)
    def set_day(day):
        deadline.setText(day.toString("yyyy-MM-dd"))
        menu.close()
    def show_day():
        parsed = parse_typed_date(deadline.text(), current_day())
        selected = QDate(parsed[0].year, parsed[0].month, parsed[0].day) if parsed else QDate()
        calendar.setSelectedDate(selected if selected.isValid() else QDate.currentDate())
    calendar.clicked.connect(set_day)
    calendar.activated.connect(set_day)
    menu.aboutToShow.connect(show_day)
    picker.setMenu(menu)
    picker.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    date_row.addWidget(picker)
    form.addRow("실제 마감", date_row)
    clock_row = QWidget()  # inside a holder, so the form's own direct children stay the title and date fields
    clock_layout = QHBoxLayout(clock_row)
    clock_layout.setContentsMargins(0, 0, 0, 0)
    clock = QLineEdit()
    clock.setObjectName("manual.dueTime")
    clock.setAccessibleName("마감 시각")
    clock.setPlaceholderText("HH:MM · 선택")
    clock.setMaximumWidth(120)
    clock_layout.addWidget(clock)
    clock_layout.addStretch()
    form.addRow("마감 시각", clock_row)
    category = QComboBox()
    category.setObjectName("manual.category")
    category.setAccessibleName("업무 구분")
    category.addItem("미분류", "")
    for row in store.categories() if store is not None else ():
        category.addItem(row["name"], row["name"])
    form.addRow("업무 구분", category)
    importance = QComboBox()
    importance.setObjectName("manual.importance")
    importance.setAccessibleName("중요도")
    importance.addItems(IMPORTANCE_LABELS)
    form.addRow("중요도", importance)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Save).setText("등록")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    error = QLabel()
    form.addRow(error)
    chosen = {}
    def submit():
        from .desktop_store import _title
        try:
            _title(name.text())
        except ValueError as problem:
            error.setText(str(problem))
            return
        value = deadline.text().strip()
        today = current_day()
        parsed = parse_typed_date(value, today) if value else None
        if value and parsed is None:
            error.setText("마감일을 YYYY-MM-DD 형식으로 입력하세요. (2027년 1월 5일, 2027/1/5, 1/5도 됩니다)")
            return
        day, assumed_year = parsed if parsed else (None, False)
        if day:
            if not today.year - 1 <= day.year <= today.year + 5:
                error.setText(f"마감일은 {today.year - 1}년부터 {today.year + 5}년 사이로 입력하세요.")
                return
        time_text = clock.text().strip()
        if time_text:
            from .operations import FieldError, field_clock
            try:
                field_clock(time_text, "cutoff", "마감 시각")
            except FieldError as problem:
                error.setText(str(problem))
                return
            if day is None:
                error.setText("마감 시각과 함께 마감 날짜를 입력하세요.")
                return
        if day and day < today:
            asked = (f"{day.month}월 {day.day}일을 올해({day.year}년)로 읽었는데 이미 지난 날짜입니다. 이대로 등록할까요?"
                     if assumed_year else "이미 지난 날짜입니다. 이대로 등록할까요?")
            if QMessageBox.question(dialog, "직접 등록", asked, QMessageBox.Yes | QMessageBox.No,
                                    QMessageBox.No) != QMessageBox.Yes:
                return
        if store is not None and store.find_duplicate_task(name.text(), day.isoformat() if day else None) and \
                QMessageBox.question(dialog, "직접 등록", "같은 업무가 이미 있습니다 · 그래도 등록할까요?",
                                     QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        chosen["due"] = day.isoformat() if day else None
        error.setText("")
        dialog.accept()
    actions.accepted.connect(submit)
    actions.rejected.connect(dialog.reject)
    form.addRow(actions)
    if dialog.exec() == QDialog.Accepted:
        result = ManualFields((name.text().strip(), chosen["due"]))
        result.extra = {"due_time": clock.text().strip() or None, "category": category.currentData() or None,
                        "importance": importance.currentIndex()}
        return result
    return None


def heading(text):
    label = QLabel(text)
    label.setObjectName("heading")
    return label


_REVIEW_ROLE = Qt.ItemDataRole.UserRole + 1
_DATE_CONFIRM_ROLE = Qt.ItemDataRole.UserRole + 2
_QUICK_INPUT_STYLE = """
QDialog#quickInput {background:#f4f7fb;color:#172b43;}
QScrollArea#quickViewport {border:0;}
QWidget#quickCanvas {background:#f4f7fb;}
QWidget#quickFooter {background:#f4f7fb;border-top:1px solid #d6e0eb;}
QFrame#quickSource {background:white;border:1px solid #d6e0eb;border-radius:12px;}
QFrame#quickSource[dropping="true"] {background:#eef5fc;border:2px dashed #2f6fb5;}
QLabel#quickSourceTitle {color:#203b59;font-size:12pt;font-weight:700;}
QLabel#quickSection {color:#243e59;font-size:11pt;font-weight:700;}
QLabel#quickSourceMeta, QLabel#quickEvidence {color:#475e76;}
QLabel#quickDuplicate {color:#684707;}
QLabel#quickNotice {color:#435971;padding:3px 0;}
QTextBrowser#quickOriginal {background:#f7f9fc;border:1px solid #dce5ef;border-radius:8px;padding:5px;}
QListWidget#quickResults {background:transparent;border:0;padding:0;}
QListWidget#quickResults::item {background:transparent;border:0;padding-left:8px;}
QListWidget#quickResults::indicator {width:16px;height:16px;}
QScrollArea#quickImages {background:transparent;border:0;}
QWidget#quickImageStrip {background:white;}
QLabel#quickThumb {background:#eff4fa;border:1px solid #d3dfec;border-radius:6px;}
"""


class _ReviewCards(QStyledItemDelegate):
    """Paint richer rows while leaving activation and checking to Qt's list view."""

    def _document(self, index, font, width):
        document = QTextDocument()
        document.setDefaultFont(font)
        document.setDocumentMargin(0)
        wrap = QTextOption()
        wrap.setWrapMode(QTextOption.WrapMode.WrapAtWordBoundaryOrAnywhere)
        document.setDefaultTextOption(wrap)
        title, date_state, cautious, details = index.data(_REVIEW_ROLE)
        status_color = "#72500f" if cautious else "#254a75"
        lines = [
            f'<p style="margin:0 0 5px;color:#162e47;font-size:12pt;font-weight:700">{escape(title)}</p>',
            f'<p style="margin:0;color:{status_color};font-weight:700">{escape(date_state)}</p>',
        ]
        for value, evidence in details:
            color = "#52667c" if evidence else "#273e57"
            top = 2 if evidence else 6
            lines.append(f'<p style="margin:{top}px 0 0;color:{color}">{escape(value)}</p>')
        document.setHtml("".join(lines))
        document.setTextWidth(width)
        return document

    def _content_inset(self, option, style):
        indicator = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, option, option.widget)
        return max(30, indicator.right() - option.rect.left() + 16)

    def sizeHint(self, option, index):
        view = self.parent()
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        width = max(1, view.viewport().width() - self._content_inset(opt, view.style()) - 15)
        body = self._document(index, opt.font, width)
        return QSize(0, max(62, int(body.size().height() + 26)))

    def paint(self, painter, option, index):
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        style = opt.widget.style() if opt.widget else QApplication.style()
        selected = bool(opt.state & QStyle.StateFlag.State_Selected)
        focused = bool(opt.state & QStyle.StateFlag.State_HasFocus)
        checked = opt.checkState == Qt.CheckState.Checked
        inset = self._content_inset(opt, style)
        painter.save()
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor("#2e6199" if focused else "#a8c5e3" if checked else "#d6e0eb")))
        painter.setBrush(QColor("#eaf3ff" if selected or checked else "#ffffff"))
        painter.drawRoundedRect(opt.rect.adjusted(0, 0, -1, -1), 9, 9)
        indicator = style.subElementRect(QStyle.SubElement.SE_ItemViewItemCheckIndicator, opt, opt.widget)
        painter.setPen(QPen(QColor("#245991" if checked else "#778fa9")))
        painter.setBrush(QColor("#245991" if checked else "#ffffff"))
        painter.drawRoundedRect(indicator.adjusted(0, 0, -1, -1), 3, 3)
        if checked:
            x, y = indicator.left(), indicator.top()
            check_pen = QPen(QColor("#ffffff"), 2)
            check_pen.setCapStyle(Qt.PenCapStyle.RoundCap)
            painter.setPen(check_pen)
            painter.drawLine(x + 4, y + 8, x + 7, y + 11)
            painter.drawLine(x + 7, y + 11, x + 12, y + 5)
        painter.translate(opt.rect.left() + inset, opt.rect.top() + 11)
        self._document(index, opt.font, max(1, opt.rect.width() - inset - 15)).drawContents(painter)
        painter.restore()


RUNNING_MESSAGE = "분석 중 · 이 자료는 백그라운드에서 분석하고 있습니다. 끝나면 결과를 알려 드립니다."


@dataclass(frozen=True)
class _AnalysisAttempt:
    source_id: int
    revision: int
    review_mode: int
    cancel: threading.Event
    selection: tuple[str | None, str | None]
    habit_defaults: tuple[int | None, str | None, str | None, str | None] | None = None
    source_attempt: threading.Event = field(default_factory=threading.Event)
    engine_override: bool = False
    trace: object = None


def report_analysis(store, attempt, status, *, received=False, error=None, registered_count=None):
    from .ai_diagnostics import record, record_attempt

    observed = not attempt.engine_override and attempt.selection[0] in (CLAUDE, CODEX)
    sent = attempt.source_attempt.is_set() if observed else None
    phase = None
    if status == "storage_failed":
        phase = "storage"
    elif status == "complete":
        phase = "complete"
    elif received:
        phase = "validation"
    elif observed:
        phase = "response" if sent else "preflight"
    record(store, attempt.selection[0], "analysis", status=status, phase=phase,
           source_attempted=sent, receipt_received=received,
           cli_version=getattr(error, "cli_version", None), isolation_check=getattr(error, "isolation_check", None),
           registered_count=registered_count, rejected_name=attempt.trace.rejected_name)
    attempt.trace.version(getattr(error, "cli_version", None))
    attempt.trace.mark("done")
    record_attempt(store, attempt.trace, outcome=status, source_attempted=sent,
                   isolation_check=getattr(error, "isolation_check", None))


def finish_analysis(store, attempt, raw, error):
    """The single completion handler of an analysis: save, replay and auto-register the response, report it.

    Runs without any window; returns an AnalysisOutcome that dialogs and the workspace present."""
    from .background_analysis import AnalysisOutcome

    source = attempt.source_id
    if attempt.cancel.is_set():
        report_analysis(store, attempt, "cancelled", received=raw is not None)
        return AnalysisOutcome(attempt, source, "cancelled", "분석을 취소했습니다. 원본은 미처리 자료함에 남아 있습니다.")
    if selection_snapshot(store) != attempt.selection:
        return AnalysisOutcome(attempt, source, "stale", SELECTION_CHANGED)
    if error:
        from .codex_registration import CodexRegistrationError
        if isinstance(error, CodexRegistrationError):
            disable_ai_for_session(error.code, isolation_check=error.isolation_check, engine=CODEX,
                                   cli_version=error.cli_version)
        report_analysis(store, attempt, getattr(error, "code", "failed"), error=error)
        store.mark_analysis_failed(source, attempt.revision)
        blocked = session_block_reason()
        return AnalysisOutcome(attempt, source, "failed", blocked or str(error), diagnostics=True,
                               connection=not blocked)
    try:
        from .command_store import registration_review_mode

        review_mode = attempt.review_mode if (session_block_reason() is None and
                                              attempt.review_mode == registration_review_mode(store)) else 0
        if not store.save_receipt(source, raw, expected_revision=attempt.revision, review_mode=review_mode,
                                  habit_defaults=attempt.habit_defaults, codex_wire=attempt.selection[0] == CODEX):
            raise ValueError("원본이 변경되어 응답을 적용할 수 없습니다.")
        replay = store.replay_receipt(source)
        if replay == "no_proposals":
            raise ClaudeError("no_proposals")
        if replay != "applied":
            if replay == "rejected":
                disable_ai_for_session("invalid_response")
                raise ClaudeError("invalid_response", session_block_reason())
            raise ValueError("원본이 변경되어 응답을 적용할 수 없습니다.")
        from .operations import apply_auto
        added = apply_auto(store, source)
        record = store.source(source)
        pending = sum(not p.get("approved") for p in record["proposals"]) if record and record["state"] == "ready" else 0
        attempt.trace.response(raw, wire=attempt.selection[0] == CODEX)
        attempt.trace.set_results(registered=added, review=pending)
        report_analysis(store, attempt, "review_pending" if pending else "complete", received=True, registered_count=added)
        return AnalysisOutcome(attempt, source, "registered" if added else "review" if pending else "no_action",
                               added=added, pending=pending)
    except (ValueError, RuntimeError, DatabaseError) as exc:
        report_analysis(store, attempt, getattr(exc, "code", "storage_failed"), received=raw is not None, error=exc)
        return AnalysisOutcome(attempt, source, "error", str(exc), diagnostics=True)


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


class QuickInput(QDialog):
    source_attempt_started = Signal(object)
    updated = Signal()
    analysis_changed = Signal()
    connection_requested = Signal()

    def __init__(self, store, parent=None, source_id=None, analyze=None, voice=None, open_chat=None, analyses=None):
        super().__init__(parent)
        self.store = store
        # With a shared manager (the desktop) [AI 분석] hands the work over and closes this window; on its own the
        # dialog keeps the analysis in view and finishes it itself.
        self._background = analyses is not None
        if analyses is None:
            from .background_analysis import AnalysisManager
            analyses = AnalysisManager(store, finish_analysis, self)
        self.analyses = analyses
        analyses.completed.connect(self._analysis_completed)
        self.source_id = source_id
        self._context_source_id = source_id
        self._context_selection = None
        self._restoring_context = False
        self.engine = analyze
        self.voice = voice
        self._editing_voice = False
        self.cancel = None
        self.attachment_job = None
        self.last_preview = None
        self.attempt = None
        self._starting = False
        self.setWindowTitle("빠른 입력 · 업무 비서")
        self.setObjectName("quickInput")
        self.setStyleSheet(_QUICK_INPUT_STYLE)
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
        if open_chat is not None:
            chat_button = button("AI 대화", open_chat)
            chat_button.setObjectName("quick.chat")
            header.addWidget(chat_button)
        layout.addLayout(header)

        source_card = QFrame()
        source_card.setObjectName("quickSource")
        self._source_card = source_card
        source = self.source_layout = QVBoxLayout(source_card)
        source.setContentsMargins(15, 12, 15, 13)
        source.setSpacing(8)
        toolbar = self.source_toolbar = QHBoxLayout()
        self.setAcceptDrops(True)
        self.paste_button = button("붙여넣기", self.paste)
        self.attach_button = button("파일 추가", self.attach)
        toolbar.addWidget(self.paste_button)
        toolbar.addWidget(self.attach_button)
        toolbar.addStretch()
        self.inspect_button = button("원본·공문 정보", self.inspect)
        self.dismiss_button = button("처리 제외", self.dismiss)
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
        self.source_broken.setStyleSheet("color:#684707;")
        self.attachment_list = QVBoxLayout()
        self.attachment_list.setSpacing(3)
        source.addLayout(self.attachment_list)
        self.thumb_remove_buttons = []
        self.work_groups_button = button("업무 묶음 보기…", self.show_work_groups)
        source.addWidget(self.work_groups_button, alignment=Qt.AlignLeft)

        self.previews = QScrollArea()
        self.previews.setObjectName("quickImages")
        self.previews.setAccessibleName("원본 캡처 목록")
        self.previews.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        self.previews.setWidgetResizable(True)
        self.previews.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.previews.setFixedHeight(112)
        thumbnails = QWidget()
        thumbnails.setObjectName("quickImageStrip")
        self.preview = QHBoxLayout(thumbnails)
        self.preview.setContentsMargins(0, 0, 0, 0)
        self.preview.setSpacing(8)
        self.preview.setAlignment(Qt.AlignLeft)
        self.previews.setWidget(thumbnails)
        source.addWidget(self.previews)
        self.typed = _SourceLineEdit()
        self.typed.setObjectName("quick.originalInput")
        self.typed.setMaxLength(MAX_SOURCE_TEXT)
        self.typed.setPlaceholderText("등록할 일정을 입력한 뒤 Enter")
        self.typed.setAccessibleName("직접 입력할 원문")
        self.typed.installEventFilter(self)
        self.typed.returnPressed.connect(self.submit_typed)
        self.typed.textChanged.connect(self.typed_changed)
        source.addWidget(self.typed)
        self.memo = _SourceLineEdit()
        self.memo.setPlaceholderText("이 자료에 덧붙일 메모")
        self.memo.setAccessibleName("자료 메모")
        self.memo.setMaxLength(MAX_MEMO)
        self.memo.installEventFilter(self)
        source.addWidget(self.memo)
        self.voice_controls = voice.controls(self.receive_voice, self.can_capture_voice, self) if voice is not None else None
        if self.voice_controls is not None:
            source.addWidget(self.voice_controls)
        layout.addWidget(source_card)

        duplicate_row = QHBoxLayout()
        self.duplicate_notice = QLabel()
        self.duplicate_notice.setObjectName("quickDuplicate")
        self.duplicate_notice.setTextFormat(Qt.PlainText)
        self.duplicate_notice.setWordWrap(True)
        self.duplicate_link = button("기존 업무에 연결…", self.inspect)
        duplicate_row.addWidget(self.duplicate_notice, 1)
        duplicate_row.addWidget(self.duplicate_link)
        layout.addLayout(duplicate_row)
        self.undo_button = button("방금 자동 등록 취소", self.undo_registration)
        layout.addWidget(self.undo_button, alignment=Qt.AlignLeft)
        self.content_label = QLabel()
        self.content_label.setObjectName("quickSection")
        layout.addWidget(self.content_label)
        self.original = QTextBrowser()
        self.original.setObjectName("quickOriginal")
        self.original.setAccessibleName("분석할 원문")
        self.original.setOpenExternalLinks(False)
        self.original.setMinimumHeight(96)
        for target in (self.original, self.original.viewport(), self.previews, self.previews.viewport()):
            target.installEventFilter(self)
        layout.addWidget(self.original, 1)
        self.voice_correction = button("받아쓰기 교정…", self.edit_voice)
        layout.addWidget(self.voice_correction, alignment=Qt.AlignLeft)
        self.results = QListWidget()
        self.results.setObjectName("quickResults")
        self.results.setAccessibleName("등록할 업무 제안")
        self.results.setAccessibleDescription("화살표로 이동하고 스페이스로 등록할 업무를 선택합니다.")
        self.results.setResizeMode(QListView.ResizeMode.Adjust)
        self.results.setSpacing(4)
        self.results.setVerticalScrollMode(QListView.ScrollMode.ScrollPerPixel)
        self.results.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.results.setItemDelegate(_ReviewCards(self.results))
        self.results.itemDoubleClicked.connect(self.edit_date)
        self.result_area = QWidget()
        result_layout = QVBoxLayout(self.result_area)
        result_layout.setContentsMargins(0, 0, 0, 0)
        result_layout.addWidget(self.results)
        self.reference_notice = self._source_label(result_layout, "quickSourceMeta")
        self.auto_detail = self._source_label(result_layout, "quickSourceMeta")
        self.dropped_notice = self._source_label(result_layout, "quickNotice")
        self.auto_detail.hide()
        self.dropped_notice.hide()
        result_layout.addStretch()
        result_layout.setStretch(0, 1)
        layout.addWidget(self.result_area, 1)
        self._capture_space = QWidget()
        self._capture_space.setSizePolicy(QSizePolicy.Policy.Minimum, QSizePolicy.Policy.Expanding)
        layout.addWidget(self._capture_space, 1)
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
        self.include_analysis_context = QCheckBox("분류 이름·관련 업무 습관 함께 보내기")
        self.include_analysis_context.setChecked(self.store.get_setting("analysis_context", "1") != "0")
        self.include_analysis_context.toggled.connect(self._remember_analysis_context)
        self.include_analysis_context.toggled.connect(self.refresh_analysis_engine)
        footer_layout.addWidget(self.include_analysis_context, alignment=Qt.AlignmentFlag.AlignLeft)
        actions = QHBoxLayout()
        self.manual = button("직접 등록", self.manual_task)
        self.check_date = button("날짜 확인", self.edit_date)
        self.analyze_button = button("AI 분석", self.start, True)
        self.analyze_button.setObjectName("quick.submit")
        self.cancel_button = button("분석 취소", self.cancel_analysis)
        self.cancel_button.setAccessibleName("진행 중인 분석 취소")
        self.approve_button = button("선택 업무 등록", self.approve, True)
        actions.addWidget(self.manual)
        actions.addStretch()
        for control in (self.cancel_button, self.check_date, self.analyze_button, self.approve_button):
            actions.addWidget(control)
        footer_layout.addLayout(actions)
        self.connection_button = button("AI 연결 설정 열기", lambda: self.connection_requested.emit())
        self.connection_button.hide()
        recovery_actions = QHBoxLayout()
        recovery_actions.addWidget(self.connection_button)
        self.copy_diagnostics = button("진단 정보 복사", self._copy_diagnostics)
        self.copy_diagnostics.hide()
        recovery_actions.addWidget(self.copy_diagnostics)
        recovery_actions.addStretch()
        footer_layout.addLayout(recovery_actions)
        self.confirmed = {}
        self.source_attempt_started.connect(self._show_source_attempt, Qt.ConnectionType.QueuedConnection)
        self._adopt_running_analysis()
        for paste_scope in (content, footer):
            paste_key = QShortcut(QKeySequence.StandardKey.Paste, paste_scope)
            paste_key.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
            paste_key.activated.connect(self.paste)
        self.memo.editingFinished.connect(self.save_memo)
        self.reload()
        needed = canvas.sizeHint().height() + footer.sizeHint().height() + 4  # an empty window opens without a scrollbar
        if needed > self.height():
            self.resize(self.width(), needed)

    @staticmethod
    def _source_label(layout, name):
        label = QLabel()
        label.setObjectName(name)
        label.setTextFormat(Qt.PlainText)
        label.setWordWrap(True)
        layout.addWidget(label)
        return label

    def typed_changed(self):
        engine, _ = selection_snapshot(self.store)
        typed = bool(self.typed.text().strip())
        engine_ready = engine_problem(engine, source_registration=True) is None
        action = "로 등록" if typed else "로 분석"
        self.analyze_button.setText(engine_label(engine) + action if engine_ready else "AI 분석")
        self.analyze_button.setEnabled(not self.cancel and session_block_reason() is None
                                       and engine_ready and bool(self.source_id or typed))

    def _remember_analysis_context(self, checked):
        """The last choice of 분류 이름·관련 업무 습관 함께 보내기 is kept (default on); the transmission prompt still asks."""
        if not self._restoring_context:
            self.store.set_setting("analysis_context", "1" if checked else "0")

    def _restore_analysis_context(self):
        self._restoring_context = True
        try:
            self.include_analysis_context.setChecked(self.store.get_setting("analysis_context", "1") != "0")
        finally:
            self._restoring_context = False

    def refresh_analysis_engine(self):
        pending = not self.analyze_button.isHidden()
        if not pending or self.cancel:
            return
        selection = selection_snapshot(self.store)
        engine = selection[0]
        if selection != self._context_selection:
            self._context_selection = selection
            self._restore_analysis_context()
        problem = engine_problem(engine, source_registration=True)
        self.typed_changed()
        blocked = problem or session_block_reason()
        self.include_analysis_context.setEnabled(not blocked and self.cancel is None)
        checking_codex = engine == CODEX and problem is not None
        self.connection_button.setText("Codex 연결 확인…" if checking_codex else "AI 연결 설정 열기")
        self.connection_button.setVisible(bool(problem and self.parentWidget() is not None))
        self.copy_diagnostics.setVisible(bool(blocked and engine))
        if blocked:
            self.message.setText(f"{blocked}\n{codex_diagnostic_notice(self.store)}" if checking_codex else blocked)
        else:
            extra = ", 기존 분류 이름과 관련 업무 습관" if self.include_analysis_context.isChecked() else ""
            self.message.setText(f"공식 {engine_label(engine)} 구독 CLI의 연결·권한 확인 뒤 선택한 원본, 메모, 접수 기준일{extra}을 전송합니다.")

    def _copy_diagnostics(self):
        from .ai_diagnostics import format_report

        QApplication.clipboard().setText(format_report(self.store))
        self.copy_diagnostics.setText("진단 정보 복사됨")

    def commit_typed(self):
        text = self.typed.text().strip()
        if text and self.add(text=text):
            self.typed.clear()
            return True
        return not text

    def submit_typed(self):
        if self._starting or self.cancel or not self.typed.text().strip():
            return
        if self.analyze_button.isEnabled():
            self.start()
        else:
            self.commit_typed()

    def has_work(self):
        """Typed text, a memo, an attachment, a running analysis or any saved source: closing this window would hide work."""
        return bool(self.source_id is not None or self.attempt is not None or self.cancel or self._starting
                    or self.attachment_job is not None or self.typed.text().strip() or self.memo.text().strip())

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

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if hasattr(self, "workspace") and self.workspace.count() > 1:
            self._arrange_chat()

    def _arrange_chat(self):
        # The conversation comes first vertically when the two panels no longer fit.
        chat = self.workspace.itemAt(0).widget()
        compact = self.width() < 500 + chat.minimumWidth() + 40
        self.workspace.setDirection(QBoxLayout.TopToBottom if compact else QBoxLayout.RightToLeft)

    def dock_chat(self, view):
        if self.workspace.indexOf(view) == -1:
            self.workspace.insertWidget(0, view)
            self.resize(max(self.width(), 1100), self.height())
            self._fit_to_screen()
        self._arrange_chat()
        view.show()
        view.question.setFocus()
        self.workspace.activate()
        self.scroll.ensureWidgetVisible(view.question)

    def reload(self):
        self.connection_button.hide()
        if self.source_id != self._context_source_id:
            self._context_source_id = self.source_id
            self._restore_analysis_context()
        record = self.store.source(self.source_id) if self.source_id else None
        ready = bool(record and record["state"] == "ready")
        pending = not record or record["state"] == "pending"
        can_undo = bool(record and self.store._connection.execute("""SELECT 1 FROM ai_registration_auto_tasks a JOIN ai_registration_policy p
            ON a.request_id=p.request_id WHERE a.request_id=? AND a.task_id IS NOT NULL AND p.undone_utc IS NULL""",(self.source_id,)).fetchone())
        self.title_label.setText("업무 등록 검토" if ready else "빠른 입력")
        self.paste_button.setVisible(pending)
        self.attach_button.setVisible(pending)
        if pending and self.source_toolbar.indexOf(self.sources) >= 0:
            self.source_toolbar.removeWidget(self.sources)
            self.source_layout.insertWidget(1, self.sources)
        elif not pending and self.source_layout.indexOf(self.sources) >= 0:
            self.source_layout.removeWidget(self.sources)
            self.source_toolbar.insertWidget(0, self.sources, 1)
        if self.voice_controls is not None:
            self.voice_controls.setVisible(pending)
        self.typed.setVisible(pending)
        self.typed.setReadOnly(bool(self.cancel))
        self.undo_button.setVisible(can_undo)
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
                cell = QWidget()
                cell_layout = QVBoxLayout(cell)
                cell_layout.setContentsMargins(0, 0, 0, 0)
                cell_layout.setSpacing(2)
                thumb = QLabel()
                thumb.setObjectName("quickThumb")
                thumb.setFixedSize(110, 66)
                thumb.setAlignment(Qt.AlignCenter)
                pixmap = QPixmap()
                if pixmap.loadFromData(data):
                    thumb.setPixmap(pixmap.scaled(104, 60, Qt.KeepAspectRatio, Qt.SmoothTransformation))
                thumb.setAccessibleName(f"원본 캡처 {idx}")
                thumb.setToolTip(f"캡처 {idx} · 원본·공문 정보에서 확대")
                cell_layout.addWidget(thumb)
                remove = button("빼기", lambda _=False, position=positions[idx - 1]: self.remove_attachment("image", position))
                remove.setObjectName("quick.thumbRemove")
                remove.setAccessibleName(f"캡처 {idx} 빼기")
                self.thumb_remove_buttons.append(remove)
                cell_layout.addWidget(remove)
                self.preview.addWidget(cell)
        self.previews.setVisible(self.preview.count() > 0)
        self.inspect_button.setEnabled(bool(record))
        self.dismiss_button.setEnabled(bool(record) and record["state"] in ("pending","ready") and self.cancel is None)
        self.voice_correction.setVisible(bool(record and record["voice_segments"]))
        self.voice_correction.setEnabled(bool(record and record["voice_segments"] and not record["has_receipt"]
                                               and not self.cancel and self.attachment_job is None))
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
        self.results.clear()
        self.memo.setText(record.get("memo", "") if record else "")
        self.memo.setReadOnly(ready or self.cancel is not None)
        self.memo.setVisible(pending or bool(self.memo.text()))
        self._show_source(record)
        duplicates = self._duplicates() if ready else []
        self.duplicate_notice.setText(f"공문번호·발신처·시행일이 일치하는 기존 업무 {len(duplicates)}건")
        self.duplicate_notice.setVisible(bool(duplicates))
        self.duplicate_link.setVisible(bool(duplicates))
        for i, proposal in enumerate(record["proposals"] if record else []):
            if proposal.get("approved"):
                continue
            pos = proposal.get("position", i)
            needs_date = requires_date_confirmation(proposal)
            status = {"explicit": "원문 명시" if not needs_date else "원문 확인 필요",
                      "inferred": "추정", "unreadable": "판독 불가",
                      "none": "마감 누락 가능 · 원문 확인 필요" if needs_date else "기한 없음"}[proposal["date_status"]]
            due = proposal["due_date"]
            if pos in self.confirmed:
                due, status = self.confirmed[pos], "사용자 확인"
            unresolved = needs_date and pos not in self.confirmed
            shown_due = schedule_from_iso(due, current_day()) if due else ""
            deadline = f"{'AI 날짜 제안' if unresolved else '마감'} {shown_due} · {status}" if due else status
            details = []
            if proposal.get("group_label"):
                details.append(("업무 묶음 · " + proposal["group_label"], False))
                details.append(("묶음 근거 · " + proposal["group_evidence"], True))
            if proposal.get("deadline_omitted"):
                cue = proposal.get("omission_evidence")
                details.append((f"원문 날짜 단서 · {cue}" if cue else "날짜가 있는지 캡처·첨부 원본을 확인하세요.", True))
            if proposal["date_evidence"]:
                details.append((("AI 인용 · " if needs_date else "날짜 근거 · ") + proposal["date_evidence"], True))
            if schedule := proposal.get("schedule"):
                from .task_recommendations import schedule_labels

                details.extend((line, False) for line in schedule_labels(
                    {**schedule, "due": due if not unresolved else None}, current_day()))
                if schedule.get("period_evidence") and schedule["period_evidence"] != proposal["date_evidence"]:
                    details.append(("기간 근거 · " + schedule["period_evidence"], True))
            if proposal.get("due_time"):
                details.append(("마감 시각 · " + proposal["due_time"], False))
                details.append(("시각 근거 · " + (proposal.get("due_time_evidence") or "원본 확인 필요"), True))
            if proposal.get("condition"):
                state = "본문 일치" if proposal["condition_grounded"] else "캡처 원본 확인 필요"
                details.append((f"조건 · {proposal['condition']} · {state}", False))
            if proposal.get("category"):
                state = "본문 일치" if proposal.get("category_grounded") else "캡처 원본 확인 필요"
                details.append((f"분류 제안 · {proposal['category']} · {state}", False))
                details.append(("분류 근거 · " + proposal["category_evidence"], True))
            if proposal.get("dropped_time"):
                details.append((f"마감 시각 {proposal['dropped_time']}은 원문에서 확인되지 않아 제외했습니다 · 근거 "
                                f"{proposal.get('dropped_time_evidence') or ''}", True))
            elif proposal.get("details_need_review") and not (proposal.get("due_time") or proposal.get("condition")):
                details.append(("본문에서 시각·조건을 확인할 수 없어 제외했습니다.", True))
            item = QListWidgetItem("\n".join([proposal["title"], deadline, *(line for line, _ in details)]))
            item.setData(Qt.ItemDataRole.UserRole, (pos, proposal["date_status"], due))
            item.setData(_REVIEW_ROLE, (proposal["title"], deadline, unresolved, details))
            item.setData(_DATE_CONFIRM_ROLE, unresolved)
            item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(Qt.CheckState.Unchecked)
            self.results.addItem(item)
        count = self.results.count()
        reference = (record["no_action_required"] or "") if ready else ""
        self.content_label.setText("원문 미리보기" if show_original else f"업무 제안 {count}건" if count else "참고 자료" if reference else "")
        self.content_label.setVisible(bool(self.content_label.text()))
        self.results.setVisible(count > 0)
        self.reference_notice.setText(reference)
        self.reference_notice.setVisible(bool(reference))
        self.dropped_notice.setText((record or {}).get("dropped_notice") or "")
        self.dropped_notice.setVisible(bool(self.dropped_notice.text()))
        self.auto_detail.setText("\n".join(self._auto_lines()) if can_undo else "")
        self.auto_detail.setVisible(bool(self.auto_detail.text()))
        self.analyze_button.setVisible(pending)
        self.include_analysis_context.setVisible(pending and record is not None)
        self.include_analysis_context.setEnabled(self.cancel is None)
        self.refresh_analysis_engine()
        self.cancel_button.setVisible(self.cancel is not None)
        self.cancel_button.setEnabled(self.cancel is not None and not self.cancel.is_set())
        self.manual.setEnabled(self.cancel is None)
        self.approve_button.setVisible(ready and self.results.count() > 0)
        self.check_date.setVisible(ready and self.results.count() > 0)
        if ready:
            self.message.setText("등록할 업무를 선택하고 날짜와 근거를 확인하세요." if count else
                                 "원본은 자료함에 보관됩니다." if reference else "")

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
        if self.cancel is not None:
            return "분석 중에는 뺄 수 없습니다. 분석이 끝난 뒤 다시 시도하세요."
        if self.attachment_job is not None:
            return "파일을 읽는 중에는 뺄 수 없습니다."
        if record["state"] != "pending" or record["has_receipt"]:
            return "분석 결과가 있어 뺄 수 없습니다. 새 빠른 입력에서 다시 추가하세요."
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
                label.setStyleSheet("color:#684707;")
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
        if self.source_id and not self.store.closed and not self.memo.isReadOnly() and not self.cancel:
            record = self.store.source(self.source_id)
            if record and record["memo"] != self.memo.text():
                self.store.set_source_memo(self.source_id, self.memo.text())

    def can_capture_voice(self):
        return self.isVisible() and self.cancel is None and not self._editing_voice and not self.memo.isReadOnly()

    def voice_capture_active(self):
        return getattr(self.voice, "session", None) is not None

    def receive_voice(self, text):
        if not text.strip() or self.store.closed:
            return
        try:
            if self.source_id is None and self.cancel is None and not self._editing_voice:
                self.source_id = self.store.create_source(text, memo=self.memo.text(), voice=True)
            elif (self.source_id is not None and self.cancel is None and not self._editing_voice
                  and self.store.append_source(self.source_id, text, voice=True)):
                pending_memo = self.memo.text()
                self.reload()
                self.memo.setText(pending_memo)
                self.updated.emit()
                self.message.setText("받아쓰기를 저장했습니다. 교정한 뒤 분석할 수 있습니다.")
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
        self.message.setText("받아쓰기를 저장했습니다. 교정한 뒤 분석할 수 있습니다.")

    def edit_voice(self):
        from PySide6.QtWidgets import QInputDialog

        if (not self.source_id or self.cancel or self.voice_capture_active() or self.attachment_job is not None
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
            if not ok or self.source_id != ident or self.cancel or self.store.closed:
                return
            if not self.store.correct_voice_input(ident, selected["ordinal"], corrected,
                                                  expected_revision=record["revision"]):
                self.reload()
                self.message.setText("자료가 변경됐거나 분석 응답이 저장되었습니다. 자료를 다시 확인하세요.")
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
        if self.cancel:
            self.message.setText("분석이 끝난 뒤 자료를 추가하세요.")
            return False
        try:
            record = self.store.source(self.source_id) if self.source_id else None
            if record and record["state"] != "pending":
                raise ValueError("현재 자료 검토를 마친 뒤 새 빠른 입력에서 추가하세요.")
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
            if what in ("files", "image") or (what == "text" and (
                    (watched is self.typed and self._multiline(value)) or self._overflow(watched, value))):
                self.paste()
                return True
        elif kind in (QEvent.Type.DragEnter, QEvent.Type.DragMove, QEvent.Type.Drop):
            return self._drag_event(event, watched in (self.typed, self.memo))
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
        field = self.typed if self.typed.hasFocus() and not (what == "text" and self._multiline(value)) else (
            self.memo if self.memo.hasFocus() else None)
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

        if self.cancel:
            self.message.setText("분석이 끝난 뒤 자료를 추가하세요.")
            return
        if self.attachment_job is not None:
            return
        patterns = " ".join(f"*{suffix}" for suffix in sorted(DOCUMENT_SUFFIXES | {".png", ".jpg", ".jpeg"}))
        paths, _ = QFileDialog.getOpenFileNames(self, "원본 선택", "", f"지원 형식 ({patterns});;모든 파일 (*.*)")
        if paths:
            self._attach_paths(list(map(Path, paths)))

    def _attach_paths(self, paths):
        from .documents import DOCUMENT_SUFFIXES
        from .qt_attachment_loader import IMAGE_SUFFIXES, AttachmentIntake

        if self.cancel:
            self.message.setText("분석이 끝난 뒤 자료를 추가하세요.")
            return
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

    def _auto_lines(self):
        """One line per automatically registered task: title, date and, for a calculated date, its basis."""
        from .operations import auto_summary
        from .task_semantics import inferred_label

        lines = []
        for task in auto_summary(self.store, self.source_id):
            due = schedule_from_iso(task["due"][:10], current_day()) if task.get("due") else "기한 없음"
            lines.append(" · ".join(part for part in (task["title"], due, inferred_label(task)) if part))
        return lines

    def undo_registration(self):
        from .operations import undo_auto
        lines = self._auto_lines()
        question = "방금 자동으로 등록된 업무를 취소하고 확인함으로 돌려보낼까요?"
        if lines:
            question = "자동으로 등록된 다음 업무를 취소하고 확인함으로 돌려보낼까요?\n" + "\n".join(lines)
        if QMessageBox.question(self,"자동 등록 취소",question) == QMessageBox.Yes:
            try:
                undo_auto(self.store, self.source_id)
                self.reload()
                self.message.setText(f"자동 등록 {len(lines)}건을 취소했습니다. 업무 제안은 확인함에 남아 있습니다." if lines
                                     else "자동 등록을 취소했습니다. 업무 제안은 확인함에 남아 있습니다.")
                self.updated.emit()
            except ValueError as exc:
                self.message.setText(str(exc))

    def dismiss(self):
        if (self.source_id and not self.cancel and self.attachment_job is None
                and not self.voice_capture_active() and not self._editing_voice
                and QMessageBox.question(self, "처리 제외", "이 자료를 처리 대기열에서 제외할까요?") == QMessageBox.Yes):
            self.store.dismiss_source(self.source_id)
            self.updated.emit()
            self.accept()

    def inspect(self, *, selected_positions=None):
        from .qt_details import source_view
        from .operations import confirm_key, matches, link_source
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
        fields = QFormLayout()
        inputs = []
        for idx, (title, name) in enumerate((("공문번호","number"),("발신처","sender"),("시행일","issued"))):
            field = QLineEdit(key[idx] if key else record.get("suggested_" + name) or "")
            fields.addRow(title, field)
            inputs.append(field)
        layout.addLayout(fields)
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
        layout.addWidget(button("공문 정보 확인", save_key))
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

    def start(self):
        if self._starting or self.cancel or self.store.closed:
            return
        if self.typed.composing or self.memo.composing:
            self.message.setText("한글 입력을 마친 뒤 등록하세요.")
            return
        self._starting = True
        try:
            self._start_analysis()
        except (DatabaseError, OSError):
            self.message.setText("자료를 읽거나 저장하지 못했습니다. 자료함을 확인하고 다시 시도하세요.")
        finally:
            self._starting = False

    def _start_analysis(self):
        if self.voice_capture_active() or self._editing_voice:
            self.message.setText("받아쓰기를 마친 뒤 분석하세요.")
            return
        if self.cancel or self.attachment_job is not None or not self.commit_typed() or not self.source_id:
            return
        self.save_memo()
        record = self.store.source(self.source_id)
        if record and record["has_receipt"]:
            replay = self.store.replay_receipt(self.source_id)
            if replay == "applied":
                added = 0
                if session_block_reason() is None:
                    from .operations import apply_auto
                    added = apply_auto(self.store, self.source_id)
                self.reload()
                self._show_auto_registered(added)
                self.updated.emit()
                return
            if replay == "rejected":
                disable_ai_for_session("invalid_response")
                self.reload()
                return
            if replay == "no_proposals":
                self.reload()
                self.message.setText(str(ClaudeError("no_proposals")))
                self.updated.emit()
                return
        if not record or record["state"] != "pending":
            return
        if any(item["state"] in ("changed", "unavailable") for item in record.get("attachment_files", ())):
            self.message.setText("원본·공문 정보에서 변경되었거나 연결이 끊긴 파일을 확인하세요. "
                                 "원래 파일로 되돌리거나, 이 자료를 처리 제외한 뒤 파일을 다시 추가하세요.")
            return
        if session_block_reason():
            self.reload()
            return
        selection = selection_snapshot(self.store)
        if engine_problem(selection[0], source_registration=True):
            self.refresh_analysis_engine()
            return
        materials = [value for value in (record["input"], *(d["extracted_text"] for d in record["documents"])) if value.strip()]
        if not materials and not record["images"] and not record["memo"].strip():
            self.message.setText("읽을 수 있는 본문이 없습니다. 필요한 부분을 캡처해 추가하세요.")
            return
        include_context = self.include_analysis_context.isChecked()
        habits = self.store.habits_for("\n".join(materials))
        if include_context and habits["conflicts"] and QMessageBox.question(
            self, "AI 업무 습관 확인", "같은 범위에 서로 다른 습관이 있습니다. 이번 분석에서 충돌한 습관을 빼고 계속할까요?",
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) != QMessageBox.Yes:
            return
        from .task_recommendations import source_reference_day

        reference = source_reference_day(record["created_utc"])
        habit_rules = habits["rules"] if include_context else ()
        category_names = self.store.ai_categories() if include_context else ()
        body = build_source_prompt(record["memo"], materials, category_names, habit_rules=habit_rules,
                                   reference_day=reference.isoformat() if reference else None)
        original_id, original_revision = self.source_id, record["revision"]
        handed_off = []  # once the window is gone only the stored source decides whether the response may be sent

        def original_is_current():
            latest = self.store.source(original_id)
            return (latest is not None and latest["state"] == "pending"
                    and selection_snapshot(self.store) == selection
                    and latest["revision"] == original_revision and not latest["has_receipt"]
                    and not any(item["state"] in ("changed", "unavailable")
                                for item in latest.get("attachment_files", ()))
                    and (bool(handed_off) or (self.source_id == original_id
                                              and self.include_analysis_context.isChecked() == include_context
                                              and not self.voice_capture_active() and not self._editing_voice)))
        try:
            payload = json.loads(body)
            scope = f"자료 #{original_id}의 본문·메모·캡처"
            if "reference_day_kst" in payload:
                scope += "·접수 기준일"
            if include_context:
                scope += "·동의한 업무 분류 이름 및 관련 습관"
            safe_payload, safe_images, guard = authorize(self.store, self, payload, record["images"],
                                                        scope=scope, source_id=original_id, source_revision=original_revision,
                                                        still_current=original_is_current, include_guard=True,
                                                        expected_engine=selection[0])
        except TransmissionError as error:
            self.message.setText(str(error))
            return
        body = json.dumps(safe_payload, ensure_ascii=False, separators=(",", ":"))
        days, clock = habits["effects"].get("reminder_start"), habits["effects"].get("default_clock")
        defaults = None
        if (days is not None or clock is not None) and not record["memo"].strip():
            patterns = habits["patterns"]
            defaults = (int(days) if days is not None else None, clock, patterns.get("reminder_start"),
                        patterns.get("default_clock"))
        self.copy_diagnostics.hide()
        self.copy_diagnostics.setText("진단 정보 복사")
        self.cancel = threading.Event()
        from .command_store import registration_review_mode

        attempt = self.attempt = _AnalysisAttempt(self.source_id, record["revision"],
                                                  registration_review_mode(self.store), self.cancel, selection, defaults,
                                                  engine_override=self.engine is not None,
                                                  trace=ai_trace.AnalysisTrace(selection[0]))
        self.analyze_button.setEnabled(False)
        self.include_analysis_context.setEnabled(False)
        self.voice_correction.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.cancel_button.show()
        self.manual.setEnabled(False)
        self.dismiss_button.setEnabled(False)
        self.typed.setReadOnly(True)
        self.memo.setReadOnly(True)
        self.message.setText("등록 중 · 원본을 저장했습니다. 구독과 실행 권한을 확인한 뒤 분석합니다.")
        if (code := self._known_before_sending(attempt)) is not None:
            # Knowable without sending anything: report it in this window, exactly like a failed analysis, and stay open.
            self._apply_outcome(finish_analysis(self.store, attempt, None, ClaudeError(code)))
            return

        def started():
            attempt.source_attempt.set()
            try:
                self.source_attempt_started.emit(attempt)
            except RuntimeError:
                pass

        engine_override = self.engine is not None
        engine = self.engine

        def run():
            try:
                if engine is None:
                    selected = attempt.selection[0]
                    if selected == CLAUDE:
                        from .claude import analyze_receipt
                    elif selected == CODEX:
                        from .codex_registration import analyze_receipt
                    else:
                        raise ValueError("자료를 분석할 AI를 다시 선택하세요.")
                    return analyze_receipt(body, safe_images, cancel=attempt.cancel, transmission_guard=guard,
                                           on_source_attempt=started), None
                guard()
                return engine(body, list(safe_images), cancel=attempt.cancel), None
            except (ClaudeError, ValueError) as error:
                return None, error

        if not self.analyses.submit(attempt, run):
            self.attempt = self.cancel = None
            self.reload()
            self.message.setText(RUNNING_MESSAGE)
            return
        self.analysis_changed.emit()
        if self._background:
            handed_off.append(True)
            self.accept()  # the analysis continues in the background; the result arrives as a notice

    @Slot(object)
    def _show_source_attempt(self, attempt):
        if (self.attempt is attempt and not attempt.cancel.is_set() and not self.store.closed
                and selection_snapshot(self.store) == attempt.selection):
            self.message.setText("등록 중 · 자료 전송 시도 · 모델 응답을 기다리고 있습니다.")

    def _known_before_sending(self, attempt):
        """Error code of a failure that is certain before the window closes (no CLI installed), else None."""
        if self.engine is not None or attempt.selection[0] != CLAUDE:
            return None
        from .claude import analyze_receipt

        check = getattr(analyze_receipt, "preflight", None)
        return check() if type(check) is types.FunctionType else None

    def _adopt_running_analysis(self):
        """Reopening a source whose analysis is still running shows its progress instead of offering a second one."""
        running = self.analyses.attempt_for(self.source_id) if self.source_id is not None else None
        if running is None or self.attempt is not None:
            return
        self.attempt, self.cancel = running, running.cancel
        self.reload()
        self.analyze_button.setEnabled(False)
        self.include_analysis_context.setEnabled(False)
        self.voice_correction.setEnabled(False)
        self.manual.setEnabled(False)
        self.dismiss_button.setEnabled(False)
        self.typed.setReadOnly(True)
        self.memo.setReadOnly(True)
        self.message.setText(RUNNING_MESSAGE)

    def cancel_analysis(self):
        if self.cancel is not None:
            self.cancel.set()
            self.cancel_button.setEnabled(False)
            self.message.setText("분석을 취소하고 있습니다.")

    def receive(self, attempt, raw, error):
        """Synchronous completion (kept for callers that deliver a response directly)."""
        if self.attempt is not attempt or self.store.closed:
            return
        self._apply_outcome(finish_analysis(self.store, attempt, raw, error))

    @Slot(object)
    def _analysis_completed(self, outcome):
        if outcome.attempt is not self.attempt or self.store.closed:
            return
        try:
            self._apply_outcome(outcome)
        except RuntimeError:
            pass  # the dialog was destroyed while the analysis finished

    def _apply_outcome(self, outcome):
        """Show a finished analysis in this window; the work itself was finished by ``finish_analysis``."""
        self.attempt = None
        self.cancel = None
        try:
            self.reload()
            kind = outcome.kind
            if kind == "failed":
                self.connection_button.setVisible(outcome.connection and self.parentWidget() is not None)
                self.message.setText(outcome.message)
                self.copy_diagnostics.show()
            elif kind in ("cancelled", "stale"):
                self.message.setText(outcome.message)
            elif kind == "error":
                self.message.setText(outcome.message)
                self.copy_diagnostics.show()
            else:
                self._show_auto_registered(outcome.added)
                self.updated.emit()
        finally:
            self.analysis_changed.emit()

    def _show_auto_registered(self, added):
        if added:
            pending = self.results.count()
            review = f" · 확인 대기 {pending}건" if pending else ""
            self.message.setText(f"자동 등록 {added}건{review}")

    def edit_date(self, *args):
        item = self.results.currentItem()
        if not item:
            return
        from datetime import date
        from PySide6.QtWidgets import QDialogButtonBox
        from .qt_details import source_view

        pos, _, due = item.data(Qt.ItemDataRole.UserRole)
        record = self.store.source(self.source_id)
        if record is None or record["state"] != "ready":
            return
        needs_date = item.data(_DATE_CONFIRM_ROLE)
        dialog = QDialog(self)
        dialog.setWindowTitle("날짜 확인")
        dialog.resize(700, 550)
        layout = QVBoxLayout(dialog)
        title = self._source_label(layout, "quickSourceTitle")
        title.setText(record["proposals"][pos]["title"])
        instruction = self._source_label(layout, "quickSourceMeta")
        if needs_date and due:
            instruction.setText(f"AI가 제안한 날짜는 {schedule_from_iso(due, current_day())}입니다. 아래 원본에서 이 업무의 마감일을 확인하세요.")
        else:
            instruction.setText("아래 원본에서 마감일을 확인한 뒤 입력하세요.")
        layout.addWidget(source_view(dict(record, memo="", proposals=[])), 1)
        field = QLineEdit("" if needs_date else due or "")
        field.setPlaceholderText("YYYY-MM-DD")
        field.setAccessibleName("확인한 마감일")
        form = QFormLayout()
        form.addRow("확인한 마감일", field)
        layout.addLayout(form)
        error = self._source_label(layout, "quickNotice")
        actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        actions.button(QDialogButtonBox.Save).setText("날짜 확인")
        actions.button(QDialogButtonBox.Cancel).setText("돌아가기")
        no_date = actions.addButton("기한 없음", QDialogButtonBox.ButtonRole.ActionRole)
        confirmed = None

        def save():
            nonlocal confirmed
            value = field.text().strip()
            try:
                if date.fromisoformat(value).isoformat() != value:
                    raise ValueError
            except ValueError:
                error.setText("마감일을 YYYY-MM-DD 형식으로 입력하세요.")
                return
            confirmed = value
            dialog.accept()

        no_date.clicked.connect(dialog.accept)
        actions.accepted.connect(save)
        actions.rejected.connect(dialog.reject)
        layout.addWidget(actions)
        field.setFocus()
        if dialog.exec() != QDialog.Accepted:
            return
        self.confirmed[pos] = confirmed
        checked = {self.results.item(i).data(Qt.ItemDataRole.UserRole)[0]
                   for i in range(self.results.count()) if self.results.item(i).checkState() == Qt.CheckState.Checked}
        self.reload()
        for i in range(self.results.count()):
            row = self.results.item(i)
            position = row.data(Qt.ItemDataRole.UserRole)[0]
            if position == pos:
                self.results.setCurrentItem(row)
            if position in checked:
                row.setCheckState(Qt.CheckState.Checked)

    def approve(self):
        checked = [self.results.item(i) for i in range(self.results.count())
                   if self.results.item(i).checkState() == Qt.CheckState.Checked]
        indices = []
        for item in checked:
            pos, _, _ = item.data(Qt.ItemDataRole.UserRole)
            if item.data(_DATE_CONFIRM_ROLE):
                self.results.setCurrentItem(item)
                self.message.setText("원문에서 확인되지 않은 마감일은 날짜 확인에서 입력하세요.")
                return
            indices.append(pos)
        if not indices:
            return
        if not self._confirm_registration("\n\n".join(i.text() for i in checked), selected_positions=tuple(indices)):
            return
        details = {}
        categories = {}
        annual_choices = {}
        proposals = self.store.source(self.source_id)["proposals"]
        for pos in indices:
            proposal = proposals[pos]
            if proposal.get("due_time") or proposal.get("condition") or proposal.get("category"):
                accepted = self.review_details(proposal, self.confirmed.get(pos,proposal["due_date"]))
                if accepted is None:
                    return
                due_time, condition, category = accepted
                if proposal.get("due_time") or proposal.get("condition"):
                    details[pos] = (due_time, condition)
                if proposal.get("category"):
                    categories[pos] = category
            keep_going, annual = self._annual_choice(
                proposal["title"], self.confirmed.get(pos, proposal["due_date"]), pos,
                category=categories.get(pos), clock=details.get(pos, (None, None))[0],
            )
            if not keep_going:
                return
            annual_choices[pos] = annual
        try:
            count = self.store.approve(self.source_id, indices, self.confirmed,
                                       confirmed_details=details, confirmed_categories=categories,
                                       annual_choices=annual_choices)
        except ValueError as error:
            self.message.setText(str(error))
            return
        self.updated.emit()
        self.reload()
        linked = sum(value is not None for value in annual_choices.values())
        self.message.setText(f"{count}건을 등록했습니다." + (f" 연간 예상 업무 {linked}건을 연결했습니다." if linked else ""))
        if self.store.source(self.source_id)["state"] != "ready":
            self.accept()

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

    def review_details(self, proposal, reviewed_day):
        from PySide6.QtWidgets import QDialogButtonBox
        dialog = QDialog(self)
        if proposal.get("category"):
            dialog.setWindowTitle("마감 시각·조건·분류 확인" if proposal.get("due_time") or proposal.get("condition")
                                  else "업무 분류 확인")
        else:
            dialog.setWindowTitle("마감 시각·조건 확인")
        layout = QVBoxLayout(dialog)
        layout.addWidget(heading("등록할 근거 선택"))
        title = QLabel()
        title.setTextFormat(Qt.PlainText)
        title.setText(proposal["title"])
        layout.addWidget(title)
        clock = QCheckBox()
        condition = QCheckBox()
        category = QCheckBox()
        if proposal.get("dropped_time"):
            dropped = QLabel()
            dropped.setWordWrap(True)
            dropped.setTextFormat(Qt.PlainText)
            dropped.setText(f"마감 시각 {proposal['dropped_time']}은 원문에서 확인되지 않아 제외했습니다.\n"
                            f"근거 · {proposal.get('dropped_time_evidence') or ''}")
            layout.addWidget(dropped)
        if proposal.get("due_time"):
            clock.setText("시각 "+proposal["due_time"]+" 사용")
            clock.setEnabled(reviewed_day is not None and reviewed_day == proposal["due_date"])
            layout.addWidget(clock)
            explanation = QLabel()
            explanation.setWordWrap(True)
            explanation.setTextFormat(Qt.PlainText)
            explanation.setText((proposal.get("due_time_evidence") or "")+"  ·  "+
                ("본문 일치" if proposal["time_grounded"] else "캡처 원본 확인 필요") if clock.isEnabled()
                else "날짜를 변경했으므로 시각은 업무 상세에서 새로 지정하세요.")
            layout.addWidget(explanation)
        if proposal.get("condition"):
            condition.setText("마감 조건 사용")
            layout.addWidget(condition)
            quote = QLabel()
            quote.setTextFormat(Qt.PlainText)
            quote.setWordWrap(True)
            quote.setText(proposal["condition"]+"  ·  "+("본문 일치" if proposal["condition_grounded"] else "캡처 원본 확인 필요"))
            layout.addWidget(quote)
        if proposal.get("category"):
            category.setText(f"분류 {proposal['category']} 사용")
            category.setEnabled(proposal["category"] in self.store.ai_categories())
            layout.addWidget(category)
            quote = QLabel()
            quote.setTextFormat(Qt.PlainText)
            quote.setWordWrap(True)
            state = "본문 일치" if proposal.get("category_grounded") else "캡처 원본 확인 필요"
            quote.setText(f"{proposal['category_evidence']}  ·  {state}" if category.isEnabled()
                          else "기존 분류 목록이 바뀌어 이 분류는 제외됩니다.")
            layout.addWidget(quote)
        buttons = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
        buttons.button(QDialogButtonBox.Save).setText("선택한 정보로 등록")
        buttons.button(QDialogButtonBox.Cancel).setText("돌아가기")
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        if dialog.exec()==QDialog.Accepted:
            return (proposal.get("due_time") if clock.isChecked() else None,
                    proposal.get("condition") if condition.isChecked() else None,
                    proposal.get("category") if category.isChecked() else None)
        return None

    def manual_task(self):
        typed = bool(self.typed.text().strip())
        if (self.cancel or self.voice_capture_active() or self._editing_voice
                or self.attachment_job is not None or not self.commit_typed()):
            return
        item = self.results.currentItem()
        pos = item.data(Qt.ItemDataRole.UserRole)[0] if item else None
        proposal = self.store.source(self.source_id)["proposals"][pos] if pos is not None else {}
        record = self.store.source(self.source_id) if self.source_id else None
        first_line = next((line.strip() for line in (record["input"] if record else "").splitlines() if line.strip()), "")
        fields = manual_fields(self, proposal.get("title") or " ".join(first_line.split())[:200], self.confirmed.get(pos,
            proposal.get("due_date") if proposal.get("date_grounded") else None))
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
                    self.message.setText("등록할 제안을 선택하세요.")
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
        if self.cancel and not self._background:
            self.cancel_analysis()
            return
        if self.cancel:
            super().reject()  # the background analysis goes on; [분석 취소] stops it
            return
        saved = self.commit_typed()
        if saved:
            try:
                self.save_memo()
            except (DatabaseError, ValueError):
                saved = False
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
