"""The 알림함 window (opened from the bell in the main window, the panel's 알림 chip and the tray menu)."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from PySide6.QtCore import QPointF, QRectF, QSize, Qt, QTimer
from PySide6.QtGui import QColor, QIcon, QPainter, QPainterPath, QPen, QPixmap
from PySide6.QtWidgets import (QFrame, QHBoxLayout, QLabel, QMenu, QPushButton, QScrollArea, QToolButton, QVBoxLayout,
                               QWidget)

from . import theme

KST_OFFSET = timedelta(hours=9)
SECTIONS = (("now", "지금 알림"), ("missed", "놓친 알림"), ("history", "이전 기록"))
SNOOZE_CHOICES = (("10m", "10분 뒤"), ("hour", "1시간 뒤"), ("morning", "내일 아침"))
EMPTY_TEXT = "알림이 없습니다. 닫거나 놓친 알림도 여기에 모입니다."
STYLE = """
QFrame#alertInbox {background:@surface@;}
QLabel#inboxSummary {background:@warning_bg@;border:1px solid @warning_border@;color:@warning_ink@;border-radius:6px;padding:6px 8px;}
QLabel#inboxSection {font-weight:700;color:@ink_soft@;padding-top:6px;}
QLabel#inboxEmpty {color:@ink_muted@;padding:18px 4px;}
QFrame#inboxRow {background:@surface@;border:1px solid @line@;border-radius:6px;}
QFrame#inboxRow[state="new"] {background:@selection_bg@;border-color:@selection_line@;}
QFrame#inboxRow[state="done"],QFrame#inboxRow[state="snoozed"] {background:@surface_alt@;}
QFrame#inboxRow QLabel {background:transparent;border:0;}
QLabel#inboxTitle {font-weight:700;color:@ink@;}
QLabel#inboxMeta {color:@ink_soft@;}
QLabel#inboxDetail {color:@ink_muted@;}
QLabel#inboxDot {color:@line_strong@;font-size:11pt;}
QLabel#inboxDot[state="new"] {color:@accent@;}
QLabel#inboxDot[state="snoozed"] {color:@warning_line@;}
QLabel#inboxCount {background:@chip_bg@;color:@chip_ink@;border-radius:8px;padding:0 6px;}
QFrame#inboxNotice {background:@success_bg@;border:1px solid @success_line@;border-radius:6px;}
"""


def bell_icon(color: str | None = None, size: int = 16) -> QIcon:
    """A drawn bell (no emoji glyph needed); the color defaults to the theme's soft ink."""
    color = color or theme.hex_("ink_soft")
    pixmap = QPixmap(size * 2, size * 2)
    pixmap.fill(Qt.GlobalColor.transparent)
    pixmap.setDevicePixelRatio(2)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QPen(QColor(color), 1.5, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap, Qt.PenJoinStyle.RoundJoin))
    scale = size / 16
    body = QPainterPath()
    body.moveTo(3.2 * scale, 11.5 * scale)
    body.cubicTo(4.4 * scale, 10.3 * scale, 4.4 * scale, 8.4 * scale, 4.4 * scale, 6.8 * scale)
    body.cubicTo(4.4 * scale, 4.4 * scale, 6.0 * scale, 3.0 * scale, 8 * scale, 3.0 * scale)
    body.cubicTo(10.0 * scale, 3.0 * scale, 11.6 * scale, 4.4 * scale, 11.6 * scale, 6.8 * scale)
    body.cubicTo(11.6 * scale, 8.4 * scale, 11.6 * scale, 10.3 * scale, 12.8 * scale, 11.5 * scale)
    body.closeSubpath()
    painter.drawPath(body)
    painter.drawLine(QPointF(8 * scale, 1.8 * scale), QPointF(8 * scale, 3.0 * scale))
    painter.drawArc(QRectF(6.4 * scale, 11.6 * scale, 3.2 * scale, 2.6 * scale), 200 * 16, 140 * 16)
    painter.end()
    return QIcon(pixmap)


def when_text(moment: datetime | None, today: datetime | None = None) -> str:
    """오늘 18:00 / 어제 18:00 / 12/7 18:00 (Korea time)."""
    if moment is None:
        return ""
    local = moment + KST_OFFSET
    now = (today or datetime.now(moment.tzinfo)) + KST_OFFSET
    day = (local.date() - now.date()).days
    clock = f"{local:%H:%M}"
    if day == 0:
        return f"오늘 {clock}"
    if day == -1:
        return f"어제 {clock}"
    return f"{local.month}/{local.day} {clock}"


def _label(text: str, name: str, *, wrap: bool = False) -> QLabel:
    widget = QLabel(text)
    widget.setObjectName(name)
    widget.setWordWrap(wrap)
    widget.setTextFormat(Qt.TextFormat.PlainText)
    return widget


class AlertInboxPanel(QFrame):
    """A small non-modal window under the bell. It is not a Qt.Popup: a popup closes the moment the 완료 확인 문구
    or the 미루기 menu takes the focus."""

    def __init__(self, controller: Any, inbox: Any, parent: QWidget | None = None):
        super().__init__(parent, Qt.WindowType.Tool)
        self.controller, self.inbox = controller, inbox
        self.setObjectName("alertInbox")
        self.setWindowTitle("알림함")
        self.setAccessibleName("알림함")
        self.resize(580, 480)
        theme.styled(self, STYLE)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(12, 10, 12, 12)
        outer.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(_label("알림함", "inboxHeading"))
        head.addStretch()
        self.acknowledge_button = QPushButton("모두 확인")
        self.acknowledge_button.setObjectName("inbox.acknowledge")
        self.acknowledge_button.setAccessibleName("알림함 모두 확인")
        self.acknowledge_button.setToolTip("새 알림을 모두 확인함으로 바꾸고 복구 요약도 지웁니다.")
        self.acknowledge_button.clicked.connect(self.acknowledge)
        head.addWidget(self.acknowledge_button)
        outer.addLayout(head)
        self.summary = _label("", "inboxSummary", wrap=True)
        self.summary.setObjectName("inboxSummary")
        outer.addWidget(self.summary)
        self.notice = QFrame()
        self.notice.setObjectName("inboxNotice")
        notice_row = QHBoxLayout(self.notice)
        notice_row.setContentsMargins(8, 4, 8, 4)
        self.notice_text = _label("", "inboxMeta", wrap=True)
        notice_row.addWidget(self.notice_text, 1)
        self.undo_button = QPushButton("되돌리기")
        self.undo_button.setObjectName("inbox.undo")
        self.undo_button.clicked.connect(self._undo_clicked)
        notice_row.addWidget(self.undo_button)
        self.notice.hide()
        outer.addWidget(self.notice)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.content = QWidget()
        self.rows = QVBoxLayout(self.content)
        self.rows.setContentsMargins(0, 0, 4, 0)
        self.rows.setSpacing(5)
        scroll.setWidget(self.content)
        outer.addWidget(scroll, 1)
        self._history_open = False
        self._undo = None
        self.rebuild()

    # -- content ---------------------------------------------------------------------------------------------------
    def rebuild(self) -> None:
        while self.rows.count():
            item = self.rows.takeAt(0)
            if item.widget() is not None:
                item.widget().hide()
                item.widget().deleteLater()
        lines = self.inbox.entries()
        summary = self.controller.inbox_summary()
        self.summary.setText(summary)
        self.summary.setVisible(bool(summary))
        self.acknowledge_button.setEnabled(any(line["state"] == "new" for line in lines) or bool(summary))
        shown = 0
        for key, title in SECTIONS:
            group = [line for line in lines if line["section"] == key]
            if not group:
                continue
            shown += len(group)
            if key == "history":
                toggle = QPushButton(f"{title} {len(group)}건 " + ("접기" if self._history_open else "보기"))
                toggle.setObjectName("inbox.history")
                toggle.setFlat(True)
                toggle.setStyleSheet("text-align:left;font-weight:700;")
                toggle.clicked.connect(self._toggle_history)
                self.rows.addWidget(toggle)
                if not self._history_open:
                    continue
            else:
                self.rows.addWidget(_label(f"{title} {len(group)}", "inboxSection"))
            for line in group:
                self.rows.addWidget(self._row(line))
        if not shown:
            self.rows.addWidget(_label(EMPTY_TEXT, "inboxEmpty", wrap=True))
        self.rows.addStretch()

    def _toggle_history(self) -> None:
        self._history_open = not self._history_open
        self.rebuild()

    def _row(self, line: dict) -> QFrame:
        state = line["state"]
        row = QFrame()
        row.setObjectName("inboxRow")
        row.setProperty("state", state)
        row.setProperty("taskId", line["task_id"])
        layout = QHBoxLayout(row)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(8)
        dot = _label("●", "inboxDot")
        dot.setProperty("state", state)
        layout.addWidget(dot, 0, Qt.AlignmentFlag.AlignTop)
        text = QVBoxLayout()
        text.setSpacing(1)
        top = QHBoxLayout()
        title = _label(line["title"], "inboxTitle", wrap=True)
        top.addWidget(title, 1)
        if line["count"] > 1:
            top.addWidget(_label(f"{line['count']}회", "inboxCount"))
        text.addLayout(top)
        meta = f"{line['kind']} · {when_text(line['at'])}"
        if state == "snoozed" and line["snooze_until"] is not None:
            meta += f" · 미룸 {when_text(line['snooze_until'])}까지"
        elif state == "new":
            meta = "새 알림 · " + meta
        text.addWidget(_label(meta, "inboxMeta", wrap=True))
        if line["detail"]:
            text.addWidget(_label(line["detail"], "inboxDetail", wrap=True))
        layout.addLayout(text, 1)
        name = line["title"]
        actions = QHBoxLayout()
        actions.setSpacing(4)
        if state != "done":
            actions.addWidget(self._button("완료", f"{name} 완료", lambda _=False, v=line: self.complete(v), "inbox.complete"))
            more = QToolButton()
            more.setText("미루기")
            more.setObjectName("inbox.snooze")
            more.setMinimumWidth(84)
            more.setAccessibleName(f"{name} 알림 미루기")
            more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
            menu = QMenu(more)
            for choice, caption in SNOOZE_CHOICES:
                menu.addAction(caption, lambda c=choice, v=line: self.snooze(v, c))
            more.setMenu(menu)
            actions.addWidget(more)
            actions.addWidget(self._button("끄기", f"{name} 알림 끄기", lambda _=False, v=line: self.mute(v), "inbox.mute",
                                           "이 업무의 알림을 끕니다. 설정 › 알림 세부 › 업무별에서 다시 켤 수 있습니다."))
        actions.addWidget(self._button("열기", f"{name} 열기", lambda _=False, v=line: self.open_task(v), "inbox.open"))
        layout.addLayout(actions)
        return row

    @staticmethod
    def _button(text: str, accessible: str, action, name: str, tip: str = "") -> QPushButton:
        widget = QPushButton(text)
        widget.setObjectName(name)
        widget.setAccessibleName(accessible)
        if tip:
            widget.setToolTip(tip)
        widget.clicked.connect(action)
        return widget

    # -- actions ----------------------------------------------------------------------------------------------------
    def _changed(self) -> None:
        self.rebuild()
        self.controller.refresh_inbox()

    def _say(self, text: str, undo=None) -> None:
        self.notice_text.setText(text)
        self._undo = undo
        self.undo_button.setVisible(undo is not None)
        self.notice.show()
        QTimer.singleShot(12000, self, self._clear_notice)

    def _clear_notice(self) -> None:
        self.notice.hide()
        self._undo = None

    def _undo_clicked(self) -> None:
        undo, self._undo = self._undo, None
        self.notice.hide()
        if undo is not None:
            undo()
            self._changed()

    def complete(self, line: dict) -> None:
        transaction = self.controller.inbox_complete(line["task_id"])
        if not transaction:
            return
        before = self.inbox.finish(line["ids"])

        def undo() -> None:
            self.controller.inbox_undo_complete(transaction)
            self.inbox.restore(before)

        self._say(f"‘{line['title']}’ 업무를 완료했습니다.", undo if self.controller.inbox_can_undo() else None)
        self._changed()

    def snooze(self, line: dict, choice: str) -> None:
        minutes = {"10m": 10, "hour": 60}.get(choice, 0)
        if not self.controller.inbox_snooze(line["task_id"], choice, line["ids"], minutes):
            return
        self._say(f"‘{line['title']}’ 알림을 미뤘습니다. 시간이 되면 새 알림으로 돌아옵니다.")
        self._changed()

    def mute(self, line: dict) -> None:
        previous = self.controller.inbox_mute(line["task_id"])
        if previous is False:
            return
        before = self.inbox.finish(line["ids"])

        def undo() -> None:
            self.controller.inbox_unmute(line["task_id"], previous)
            self.inbox.restore(before)

        self._say(f"‘{line['title']}’ 업무의 알림을 껐습니다.", undo)
        self._changed()

    def open_task(self, line: dict) -> None:
        self.inbox.mark_seen(line["ids"])
        self.controller.refresh_inbox()
        self.controller.inbox_open(line["task_id"])
        self.hide()

    def acknowledge(self) -> None:
        self.controller.inbox_acknowledge()
        self.inbox.mark_seen()
        self._changed()

    # -- window ------------------------------------------------------------------------------------------------------
    def present(self, anchor: QWidget | None = None) -> None:
        self.rebuild()
        if anchor is not None and anchor.isVisible():
            screen = anchor.screen().availableGeometry()
            corner = anchor.mapToGlobal(anchor.rect().bottomRight())
            x = min(max(screen.left(), corner.x() - self.width()), screen.right() - self.width())
            y = min(corner.y() + 4, screen.bottom() - self.height())
            self.move(x, max(screen.top(), y))
        self.show()
        self.raise_()
        self.activateWindow()

    def hideEvent(self, event) -> None:  # closing the list is "seen it": what was new is no longer counted
        try:
            self.inbox.mark_seen()
            self.controller.refresh_inbox()
        finally:
            super().hideEvent(event)

    def sizeHint(self) -> QSize:
        return QSize(580, 480)
