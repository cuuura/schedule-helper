import re
import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlite3 import DatabaseError

from PySide6.QtCore import QDate, QIODevice, QSaveFile, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QButtonGroup, QCalendarWidget, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame,
    QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit, QListWidget, QListWidgetItem, QMenu, QMessageBox, QPlainTextEdit,
    QPushButton, QScrollArea, QSizePolicy, QSpinBox, QStyle, QStyleOption, QTabWidget, QTextEdit, QToolButton, QVBoxLayout,
    QWidget, QWidgetAction)
from .attachments import FILE_TODO, export_for_open, file_label
from . import theme
from .korean_text import josa
from .operations import FieldError, TaskChangedError, check_details, reminder_value, save_details, task_plan
from .qt_common import button, fit_window_to_screen, heading, set_shown
from .waiting import WAIT_MODES, auto_return_enabled


def confirm_completion(parent, question):
    dialog = QMessageBox(QMessageBox.Question, "업무 완료", question or "선택한 업무를 완료할까요?",
                         QMessageBox.Yes | QMessageBox.No, parent)
    dialog.setTextFormat(Qt.PlainText)
    return dialog.exec() == QMessageBox.Yes


def source_view(record, store=None, *, on_relink=None):
    box = QWidget()
    layout = QVBoxLayout(box)
    text = QTextEdit()
    text.setReadOnly(True)
    docs = record["documents"]
    parts = [record["input"],record["memo"]]
    parts.extend(d["file_name"]+" · "+d["detail"]+"\n"+d["extracted_text"] for d in docs)
    parts.extend(p["title"]+"\n"+(p["date_evidence"] or "기한 근거 없음") for p in record["proposals"])
    text.setPlainText("\n\n".join(s for s in parts if s))
    layout.addWidget(text)
    statuses = {"available": "열람 가능", "unavailable": "연결할 수 없음",
                "changed": "원본 내용 변경", "extracted": "추출 정보만 보관"}
    todo = FILE_TODO
    for item in record.get("attachment_files", ()):
        row = QHBoxLayout()
        name = file_label(item["position"], item["name"])
        hint = todo.get(item["state"]) or ("원본 사본 저장…으로 사본을 보관할 수 있습니다." if item["mode"] == "path" else "")
        status = QLabel(" · ".join(part for part in (name, statuses[item["state"]], hint) if part))
        status.setTextFormat(Qt.PlainText)
        status.setWordWrap(True)
        layout.addWidget(status)
        row.addStretch()
        if store is not None and item["mode"] == "path":
            def relink(*, file=item, status_label=status):
                path, _ = QFileDialog.getOpenFileName(box, "같은 원본 파일 다시 연결")
                if not path:
                    return
                try:
                    if not store.relink_attachment(record["id"], file["kind"], file["position"], path):
                        raise ValueError("다시 연결할 자료를 찾을 수 없습니다.")
                except (OSError, ValueError) as error:
                    QMessageBox.information(box, "원본 다시 연결", str(error))
                    return
                if on_relink:
                    on_relink()
                else:
                    status_label.setText(f"{file['name']} · 다시 연결됨")
            row.addWidget(button("원본 다시 연결…", relink))
        if store is not None and item["state"] == "available":
            row.addWidget(button("원본 사본 저장…", lambda _, file=item, title=name: _save_source_file(
                box, store, record["id"], file, title)))
        opener = button("열기", lambda _, file=item, title=name: open_source_file(box, file, title))
        opener.setObjectName("source.openFile")
        opener.setToolTip("Windows 기본 프로그램으로 엽니다." if item["mode"] != "copy"
                          else "임시 폴더에 꺼내 Windows 기본 프로그램으로 엽니다. 고쳐도 보관한 원본은 바뀌지 않습니다.")
        row.addWidget(opener)
        if item["mode"] == "path" and item["locator"]:
            path_label = QLabel("경로 · " + item["locator"])
            path_label.setObjectName("source.filePath")
            path_label.setTextFormat(Qt.PlainText)
            path_label.setWordWrap(True)
            path_label.setTextInteractionFlags(Qt.TextSelectableByMouse)
            layout.addWidget(path_label)
        layout.addLayout(row)
    for i,(_,data) in enumerate(record["images"],1):
        image = QPixmap()
        if image.loadFromData(data):
            preview=QLabel()
            preview.setAccessibleName(f"원본 캡처 {i}")
            preview.setPixmap(image.scaledToWidth(min(580,image.width()),Qt.SmoothTransformation))
            layout.addWidget(preview)
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setWidget(box)
    return area


def open_with_default_app(path):
    """Opens a local file with the program Windows associates with it (tests replace this function)."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _open_folder():
    return Path(tempfile.gettempdir()) / "ScheduleHelper" / "open"


def open_source_file(parent, item, name):
    """DI-05: a copied original is taken out to a temp folder, a linked one is opened where it is."""
    from .documents import DOCUMENT_SUFFIXES
    from .qt_attachment_loader import IMAGE_SUFFIXES

    reasons = {"unavailable": "원본 파일을 찾을 수 없어 열 수 없습니다. 원본 다시 연결…로 파일을 찾으세요.",
               "changed": "원본 파일이 바뀌어 열 수 없습니다. 원래 파일로 되돌려 다시 연결하세요.",
               "extracted": "원본 파일은 보관되지 않아 열 수 없습니다."}
    try:
        if item["state"] != "available":
            raise ValueError(reasons[item["state"]])
        if Path(name).suffix.lower() not in DOCUMENT_SUFFIXES | set(IMAGE_SUFFIXES):
            raise ValueError("이 형식의 파일은 열지 않습니다. 원본 사본 저장…으로 저장하세요.")
        if item["mode"] == "path":
            target = Path(item["locator"])
            if not target.is_file():
                raise ValueError(reasons["unavailable"])
        else:
            target = export_for_open(item["data"], name, _open_folder())
    except OSError as error:
        QMessageBox.information(parent, "원본 열기", f"임시 폴더에 꺼내지 못했습니다. {error}")
        return
    except ValueError as error:
        QMessageBox.information(parent, "원본 열기", str(error))
        return
    if not open_with_default_app(target):
        QMessageBox.information(parent, "원본 열기", "Windows 기본 프로그램으로 열지 못했습니다. "
                                "원본 사본 저장…으로 저장한 뒤 열어 보세요.")


def _save_source_file(parent, store, source_id, item, name):
    filename, _ = QFileDialog.getSaveFileName(parent, "원본 사본 저장", name)
    if not filename:
        return
    try:
        destination = Path(filename).resolve()
        if destination == store.path or destination.is_relative_to(store.path.parent / "attachments" / store.path.name):
            raise ValueError("업무 DB와 다른 위치에 사본을 저장하세요.")
        known = store.source(source_id)
        current = next((file for file in (known or {}).get("attachment_files", ())
                        if (file["kind"], file["position"]) == (item["kind"], item["position"])), None)
        if not current or current["state"] != "available":
            raise ValueError("원본을 다시 확인한 뒤 사본을 저장하세요.")
        if current["locator"] and destination == Path(current["locator"]).resolve():
            raise ValueError("연결한 원본과 다른 위치에 사본을 저장하세요.")
        output = QSaveFile(filename)
        if not output.open(QIODevice.OpenModeFlag.WriteOnly):
            raise OSError(output.errorString())
        if output.write(current["data"]) != len(current["data"]):
            output.cancelWriting()
            raise OSError(output.errorString())
        if not output.commit():
            raise OSError(output.errorString())
    except (ValueError, OSError) as error:
        QMessageBox.information(parent, "원본 사본 저장", str(error))


def _scrolling_tab(page):
    """A tab page that scrolls by itself, so the dialog can be shorter than the form (small or high-DPI screens)."""
    area = QScrollArea()
    area.setWidgetResizable(True)
    area.setFrameShape(QFrame.Shape.NoFrame)
    area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    area.setWidget(page)
    area.viewport().setAutoFillBackground(False)
    return area


DATE_FIELD_WIDTH = 130  # a YYYY-MM-DD field is never narrower than this
CARD_MIN_WIDTH = 340  # nor is either card of the two-column body
TWO_COLUMN_WIDTH = 820  # the body is laid out in two columns from this width (px of the scrolling body), else in one

DETAIL_STYLE = """
QFrame#task\\.detail\\.header {background:@surface@;border:1px solid @line@;border-radius:8px;}
QFrame#task\\.detail\\.header QLabel {background:transparent;}
QFrame#task\\.detail\\.header QLabel[chip="true"] {background:@info_bg@;color:@info_ink@;}
QFrame#task\\.detail\\.header QLabel[chip="true"][tone="doing"] {background:@selection_bg@;color:@selection_ink@;}
QFrame#task\\.detail\\.header QLabel[chip="true"][tone="waiting"] {background:@warning_bg~warning_line~12@;color:@warning_ink@;}
QFrame#task\\.detail\\.header QLabel[chip="true"][tone="done"] {background:@success_bg@;color:@success_ink@;}
QFrame#task\\.detail\\.header QLabel[chip="true"][tone="muted"] {background:@surface_header@;color:@ink_muted@;}
QFrame#task\\.detail\\.header QLabel[chip="true"][tone="important"] {background:@danger_bg@;color:@danger_ink@;}
QTabWidget#task\\.detail\\.tabs::pane {background:@bg@;}
QWidget#task\\.detail\\.body {background:transparent;}
QLineEdit[titleEdit="true"] {font-size:15pt;font-weight:700;padding:4px 8px;border:1px solid transparent;background:transparent;}
QLineEdit[titleEdit="true"] {border-radius:7px;}
QLineEdit[titleEdit="true"]:hover {border-color:@line@;}
QLineEdit[titleEdit="true"]:focus {border:1px solid @focus@;background:@surface@;}
QLabel[chip="true"] {border-radius:10px;padding:2px 10px;font-size:9pt;font-weight:600;background:@info_bg@;color:@info_ink@;}
QLabel[chip="true"][tone="doing"] {background:@selection_bg@;color:@selection_ink@;}
QLabel[chip="true"][tone="waiting"] {background:@warning_bg~warning_line~12@;color:@warning_ink@;}
QLabel[chip="true"][tone="done"] {background:@success_bg@;color:@success_ink@;}
QLabel[chip="true"][tone="muted"] {background:@surface_header@;color:@ink_muted@;}
QLabel[chip="true"][tone="important"] {background:@danger_bg@;color:@danger_ink@;}
QLabel[dueSummary="true"] {color:@info_ink@;font-weight:600;}
QLabel[muted="true"] {color:@ink_muted@;font-size:9pt;}
QFrame[linkRow="true"] {background:@surface_alt@;border:1px solid @line_soft@;border-radius:6px;}
QFrame[linkRow="true"] QLabel {background:transparent;}
QFrame[hintBar="true"] {background:@warning_bg@;border:1px solid @warning_border@;border-radius:6px;}
QFrame[hintBar="true"] QLabel {background:transparent;color:@warning_ink@;}
QPushButton[small="true"] {padding:3px 10px;font-size:9pt;border-radius:6px;}
QPushButton[danger="true"] {color:@danger_ink@;border-color:@surface~danger_line~30@;border-radius:6px;}
QPushButton[danger="true"]:hover {background:@surface~danger_line~8@;border-color:@danger_line@;}
QPushButton[danger="true"]:pressed {background:@danger_bg@;border-color:@danger_line@;}
QPushButton[danger="true"]:focus {background:@surface@;border:1px solid @danger_line@;}
QPushButton[alarmMode="true"] {padding:4px 12px;border:1px solid @line_strong@;border-radius:6px;background:@surface@;color:@ink@;}
QPushButton[alarmMode="true"]:hover {border-color:@focus@;}
QPushButton[alarmMode="true"]:checked {background:@accent@;border-color:@accent@;color:@primary_ink@;font-weight:600;}
QPushButton[alarmMode="true"]:focus {border:2px solid @focus@;}
QPushButton[alarmMode="true"]:checked:focus {border:2px solid @primary_pressed@;}
QToolButton#task\\.detail\\.more {border:0;background:transparent;color:@ink_soft@;font-weight:700;padding:4px 2px;}
QToolButton#task\\.detail\\.more:hover {color:@link@;}
QToolButton#task\\.detail\\.more:pressed {color:@nav_active@;}
"""


class _ElidedLabel(QLabel):
    """One line of text cut in the middle with an ellipsis when the row is narrow (the tooltip carries the full text)."""

    def __init__(self, text=""):
        super().__init__()
        self._full = text
        self.setTextFormat(Qt.TextFormat.PlainText)
        self.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.setMinimumWidth(40)
        super().setText(text)

    def setText(self, text):
        self._full = text
        super().setText(text)
        self.updateGeometry()

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        text = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4, super().sizeHint().height())


class _ElidedChip(_ElidedLabel):
    """A chip (``chip`` style: fill and rounded corners) whose text is cut with an ellipsis instead of widening its row."""

    PAD = 10

    def __init__(self, text="", tone=""):
        super().__init__(text)
        self.setProperty("chip", True)
        self.setProperty("tone", tone)
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Fixed)
        self.setMinimumWidth(60)

    def paintEvent(self, _):
        painter = QPainter(self)
        option = QStyleOption()
        option.initFrom(self)
        self.style().drawPrimitive(QStyle.PrimitiveElement.PE_Widget, option, painter, self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        area = self.rect().adjusted(self.PAD, 0, -self.PAD, 0)
        painter.drawText(area, int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft),
                         self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideRight, area.width()))

    def sizeHint(self):
        hint = super().sizeHint()
        return QSize(hint.width() + 2 * self.PAD, max(hint.height(), self.fontMetrics().height() + 8))


class TwoColumns(QWidget):
    """Two cards side by side when the body is at least ``TWO_COLUMN_WIDTH`` wide, stacked below that."""

    def __init__(self, left, right):
        super().__init__()
        self.left, self.right = left, right
        self.columns = 0
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._grid.setHorizontalSpacing(14)
        self._grid.setVerticalSpacing(12)
        self._arrange(1)

    def _arrange(self, columns):
        if columns == self.columns:
            return
        self.columns = columns
        for card in (self.left, self.right):
            self._grid.removeWidget(card)
        for index in range(2):
            self._grid.setColumnStretch(index, 1 if columns == 2 or index == 0 else 0)
        top = Qt.AlignmentFlag.AlignTop
        self._grid.addWidget(self.left, 0, 0, alignment=top)
        if columns == 2:
            self._grid.addWidget(self.right, 0, 1, alignment=top)
        else:
            self._grid.addWidget(self.right, 1, 0, alignment=top)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() > 0:
            self._arrange(2 if event.size().width() >= TWO_COLUMN_WIDTH else 1)


def open_link(url):
    """Opens a stored http(s) address in the system browser (tests replace this function)."""
    from .task_links import clean_url

    return QDesktopServices.openUrl(QUrl(clean_url(url)))


def _form(card):
    form = QFormLayout(card)
    form.setLabelAlignment(Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setHorizontalSpacing(12)
    form.setVerticalSpacing(8)
    return form


def _chip(text="", tone=""):
    label = QLabel(text)
    label.setProperty("chip", True)
    label.setProperty("tone", tone)
    label.setTextFormat(Qt.TextFormat.PlainText)
    return label


def _retone(label, text, tone):
    label.setText(text)
    label.setProperty("tone", tone)
    label.style().unpolish(label)
    label.style().polish(label)


def _source_caption(row):
    """One line naming an inbox item: its first words, else its first file, else its captures."""
    first = next((line.strip() for line in (row["input"] or "").splitlines() if line.strip()), "")
    if not first:
        first = row.get("first_document") or (f"캡처 {row['image_count']}장" if row.get("image_count") else "내용 없음")
    return (first if len(first) <= 60 else first[:59] + "…") + f" · #{row['id']}"


def choose_inbox_source(parent, rows):
    """The id of the inbox item picked in a small list dialog, or None (tests replace this function)."""
    dialog = QDialog(parent)
    dialog.setWindowTitle("입력함 항목 연결")
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel("이 업무의 원본으로 연결할 입력함 항목을 고르세요."))
    choices = QListWidget()
    choices.setObjectName("task.detail.sources.inboxList")
    choices.setAccessibleName("입력함 항목")
    for row in rows:
        item = QListWidgetItem(_source_caption(row))
        item.setData(Qt.ItemDataRole.UserRole, row["id"])
        item.setToolTip((row["input"] or "")[:300])
        choices.addItem(item)
    choices.setCurrentRow(0)
    choices.itemDoubleClicked.connect(lambda _: dialog.accept())
    layout.addWidget(choices)
    actions = QHBoxLayout()
    actions.addStretch()
    actions.addWidget(button("취소", dialog.reject))
    actions.addWidget(button("연결", dialog.accept, True))
    layout.addLayout(actions)
    dialog.resize(480, 360)
    if dialog.exec() != QDialog.Accepted or choices.currentItem() is None:
        return None
    return choices.currentItem().data(Qt.ItemDataRole.UserRole)


def ask_source_text(parent, title, prompt, initial="", ok="저장"):
    """Multi-line text from a small dialog, or None when cancelled (tests replace this function)."""
    dialog = QDialog(parent)
    dialog.setWindowTitle(title)
    layout = QVBoxLayout(dialog)
    layout.addWidget(QLabel(prompt))
    edit = QPlainTextEdit(initial)
    edit.setObjectName("task.detail.sources.textEdit")
    edit.setAccessibleName("원본 글")
    layout.addWidget(edit)
    actions = QHBoxLayout()
    actions.addStretch()
    actions.addWidget(button("취소", dialog.reject))
    actions.addWidget(button(ok, dialog.accept, True))
    layout.addLayout(actions)
    dialog.resize(520, 360)
    return edit.toPlainText() if dialog.exec() == QDialog.Accepted else None


def show_task(parent,store,task,focus=None):
    dialog = build_task_dialog(parent, store, task, focus)
    fit_window_to_screen(dialog)
    return dialog.exec()


def build_task_dialog(parent,store,task,focus=None):
    from .display_text import current_day, schedule_with_relative
    from .task_links import LINK_LIMIT, clean_label, clean_url, display_text, memo_urls, split_memo
    from .task_semantics import DEADLINE_LABELS, IMPORTANCE_LABELS, MEMO_LIMIT

    dialog=QDialog(parent)
    dialog.setWindowTitle("업무 상세")
    theme.styled(dialog, DETAIL_STYLE)
    available=(parent.screen() if parent is not None and hasattr(parent,"screen") else None) or QGuiApplication.primaryScreen()
    if available is not None:  # never taller/wider than the work area (1024x720 screens): the body scrolls instead
        area=available.availableGeometry()
        dialog.resize(min(1000,max(480,area.width()-30)),min(700,max(360,area.height()-60)))
    else:
        dialog.resize(1000,700)
    root=QVBoxLayout(dialog)
    root.setContentsMargins(16,12,16,12)
    root.setSpacing(10)
    plan=task_plan(store,task["id"])
    problems={}
    today=current_day()
    kst=timezone(timedelta(hours=9))

    # ---- header strip: name, state chips, due summary and 완료 stay in view while the body scrolls
    header=QFrame()
    header.setObjectName("task.detail.header")
    header_box=QVBoxLayout(header)
    header_box.setContentsMargins(10,6,10,6)
    header_box.setSpacing(2)
    top=QHBoxLayout()
    name=QLineEdit(task["title"])
    name.setObjectName("task.detail.name")
    name.setAccessibleName("업무명")
    name.setProperty("titleEdit",True)
    name.setPlaceholderText("업무명")
    name_form=QFormLayout()  # the label is hidden: the large field is its own caption (the row keeps the 업무명 name)
    name_form.setContentsMargins(0,0,0,0)
    name_form.addRow("업무명",name)
    name_form.labelForField(name).hide()
    top.addLayout(name_form,1)
    finish=button("완료",lambda: complete_now())
    finish.setObjectName("task.detail.complete")
    finish.setAccessibleName("이 업무 완료")
    finish.setToolTip("저장하지 않고 이 업무를 끝난 것으로 표시합니다. 변경 취소로 되돌릴 수 있습니다.")
    set_shown(finish, task["status"]!="끝남")
    top.addWidget(finish)
    header_box.addLayout(top)
    chips=QHBoxLayout()
    chips.setSpacing(8)
    status_chip,category_chip,importance_chip=_chip(),_chip(),_chip()
    due_summary=QLabel()
    due_summary.setProperty("dueSummary",True)
    due_summary.setTextFormat(Qt.TextFormat.PlainText)
    due_summary.setObjectName("task.detail.dueSummary")
    completed=QLabel()  # when it was finished (the board card shows only the day; here the minute)
    completed.setObjectName("task.detail.completed")
    completed.setProperty("muted",True)
    completed.setTextFormat(Qt.TextFormat.PlainText)
    completed.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    if task.get("completed_utc"):
        completed.setText(datetime.fromisoformat(task["completed_utc"]).astimezone(kst).strftime("%Y-%m-%d %H:%M 완료"))
        completed.setAccessibleName("완료 시각 "+completed.text())
    for widget in (status_chip,category_chip,importance_chip,due_summary,completed):
        chips.addWidget(widget)
    number=QLabel(f"#{task['id']}")  # the task number AI apps use ("#3"), selectable so it can be copied
    number.setObjectName("task.detail.number")
    number.setAccessibleName(f"업무 번호 {task['id']}")
    number.setToolTip("업무 번호 · 선택해서 복사할 수 있습니다.")
    number.setProperty("muted",True)
    number.setTextFormat(Qt.TextFormat.PlainText)
    number.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    chips.addSpacing(6)
    chips.addWidget(number)
    chips.addStretch()
    header_box.addLayout(chips)
    root.addWidget(header)

    tabs=QTabWidget()
    tabs.setObjectName("task.detail.tabs")
    root.addWidget(tabs, 1)

    def card(title):
        box=QGroupBox(title)
        box.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Maximum)
        return box,_form(box)

    def entry(form,label,value="",hint="",key=None):
        field=QLineEdit(value or "")
        field.setPlaceholderText(hint)
        form.addRow(label,field)
        if key:
            note=QLabel()
            note.setObjectName("task.detail.error."+key)
            note.setAccessibleName(label+" 오류")
            theme.styled(note, "color:@danger_ink@")
            note.setWordWrap(True)
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.hide()
            form.addRow(note)
            problems[key]=(field,note)
        return field

    def error_note(key,label,field):
        note=QLabel()
        note.setObjectName("task.detail.error."+key)
        note.setAccessibleName(label+" 오류")
        theme.styled(note, "color:@danger_ink@")
        note.setWordWrap(True)
        note.setTextFormat(Qt.TextFormat.PlainText)
        note.hide()
        problems[key]=(field,note)
        return note

    # ---- left column 일정
    when_card,when=card("일정")
    due=entry(when,"실제 마감",task["due"],"YYYY-MM-DD","due")
    cutoff=entry(when,"명시 마감 시각",plan.get("due_time"),"HH:MM","cutoff")
    condition=entry(when,"마감 조건",plan.get("condition"))
    anchor=QComboBox()
    anchor.setAccessibleName("착수 기준")
    anchor.addItem("이 업무의 마감",None)
    for other in store.tasks():
        if other["id"]!=task["id"]:
            anchor.addItem(other["title"],other["id"])
    from .planning import PlanningStore
    for event in PlanningStore(store).repeat_academic_events():
        anchor.addItem(f"학사 · {event['day']} · {event['name']}", f"academic:{event['id']}")
    legacy = plan.get("anchor_event")
    if legacy:
        anchor.addItem(f"이전 학사 일정 · {legacy}", f"legacy:{legacy}")
    selected_anchor = plan.get("anchor_task")
    if plan.get("anchor_event_id"):
        selected_anchor = f"academic:{plan['anchor_event_id']}"
    elif legacy:
        selected_anchor = f"legacy:{legacy}"
    anchor.setCurrentIndex(max(0,anchor.findData(selected_anchor)))
    anchor.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
    anchor.setMinimumContentsLength(12)
    when.addRow("착수 기준",anchor)
    anchor.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    days=QSpinBox()
    days.setRange(0,366)
    days.setValue(plan.get("lead_days",0))
    days.setSuffix(" 근무일 전")
    when.addRow("권장 착수",days)
    days.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    # 알림: one row, three exclusive modes; only the chosen mode's fields show (고정 시각 = tasks.reminder_utc,
    # 마감 기준 = work_habit_task_defaults days/clock before the real deadline)
    alarm_box=QWidget()
    alarm_box.setObjectName("task.detail.alarm")
    alarm_layout=QHBoxLayout(alarm_box)
    alarm_layout.setContentsMargins(0,0,0,0)
    alarm_layout.setSpacing(6)
    alarm_group=QButtonGroup(alarm_box)
    alarm_group.setExclusive(True)
    alarm_buttons={}
    for mode_key,mode_label in (("none","없음"),("due","마감 기준"),("fixed","날짜·시각 지정")):
        mode_button=QPushButton(mode_label)
        mode_button.setCheckable(True)
        mode_button.setProperty("alarmMode",True)  # DETAIL_STYLE paints the chosen mode filled
        mode_button.setAutoDefault(False)
        mode_button.setObjectName("task.detail.alarm."+mode_key)
        mode_button.setAccessibleName("알림 "+mode_label)
        alarm_group.addButton(mode_button)
        alarm_layout.addWidget(mode_button)
        alarm_buttons[mode_key]=mode_button
    alarm_layout.addStretch()
    when.addRow("알림",alarm_box)
    alarm_due_box=QWidget()
    alarm_due_layout=QHBoxLayout(alarm_due_box)
    alarm_due_layout.setContentsMargins(0,0,0,0)
    alarm_days=QSpinBox()
    alarm_days.setObjectName("task.detail.alarm.days")
    alarm_days.setAccessibleName("알림 시작일 (마감 며칠 전)")
    alarm_days.setRange(0,366)
    alarm_days.setSuffix("일 전")
    alarm_clock=QLineEdit(task.get("habit_clock") or "")
    alarm_clock.setObjectName("task.detail.alarm.clock")
    alarm_clock.setAccessibleName("알림 시각")
    alarm_clock.setPlaceholderText("HH:MM · 선택")
    alarm_due_layout.addWidget(alarm_days)
    alarm_due_layout.addWidget(alarm_clock,1)
    habit_days_now=task.get("habit_start_days")
    alarm_days.setValue(habit_days_now if habit_days_now is not None else 0)
    alarm_habit=QLabel()  # 습관 일치: the due-based values equal what a saved habit gives this task
    alarm_habit.setObjectName("task.detail.habit.alarm")
    alarm_habit.setTextFormat(Qt.TextFormat.PlainText)
    alarm_habit.setProperty("muted",True)
    alarm_due_layout.addWidget(alarm_habit)
    when.addRow("마감 기준",alarm_due_box)
    when.addRow(error_note("alarm_due","마감 기준 알림",alarm_days))
    when.addRow(error_note("habit_clock","알림 시각",alarm_clock))
    # 날짜·시각 지정: a date field with a calendar button and a time field; the stored value is still one reminder_utc
    reminder=QWidget()
    reminder.setObjectName("task.detail.alarm.fixed")
    reminder_layout=QHBoxLayout(reminder)
    reminder_layout.setContentsMargins(0,0,0,0)
    reminder_layout.setSpacing(6)
    reminder_date=QLineEdit()
    reminder_date.setObjectName("task.detail.alarm.date")
    reminder_date.setAccessibleName("알림 날짜")
    reminder_date.setPlaceholderText("YYYY-MM-DD")
    reminder_date.setMinimumWidth(DATE_FIELD_WIDTH)
    reminder_time=QLineEdit()
    reminder_time.setObjectName("task.detail.alarm.time")
    reminder_time.setAccessibleName("알림 지정 시각")
    reminder_time.setPlaceholderText("HH:MM")
    reminder_time.setMinimumWidth(70)
    reminder_time.setMaximumWidth(100)
    pick_day=QToolButton()
    pick_day.setObjectName("task.detail.alarm.calendar")
    pick_day.setText("달력")
    pick_day.setAccessibleName("알림 날짜 달력 열기")
    pick_day.setMinimumWidth(56)
    pick_menu=QMenu(pick_day)
    pick_calendar=QCalendarWidget()
    pick_action=QWidgetAction(pick_menu)
    pick_action.setDefaultWidget(pick_calendar)
    pick_menu.addAction(pick_action)

    def pick_chosen(chosen):
        reminder_date.setText(chosen.toString("yyyy-MM-dd"))
        pick_menu.close()

    def pick_show():
        typed=QDate.fromString(reminder_date.text().strip(),"yyyy-MM-dd")
        pick_calendar.setSelectedDate(typed if typed.isValid() else QDate(today.year,today.month,today.day))
    pick_calendar.clicked.connect(pick_chosen)
    pick_calendar.activated.connect(pick_chosen)
    pick_menu.aboutToShow.connect(pick_show)
    pick_day.setMenu(pick_menu)
    pick_day.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
    reminder_layout.addWidget(reminder_date,1)
    reminder_layout.addWidget(pick_day)
    reminder_layout.addWidget(reminder_time)
    when.addRow("알림 (한국 시각)",reminder)
    when.addRow(error_note("reminder","알림",reminder_date))
    if task["reminder_utc"]:
        moment=datetime.fromisoformat(task["reminder_utc"]).astimezone(kst)
        reminder_date.setText(moment.strftime("%Y-%m-%d"))
        reminder_time.setText(moment.strftime("%H:%M"))

    def reminder_text():
        """The two fields as the one ``YYYY-MM-DD HH:MM`` text the saving code validates; a half-filled pair says what is missing."""
        day,clock=reminder_date.text().strip(),reminder_time.text().strip()
        if not day and not clock:
            return ""
        if not day:
            raise FieldError("reminder","알림 날짜를 입력하세요. 예: 2026-12-25")
        if not clock:
            raise FieldError("reminder","알림 시각을 입력하세요. 예: 09:00")
        return f"{day} {clock}"
    alarm_preview=QLabel()
    alarm_preview.setObjectName("task.detail.alarm.preview")
    alarm_preview.setAccessibleName("알림 미리보기")
    alarm_preview.setTextFormat(Qt.TextFormat.PlainText)
    alarm_preview.setWordWrap(True)
    alarm_preview.setProperty("muted",True)
    when.addRow(alarm_preview)
    if task["reminder_utc"]:
        initial_mode="fixed"
    elif task.get("habit_start_days") is not None or task.get("habit_clock") is not None:
        initial_mode="due"
    else:
        initial_mode="none"
    alarm_buttons[initial_mode].setChecked(True)

    def alarm_mode():
        for key,widget in alarm_buttons.items():
            if widget.isChecked():
                return key
        return "none"

    def refresh_alarm_rows(*_):
        mode=alarm_mode()
        when.setRowVisible(alarm_due_box,mode=="due")
        when.setRowVisible(reminder,mode=="fixed")
        for key in ("alarm_due","habit_clock","reminder"):
            problems[key][1].hide()
    recheck=entry(when,"대기 재확인 날짜",task["recheck_date"],"YYYY-MM-DD","recheck")
    recheck.setAccessibleName("대기 재확인 날짜")
    check_clock=entry(when,"재확인 시각 (한국 시각)",task.get("recheck_time"),"HH:MM · 선택","recheck_time")
    wait_mode=QComboBox()
    wait_mode.setAccessibleName("대기 방식")
    wait_mode.addItems(WAIT_MODES)
    wait_mode.setCurrentIndex(1 if auto_return_enabled(store._connection, task["id"]) else 0)
    when.addRow("대기 방식",wait_mode)
    wait_mode.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    waiting_rows=[recheck,check_clock,wait_mode]

    # ---- right column 내용
    content_card,content=card("내용")
    category=QComboBox()
    category.setAccessibleName("업무 구분")
    category.addItem("미분류", "")
    for row in store.categories():
        category.addItem(row["name"], row["name"])
    if task["category"] and category.findData(task["category"]) < 0:
        category.addItem(task["category"] + " · 보관", task["category"])
    category.setCurrentIndex(max(0, category.findData(task["category"])))
    content.addRow("업무 구분", category)
    category_habit=QLabel()
    category_habit.setObjectName("task.detail.habit.category")
    category_habit.setTextFormat(Qt.TextFormat.PlainText)
    category_habit.setProperty("muted",True)
    content.addRow("",category_habit)
    for combo in (category,):
        combo.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    from .qt_board import category_legend
    category.setToolTip(category_legend(store.categories()))
    priority=QComboBox()
    priority.setAccessibleName("중요도")
    priority.addItems(IMPORTANCE_LABELS)
    priority.setCurrentIndex(task.get("importance", plan.get("priority", 0)))
    content.addRow("중요도",priority)
    priority.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)
    status=QComboBox()
    status.setAccessibleName("상태")
    status.addItems(["할 일","하는 중","기다리는 중","끝남"])
    status.setCurrentText(task["status"])
    content.addRow("상태",status)
    status.setSizePolicy(QSizePolicy.Policy.Expanding,QSizePolicy.Policy.Fixed)

    # 링크: kept apart from the memo, one row per link, validated when added
    link_items=[dict(item) for item in task.get("links") or ()]
    links_box=QWidget()
    links_box.setObjectName("task.detail.links")
    links_layout=QVBoxLayout(links_box)
    links_layout.setContentsMargins(0,0,0,0)
    links_layout.setSpacing(6)
    link_rows=QVBoxLayout()
    link_rows.setSpacing(4)
    links_layout.addLayout(link_rows)
    link_empty=QLabel("붙인 링크가 없습니다.")
    link_empty.setProperty("muted",True)
    links_layout.addWidget(link_empty)
    link_url=QLineEdit()
    link_url.setObjectName("task.detail.linkUrl")
    link_url.setAccessibleName("링크 주소")
    link_url.setPlaceholderText("https://… 링크 주소")
    link_url.setMaxLength(2000)
    links_layout.addWidget(link_url)
    add_row=QHBoxLayout()
    link_name=QLineEdit()
    link_name.setObjectName("task.detail.linkLabel")
    link_name.setAccessibleName("링크 이름")
    link_name.setPlaceholderText("이름 (선택)")
    link_name.setMaxLength(100)
    add_row.addWidget(link_name,1)
    link_add=button("링크 추가",lambda: add_link())
    link_add.setObjectName("task.detail.linkAdd")
    link_add.setAccessibleName("링크 추가")
    add_row.addWidget(link_add)
    links_layout.addLayout(add_row)
    link_note=error_note("links","링크",link_url)
    links_layout.addWidget(link_note)
    content.addRow("링크",links_box)

    def render_links():
        while link_rows.count():
            item=link_rows.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        for index,link in enumerate(link_items):
            row=QFrame()
            row.setProperty("linkRow",True)
            layout=QHBoxLayout(row)
            layout.setContentsMargins(8,3,6,3)
            layout.setSpacing(6)
            text=_ElidedLabel(display_text(link))
            text.setToolTip(link["url"] if not link["label"] else f"{link['label']}\n{link['url']}")
            text.setObjectName("task.detail.link.text")
            layout.addWidget(text,1)
            for caption,action,key,danger in (("열기",lambda _=False,url=link["url"]: open_it(url),"open",False),
                                              ("복사",lambda _=False,url=link["url"]: QApplication.clipboard().setText(url),"copy",False),
                                              ("삭제",lambda _=False,i=index: remove_link(i),"delete",True)):
                small=button(caption,action)
                small.setProperty("small",True)
                small.setProperty("danger",danger)
                small.setObjectName("task.detail.link."+key)
                small.setAccessibleName(f"링크 {index+1} {caption}")
                small.setAutoDefault(False)
                layout.addWidget(small)
            link_rows.addWidget(row)
        link_empty.setVisible(not link_items)
        full=len(link_items)>=LINK_LIMIT
        for widget in (link_url,link_name,link_add):
            widget.setEnabled(not full)
        link_url.setPlaceholderText(f"링크는 {LINK_LIMIT}개까지 붙일 수 있습니다." if full else "https://… 링크 주소")
        refresh_memo_hint()

    def open_it(url):
        if not open_link(url):
            QMessageBox.information(dialog,"링크 열기","기본 브라우저로 링크를 열지 못했습니다. 복사해서 브라우저에 붙여 넣어 보세요.")

    def add_link(*_):
        link_note.hide()
        address,label=link_url.text(),link_name.text()
        if not address.strip():
            link_url.setFocus()
            return False
        try:
            address=clean_url(address)
            label=clean_label(label)
            if any(item["url"]==address for item in link_items):
                raise ValueError("이미 붙인 링크입니다.")
            if len(link_items)>=LINK_LIMIT:
                raise ValueError(f"링크는 {LINK_LIMIT}개까지 붙일 수 있습니다.")
        except ValueError as exc:
            link_note.setText(str(exc))
            link_note.show()
            link_url.setFocus()
            return False
        link_items.append({"url":address,"label":label})
        link_url.clear()
        link_name.clear()
        render_links()
        link_url.setFocus()
        return True

    def remove_link(index):
        if 0<=index<len(link_items):
            del link_items[index]
            link_note.hide()
            render_links()

    link_url.returnPressed.connect(add_link)
    link_name.returnPressed.connect(add_link)

    from PySide6.QtWidgets import QPlainTextEdit

    memo=QPlainTextEdit(task.get("memo") or "")
    memo.setObjectName("task.detail.memo")
    memo.setAccessibleName("업무 메모")
    memo.setPlaceholderText("이 업무에만 남기는 메모 (여러 줄 · 최대 2,000자). 링크는 위 링크 칸에 따로 붙이세요.")
    memo.setMinimumHeight(150)
    memo.setTabChangesFocus(True)
    memo_box=QWidget()
    memo_layout=QVBoxLayout(memo_box)
    memo_layout.setContentsMargins(0,0,0,0)
    memo_layout.setSpacing(4)
    hint=QFrame()
    hint.setObjectName("task.detail.memoLinkHint")
    hint.setProperty("hintBar",True)
    hint_layout=QHBoxLayout(hint)
    hint_layout.setContentsMargins(8,3,6,3)
    hint_text=QLabel()
    hint_text.setTextFormat(Qt.TextFormat.PlainText)
    hint_text.setWordWrap(True)
    hint_layout.addWidget(hint_text,1)
    to_links=button("링크로 옮기기",lambda: move_memo_links())
    to_links.setObjectName("task.detail.memoToLinks")
    to_links.setProperty("small",True)
    to_links.setAutoDefault(False)
    hint_layout.addWidget(to_links)
    hint.hide()
    memo_layout.addWidget(hint)
    memo_layout.addWidget(memo)
    memo_note=error_note("memo","메모",memo)
    memo_layout.addWidget(memo_note)
    content.addRow("메모",memo_box)

    def refresh_memo_hint():
        found=memo_urls(memo.toPlainText())
        hint.setVisible(bool(found))
        if found:
            hint_text.setText(f"메모에 링크 {len(found)}개가 있습니다")

    def memo_length():
        size=len(memo.toPlainText().strip())
        memo_note.setText(f"메모는 {MEMO_LIMIT:,}자까지 입력할 수 있습니다. (현재 {size:,}자)" if size>MEMO_LIMIT else "")
        memo_note.setVisible(size>MEMO_LIMIT)
        refresh_memo_hint()
    memo.textChanged.connect(memo_length)

    def move_memo_links():
        """Only when pressed: the addresses leave the memo (the rest of it stays) and join the link list."""
        rest,taken=split_memo(memo.toPlainText(),LINK_LIMIT-len(link_items),[item["url"] for item in link_items])
        link_note.hide()
        if not taken and rest==memo.toPlainText().strip():
            link_note.setText(f"링크는 {LINK_LIMIT}개까지 붙일 수 있어 옮기지 못했습니다.")
            link_note.show()
            return
        memo.setPlainText(rest)
        link_items.extend(taken)
        render_links()

    group_row=QHBoxLayout()
    group_chip=_ElidedChip(task.get("group_title") or "묶음 없음","" if task.get("group_id") else "muted")
    group_chip.setObjectName("task.detail.groupChip")
    group_chip.setToolTip(task.get("group_title") or "")
    group_chip.setAccessibleName("업무 묶음 "+(task.get("group_title") or "없음"))
    group_row.addWidget(group_chip)
    from .qt_workspace_metadata import show_work_groups

    see_group=button("묶음 보기",lambda: show_work_groups(dialog, store, [task["group_id"]]) if task.get("group_id") else None)
    see_group.setObjectName("task.detail.groupView")
    see_group.setProperty("small",True)
    see_group.setVisible(bool(task.get("group_id")))
    group_row.addWidget(see_group)
    group_row.addStretch(1)
    content.addRow("업무 묶음",group_row)

    # ---- 더 보기 (collapsed): the rarely edited deadline fields
    more_toggle=QToolButton()
    more_toggle.setObjectName("task.detail.more")
    more_toggle.setAccessibleName("더 보기")
    more_toggle.setCheckable(True)
    more_toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextOnly)
    more_card,more=card("")
    internal=entry(more,"내부 취합 마감",plan.get("internal_due"),"YYYY-MM-DD","internal")
    completion=entry(more,"완료 확인 문구",plan.get("completion_check"))
    annotations = []
    if label := DEADLINE_LABELS.get(task.get("deadline_source")):
        annotations.append(label + (" · 날짜·시각" if task.get("deadline_precision") == "datetime" else " · 날짜만"))
    if task.get("estimated_due") and task["estimated_due"] != task["due"]:
        annotations.append("추정 기한 " + task["estimated_due"])
    if task.get("estimate_status") == "unreadable":
        annotations.append("원문 날짜 판독 불가")
    from .task_semantics import inferred_label

    if inferred := inferred_label(task):
        annotations.append(inferred)
    elif task.get("deadline_raw"):
        annotations.append(task["deadline_raw"])
    if annotations:
        evidence = QLabel(" · ".join(annotations))
        evidence.setWordWrap(True)
        evidence.setTextFormat(Qt.TextFormat.PlainText)
        evidence.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        more.addRow("마감 근거", evidence)
    from .task_recommendations import schedule_labels

    schedule = list(schedule_labels(task, today))
    if task.get("period_evidence") and task["period_evidence"] != task.get("deadline_raw"):
        schedule.append(task["period_evidence"])
    if schedule:
        plans = QLabel("\n".join(schedule))
        plans.setWordWrap(True)
        plans.setTextFormat(Qt.TextFormat.PlainText)
        more.addRow("기간·권장 처리일", plans)

    def set_more(open_):
        more_toggle.setText(("▾ 더 보기 · 취합 마감·완료 확인 문구·마감 근거" if open_ else "▸ 더 보기 · 취합 마감·완료 확인 문구·마감 근거"))
        more_card.setVisible(open_)
    more_toggle.toggled.connect(set_more)
    set_more(False)

    body=QWidget()
    body.setObjectName("task.detail.body")
    body_layout=QVBoxLayout(body)
    body_layout.setContentsMargins(2,10,2,10)
    body_layout.setSpacing(12)
    for wide_card in (when_card,content_card):
        wide_card.setMinimumWidth(CARD_MIN_WIDTH)
    for day_field in (due,recheck,internal):
        day_field.setMinimumWidth(DATE_FIELD_WIDTH)
    cutoff.setMinimumWidth(70)
    columns=TwoColumns(when_card,content_card)
    columns.setObjectName("task.detail.columns")
    body_layout.addWidget(columns)
    body_layout.addWidget(more_toggle,0,Qt.AlignmentFlag.AlignLeft)
    body_layout.addWidget(more_card)
    body_layout.addStretch()
    tabs.addTab(_scrolling_tab(body),"기본")

    # ---- 원본·근거: three ways to add a source (inbox item / file or capture / pasted text), 연결 해제 and 글 수정 per source
    sources_page=QWidget()
    sources_page.setObjectName("task.detail.sources")
    sources_box=QVBoxLayout(sources_page)
    sources_box.setContentsMargins(0,8,0,0)
    sources_box.setSpacing(8)
    sources_add=QHBoxLayout()
    sources_body=QVBoxLayout()
    sources_box.addLayout(sources_add)
    sources_box.addLayout(sources_body,1)

    def sync_task_group():
        """Linking can bind the task to a work group; keep the form's copy of the task in step so 변경 저장 is not refused."""
        fresh=next((item for item in store.tasks() if item["id"]==task["id"]),None)
        if fresh is None:
            return
        for key in fresh:
            if key.startswith("group") and task.get(key)!=fresh[key]:
                task[key]=fresh[key]
        group_chip.setText(task.get("group_title") or "묶음 없음")
        group_chip.setToolTip(task.get("group_title") or "")
        group_chip.setProperty("tone","" if task.get("group_id") else "muted")
        group_chip.style().unpolish(group_chip)
        group_chip.style().polish(group_chip)
        see_group.setVisible(bool(task.get("group_id")))

    def run_source_action(title,action):
        try:
            action()
        except (ValueError,OSError,DatabaseError) as exc:
            QMessageBox.information(dialog,title,str(exc))
            return False
        sync_task_group()
        render_sources()
        return True

    def link_from_inbox():
        from .command_store import attach_source, open_inbox_sources

        rows=open_inbox_sources(store)
        if not rows:
            QMessageBox.information(dialog,"입력함 항목 연결","연결할 입력함 항목이 없습니다. 파일·캡처 추가… 또는 글 붙여넣기…로 새 원본을 더하세요.")
            return
        chosen=choose_inbox_source(dialog,rows)
        if chosen is not None:
            run_source_action("입력함 항목 연결",lambda: attach_source(store,task["id"],source_id=chosen))

    def add_files():
        from .command_store import attach_source
        from .documents import DOCUMENT_SUFFIXES, read_document
        from .qt_attachment_loader import IMAGE_SUFFIXES, read_image

        names,_=QFileDialog.getOpenFileNames(dialog,"원본 파일·캡처 추가","","지원 파일 (*"+" *".join(sorted(DOCUMENT_SUFFIXES|set(IMAGE_SUFFIXES)))+")")
        if not names:
            return
        images,documents,paths,failed=[],[],{},[]
        for name in names:
            path=Path(name)
            is_image=path.suffix.lower() in IMAGE_SUFFIXES
            try:
                if is_image:
                    images.append(read_image(path))
                    paths[("image",len(images)-1)]=path
                else:
                    documents.append(read_document(path))
                    paths[("document",len(documents)-1)]=path
            except (ValueError,RuntimeError,OSError) as exc:
                failed.append(f"{path.name} · {exc}")
        if failed:
            QMessageBox.information(dialog,"파일·캡처 추가","\n".join(failed))
        if images or documents:
            run_source_action("파일·캡처 추가",lambda: attach_source(store,task["id"],images=images,documents=documents,
                                                                  attachment_paths=paths))

    def paste_text():
        from .command_store import attach_source

        text=ask_source_text(dialog,"글 붙여넣기","이 업무의 원본·근거로 보관할 글을 붙여 넣으세요.",ok="연결")
        if text is not None:
            run_source_action("글 붙여넣기",lambda: attach_source(store,task["id"],text=text))

    for key,caption,handler,tip in (
            ("inbox","입력함 항목 연결…",link_from_inbox,"입력함에 있는 항목을 이 업무의 원본으로 연결합니다."),
            ("file","파일·캡처 추가…",add_files,"문서나 캡처 파일을 새 원본으로 보관해 이 업무에 연결합니다."),
            ("text","글 붙여넣기…",paste_text,"붙여 넣은 글을 새 원본으로 보관해 이 업무에 연결합니다.")):
        add_button=button(caption,lambda _=False,run=handler: run())
        add_button.setObjectName("task.detail.sources.add."+key)
        add_button.setAccessibleName("원본 "+caption.rstrip("…"))
        add_button.setToolTip(tip)
        add_button.setAutoDefault(False)
        sources_add.addWidget(add_button)
    sources_add.addStretch()

    def unlink(source_id,label):
        from .command_store import unlink_source

        shared=store._connection.execute("SELECT 1 FROM ai_task_sources WHERE request_id=? AND task_id<>?",
                                         (source_id,task["id"])).fetchone() is not None
        question=(f"‘{label}’의 연결을 해제할까요?\n다른 업무도 이 원본을 쓰고 있어 그대로 남고, 이 업무에서만 빠집니다." if shared else
                  f"‘{label}’의 연결을 해제할까요?\n원본은 지워지지 않고 입력함으로 돌아가 다시 연결할 수 있습니다.")
        if QMessageBox.question(dialog,"원본 연결 해제",question,QMessageBox.Yes|QMessageBox.No,QMessageBox.No)!=QMessageBox.Yes:
            return
        run_source_action("원본 연결 해제",lambda: unlink_source(store,task["id"],source_id))

    def edit_text(source_id,current):
        from .command_store import update_source_text

        text=ask_source_text(dialog,"원본 글 수정","원본 글을 고칩니다. 첨부한 파일·캡처는 그대로입니다.",current)
        if text is not None and text!=current:
            run_source_action("원본 글 수정",lambda: update_source_text(store,source_id,text))

    def render_sources():
        while sources_body.count():
            item=sources_body.takeAt(0)
            if item.widget():
                item.widget().deleteLater()
        originals=QTabWidget()
        originals.setObjectName("task.detail.sources.tabs")
        for src in store.linked_sources(task["id"]):
            record=store.source(src["id"])
            if not record:
                continue
            label=src.get("number") or f"자료 {src['id']}"
            page=QWidget()
            page_box=QVBoxLayout(page)
            page_box.setContentsMargins(0,6,0,0)
            row=QHBoxLayout()
            if (record["input"] or "").strip():
                edit_button=button("글 수정…",lambda _=False,i=src["id"],text=record["input"]: edit_text(i,text))
                edit_button.setObjectName("task.detail.sources.edit")
                edit_button.setAccessibleName(f"{label} 글 수정")
                edit_button.setProperty("small",True)
                edit_button.setAutoDefault(False)
                row.addWidget(edit_button)
            unlink_button=button("연결 해제",lambda _=False,i=src["id"],name_=label: unlink(i,name_))
            unlink_button.setObjectName("task.detail.sources.unlink")
            unlink_button.setAccessibleName(f"{label} 연결 해제")
            unlink_button.setToolTip("원본은 지워지지 않고 입력함으로 돌아갑니다.")
            unlink_button.setProperty("small",True)
            unlink_button.setAutoDefault(False)
            row.addWidget(unlink_button)
            row.addStretch()
            page_box.addLayout(row)
            page_box.addWidget(source_view(record,store,on_relink=render_sources),1)
            originals.addTab(page,label)
        if originals.count():
            sources_body.addWidget(originals)
        else:
            originals.deleteLater()
            empty=QLabel("연결된 원본이 없습니다. 위 단추로 입력함 항목, 파일·캡처, 글을 이 업무의 근거로 더할 수 있습니다.")
            empty.setObjectName("task.detail.sources.empty")
            empty.setWordWrap(True)
            empty.setProperty("muted",True)
            sources_body.addWidget(empty)
            sources_body.addStretch()
    render_sources()
    tabs.addTab(sources_page,"원본·근거")

    # ---- live header: chips follow the fields
    tones={"할 일":"","하는 중":"doing","기다리는 중":"waiting","끝남":"done"}

    def refresh_header(*_):
        state=status.currentText()
        _retone(status_chip,state,tones.get(state,""))
        _retone(category_chip,category.currentText().replace(" · 보관","") if category.currentData() else "미분류",
                "" if category.currentData() else "muted")
        level=priority.currentIndex()
        _retone(importance_chip,"중요도 "+IMPORTANCE_LABELS[level],"important" if level in (1,2) else "muted")
        text=due.text().strip()
        try:
            summary=schedule_with_relative(text,today,cutoff.text().strip() or None) if text else "마감 없음"
            if text and date.fromisoformat(text):
                pass
        except ValueError:
            summary="마감 날짜 확인 필요"
        due_summary.setText(summary)
        completed.setVisible(bool(completed.text()) and state=="끝남")  # picking another state reopens it on save
        waiting = state == "기다리는 중"
        for widget in waiting_rows:
            when.setRowVisible(widget,waiting)
    for combo in (status,category,priority):
        combo.currentIndexChanged.connect(refresh_header)
    for edit in (due,cutoff):
        edit.textChanged.connect(refresh_header)
    refresh_header()
    refresh_alarm_rows()
    initial_days,initial_anchor=days.value(),anchor.currentIndex()
    habit_plan_now={}
    if hasattr(store,"habit_plan"):
        material=[task["title"]]
        for src in store.linked_sources(task["id"]):
            record=store.source(src["id"])
            if record and record.get("input"):
                material.append(record["input"])
        try:
            habit_plan_now=store.habit_plan("\n".join(material))
        except (ValueError,DatabaseError):
            habit_plan_now={}

    def refresh_habit_marks(*_):
        """Mark a value that equals what a saved habit gives this task's title/original (not a record that it applied)."""
        found=habit_plan_now.get("category")
        same=bool(found) and category.currentData()==found["value"]
        category_habit.setText(f"습관 ‘{found['pattern']}’{josa(found['pattern'],'과/와')} 같은 값" if same else "")
        content.setRowVisible(category_habit,same)
        parts=[(alarm_days.value(),habit_plan_now["reminder_start"]) if "reminder_start" in habit_plan_now else None,
               (alarm_clock.text().strip(),habit_plan_now["default_clock"]) if "default_clock" in habit_plan_now else None]
        parts=[part for part in parts if part]
        same=alarm_mode()=="due" and bool(parts) and all(value==found["value"] for value,found in parts)
        alarm_habit.setText(f"습관 ‘{parts[0][1]['pattern']}’{josa(parts[0][1]['pattern'],'과/와')} 같은 값" if same else "")
    category.currentIndexChanged.connect(refresh_habit_marks)
    alarm_days.valueChanged.connect(refresh_habit_marks)
    alarm_clock.textChanged.connect(refresh_habit_marks)
    for widget in alarm_buttons.values():
        widget.toggled.connect(refresh_habit_marks)
    refresh_habit_marks()

    def refresh_alarm_preview(*_):
        mode=alarm_mode()
        text_due=due.text().strip()
        try:
            date.fromisoformat(text_due)
        except ValueError:
            text_due=None
        clock_text=alarm_clock.text().strip()
        reminder_instant=None
        if mode=="fixed":
            try:
                reminder_instant=reminder_value(task,reminder_text())
            except (FieldError,ValueError):
                reminder_instant=None
        draft=dict(task)
        draft.update(due=text_due,due_time=cutoff.text().strip() or None,reminder_utc=reminder_instant,
                     habit_start_days=alarm_days.value() if mode=="due" else None,
                     habit_clock=(clock_text if re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",clock_text) else None) if mode=="due" else None)
        try:
            from .desktop_timing import describe_next_signal
            text=describe_next_signal(draft,store) or ""
        except (ImportError,ValueError):
            text=""
        if text and (days.value()!=initial_days or anchor.currentIndex()!=initial_anchor):
            text+="\n권장 착수 변경은 저장 후 반영됩니다."
        alarm_preview.setText(text)
    for widget in alarm_buttons.values():
        widget.toggled.connect(refresh_alarm_rows)
        widget.toggled.connect(refresh_alarm_preview)
    for edit in (due,cutoff,reminder_date,reminder_time,alarm_clock):
        edit.textChanged.connect(refresh_alarm_preview)
    for spin in (alarm_days,days):
        spin.valueChanged.connect(refresh_alarm_preview)
    anchor.currentIndexChanged.connect(refresh_alarm_preview)
    refresh_alarm_preview()
    render_links()
    refresh_memo_hint()

    def form_state():
        return (name.text(),due.text(),cutoff.text(),internal.text(),condition.text(),completion.text(),reminder_date.text(),reminder_time.text(),
                recheck.text(),check_clock.text(),memo.toPlainText(),category.currentData(),priority.currentIndex(),
                anchor.currentIndex(),days.value(),status.currentText(),wait_mode.currentIndex(),
                tuple((i["url"],i["label"]) for i in link_items),alarm_mode(),alarm_days.value(),alarm_clock.text())
    baseline=form_state()

    def save():
        for _, note in problems.values():
            note.hide()
        try:
            if link_url.text().strip() and not add_link():  # an address typed but not added yet is not dropped silently
                return
            mode=alarm_mode()
            instant=reminder_value(task,reminder_text()) if mode=="fixed" else None
            habit_clock_value=None
            if mode=="due":
                habit_clock_value=alarm_clock.text().strip() or None
                if habit_clock_value is not None and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]",habit_clock_value):
                    raise FieldError("habit_clock","알림 시각은 HH:MM(24시간)으로 입력하세요")
                if not due.text().strip():
                    raise FieldError("alarm_due","마감 기준 알림은 실제 마감이 있어야 합니다. 실제 마감을 입력하거나 다른 알림 방식을 고르세요.")
            anchor_value=anchor.currentData()
            academic_id = int(anchor_value.split(":", 1)[1]) if isinstance(anchor_value,str) and anchor_value.startswith("academic:") else None
            legacy_name = anchor_value.split(":", 1)[1] if isinstance(anchor_value,str) and anchor_value.startswith("legacy:") else None
            updated={"internal_due":internal.text(),"due_time":cutoff.text().strip(),"condition":condition.text(),
                     "completion_check":completion.text(),"priority":priority.currentIndex() if priority.currentIndex()<3 else 0,
                     "importance":priority.currentIndex(),"lead_days":days.value(),
                     "anchor_task":anchor_value if isinstance(anchor_value,int) else None,
                     "anchor_event":legacy_name,"anchor_event_id":academic_id,"memo":memo.toPlainText(),
                     "links":[dict(item) for item in link_items]}
            change = check_details(task, due.text(), updated, recheck.text(), status.currentText(),
                                   check_clock.text().strip())
            if (status.currentText() == "끝남" and task["status"] != "끝남"
                    and not confirm_completion(dialog, completion.text())):
                return
            if change and QMessageBox.question(
                    dialog, "실제 마감 변경", f"{change}\n실제 마감을 변경할까요?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            corrected = {"habit_start_days": alarm_days.value() if mode == "due" else None,
                         "habit_clock": habit_clock_value}
            updated.update((key, value) for key, value in corrected.items() if value != task.get(key))
            transaction = save_details(store,task,name.text(),due.text(),updated,category.currentData(),recheck.text(),instant,
                                       status=status.currentText(), recheck_time=check_clock.text().strip(),
                                       auto_return=wait_mode.currentIndex()==1)
            owner = parent.window() if parent is not None else None
            if transaction and hasattr(owner, "offer_task_undo"):
                owner.offer_task_undo(transaction)
            dialog.accept()
        except FieldError as exc:
            field, note = problems[exc.field]
            note.setText(str(exc))
            note.show()
            if exc.field in ("internal",):
                more_toggle.setChecked(True)
            tabs.setCurrentIndex(0)
            field.setFocus()
        except TaskChangedError as exc:
            reload_stale(str(exc))
        except (ValueError,RuntimeError) as exc:
            QMessageBox.warning(dialog,"입력 확인",str(exc))
    def reload_stale(message):
        """Another window or screen changed the task: say so (nothing of this form was saved) and offer the fresh detail."""
        box = QMessageBox(QMessageBox.Warning, "다른 곳에서 바뀌었습니다",
                          message + "\n이 창에서 입력한 내용은 저장되지 않았습니다.", QMessageBox.NoButton, dialog)
        box.setTextFormat(Qt.PlainText)
        again = box.addButton("최신 내용으로 다시 열기", QMessageBox.AcceptRole)
        box.addButton("이 창 유지", QMessageBox.RejectRole)
        box.exec()
        if box.clickedButton() is not again:
            return
        owner = parent.window() if parent is not None else None
        dialog.reject()
        if hasattr(owner, "detail"):
            QTimer.singleShot(0, lambda: owner.detail(task["id"]))
    def complete_now():
        """The header's 완료: the same path as completing from the panel (Workspace.complete, with 변경 취소)."""
        if form_state()!=baseline and QMessageBox.question(
                dialog, "업무 완료", "입력한 변경은 저장하지 않고 이 업무를 완료할까요?",
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        owner = parent.window() if parent is not None else None
        if hasattr(owner, "complete"):
            owner.complete(task["id"])
        else:
            if not confirm_completion(dialog, completion.text()) or not store.set_status(task["id"], "끝남"):
                return
        current = next((item for item in store.tasks() if item["id"] == task["id"]), None)
        if current is None or current["status"] == "끝남":
            dialog.accept()
    def cancel_task():
        from .command_store import CommandService
        from .planning import PlanningStore

        if QMessageBox.question(dialog, "업무 취소", "이 업무를 취소할까요? 업무와 원본은 기록에 남습니다.",
                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        commands = CommandService(store)
        prior = commands.recent_task_change(task["id"])
        try:
            done = PlanningStore(store).archive_task(task["id"], cancel=True)
        except (ValueError, RuntimeError, DatabaseError) as exc:
            QMessageBox.warning(dialog, "업무 취소", str(exc))
            return
        owner = parent.window() if parent is not None else None
        if done:
            change = commands.recent_task_change(task["id"])
            if change and (not prior or prior["transaction"] != change["transaction"]) and hasattr(owner, "offer_task_undo"):
                owner.offer_task_undo(change["transaction"])
        else:
            QMessageBox.information(dialog, "업무 취소", "이미 보관했거나 끝난 업무입니다. 목록을 새로 고칩니다.")
        dialog.accept()  # the caller refreshes the list either way

    # The buttons live outside the scrolling tabs, so they stay visible. The destructive 업무 취소 is set apart from 변경 저장
    # by a rule and the width of the row, not just a gap.
    rule = QFrame()
    rule.setFrameShape(QFrame.Shape.HLine)
    rule.setFrameShadow(QFrame.Shadow.Sunken)
    root.addWidget(rule)
    habit_notice_row = QWidget()
    habit_notice_layout = QHBoxLayout(habit_notice_row)
    habit_notice_layout.setContentsMargins(0, 0, 0, 0)
    habit_notice = QLabel()
    habit_notice.setObjectName("task.detail.habitNotice")
    habit_notice.setTextFormat(Qt.TextFormat.PlainText)
    habit_notice.setWordWrap(True)
    habit_notice_layout.addWidget(habit_notice, 1)
    habit_undo = QPushButton("방금 만든 습관 취소")
    habit_undo.setObjectName("task.detail.habitUndo")
    habit_undo.setAutoDefault(False)
    habit_notice_layout.addWidget(habit_undo)
    habit_notice_row.hide()
    root.addWidget(habit_notice_row)
    created_habits = []

    def make_habit_from_task():
        from .qt_workspace_metadata import habit_from_task

        in_due = alarm_mode() == "due"
        clock_text = alarm_clock.text().strip()
        try:
            ids = habit_from_task(dialog, store, title=name.text().strip(), category_name=category.currentData() or None,
                                  start_days=alarm_days.value() if in_due else None,
                                  clock=clock_text if in_due and clock_text else None)
        except ValueError as exc:
            QMessageBox.warning(dialog, "습관 만들기", str(exc))
            return
        if ids:
            created_habits[:] = list(ids)
            habit_notice.setText(f"습관 {len(ids)}건을 만들었습니다. 편집·중지는 설정 › 업무 습관에서 합니다.")
            habit_undo.show()
            habit_notice_row.show()

    def undo_habits():
        from .qt_workspace_metadata import undo_created_habits

        try:
            undo_created_habits(store, list(created_habits))
        except ValueError as exc:
            QMessageBox.warning(dialog, "습관 만들기", str(exc))
            return
        created_habits.clear()
        habit_undo.hide()
        habit_notice.setText("방금 만든 습관을 취소했습니다.")

    habit_undo.clicked.connect(undo_habits)
    actions = QHBoxLayout()
    cancel = button("이 업무 취소하기…", cancel_task)
    cancel.setObjectName("task.detail.cancelTask")
    cancel.setAccessibleName("이 업무 취소하기")
    cancel.setToolTip("업무를 목록에서 내리고 취소한 업무로 기록에 남깁니다. 업무와 원본은 지워지지 않습니다.")
    cancel.setProperty("danger",True)
    cancel.setAutoDefault(False)
    actions.addWidget(cancel)
    make_habit = button("이 업무로 습관 만들기…", lambda: make_habit_from_task())
    make_habit.setObjectName("task.detail.makeHabit")
    make_habit.setAccessibleName("이 업무로 습관 만들기")
    make_habit.setAutoDefault(False)
    actions.addWidget(make_habit)
    actions.addStretch()
    close_button = button("닫기", dialog.reject)
    close_button.setObjectName("task.detail.close")
    close_button.setAutoDefault(False)
    actions.addWidget(close_button)
    save_button = button("변경 저장", save, True)
    save_button.setObjectName("task.detail.save")
    save_button.setDefault(True)
    actions.addWidget(save_button)
    root.addLayout(actions)
    dialog.task_columns = columns  # tests read the current column count
    if focus == "due":  # the right-click menu's 마감 변경…
        due.setFocus()
        due.selectAll()
    return dialog
