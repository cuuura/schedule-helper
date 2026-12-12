import tempfile
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlite3 import DatabaseError

from PySide6.QtCore import QIODevice, QSaveFile, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPainter, QPixmap
from PySide6.QtWidgets import (QApplication, QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QGridLayout, QGroupBox,
    QHBoxLayout, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QSizePolicy, QSpinBox, QTabWidget, QTextEdit,
    QToolButton, QVBoxLayout, QWidget)
from .attachments import FILE_TODO, export_for_open, file_label
from . import theme
from .operations import FieldError, TaskChangedError, check_details, reminder_value, save_details, task_plan
from .qt_common import button, fit_window_to_screen, heading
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

    def paintEvent(self, _):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        painter.setFont(self.font())
        text = self.fontMetrics().elidedText(self._full, Qt.TextElideMode.ElideMiddle, self.width())
        painter.drawText(self.rect(), int(Qt.AlignmentFlag.AlignVCenter | Qt.AlignmentFlag.AlignLeft), text)

    def sizeHint(self):
        return QSize(self.fontMetrics().horizontalAdvance(self._full) + 4, super().sizeHint().height())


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
    finish.setVisible(task["status"]!="끝남")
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
    reminder=entry(when,"알림 (한국 시각)",None,"YYYY-MM-DD HH:MM","reminder")
    if task["reminder_utc"]:
        reminder.setText(datetime.fromisoformat(task["reminder_utc"]).astimezone(kst).strftime("%Y-%m-%d %H:%M"))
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
    group_chip=_chip(task.get("group_title") or "묶음 없음","" if task.get("group_id") else "muted")
    group_chip.setObjectName("task.detail.groupChip")
    group_row.addWidget(group_chip)
    if task.get("group_id"):
        from .qt_workspace_metadata import show_work_groups

        see_group=button("묶음 보기",lambda: show_work_groups(dialog, store, [task["group_id"]]))
        see_group.setObjectName("task.detail.groupView")
        see_group.setProperty("small",True)
        group_row.addWidget(see_group)
    group_row.addStretch()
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
    columns=TwoColumns(when_card,content_card)
    columns.setObjectName("task.detail.columns")
    body_layout.addWidget(columns)
    body_layout.addWidget(more_toggle,0,Qt.AlignmentFlag.AlignLeft)
    body_layout.addWidget(more_card)
    body_layout.addStretch()
    tabs.addTab(_scrolling_tab(body),"기본")

    # ---- 습관
    habits = QWidget()
    habits_layout = QVBoxLayout(habits)
    habits_layout.setContentsMargins(2,10,2,10)
    habit_card, habit_form = card("습관 교정")
    habit_days = QSpinBox()
    habit_days.setRange(-1, 366)
    habit_days.setSpecialValueText("설정 없음")
    habit_days.setValue(task["habit_start_days"] if task.get("habit_start_days") is not None else -1)
    habit_form.addRow("알림 시작일 (마감 며칠 전)", habit_days)
    habit_clock = QLineEdit(task.get("habit_clock") or "")
    habit_clock.setPlaceholderText("HH:MM")
    habit_form.addRow("기본 알림 시각", habit_clock)
    habit_note = QLabel("이 업무에만 적용됩니다. 제목이 같은 업무를 세 건 이상 같게 고치면 설정에서 습관으로 제안합니다.")
    habit_note.setWordWrap(True)
    habit_note.setTextFormat(Qt.TextFormat.PlainText)
    habit_form.addRow(habit_note)
    all_habits = QPushButton("모든 습관 보기…")
    all_habits.setObjectName("task.detail.allHabits")

    def view_habits():
        from .qt_workspace_metadata import show_all_habits

        show_all_habits(dialog, store)

    all_habits.clicked.connect(view_habits)
    habit_form.addRow(all_habits)
    habits_layout.addWidget(habit_card)
    habits_layout.addStretch()
    tabs.addTab(_scrolling_tab(habits), "습관")

    originals=QTabWidget()
    for src in store.linked_sources(task["id"]):
        record=store.source(src["id"])
        if record: originals.addTab(source_view(record, store),src.get("number") or f"자료 {src['id']}")
    tabs.addTab(originals if originals.count() else QLabel("연결된 원본이 없습니다."),"원본·근거")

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
    render_links()
    refresh_memo_hint()

    def form_state():
        return (name.text(),due.text(),cutoff.text(),internal.text(),condition.text(),completion.text(),reminder.text(),
                recheck.text(),check_clock.text(),memo.toPlainText(),category.currentData(),priority.currentIndex(),
                anchor.currentIndex(),days.value(),status.currentText(),wait_mode.currentIndex(),
                tuple((i["url"],i["label"]) for i in link_items),habit_days.value(),habit_clock.text())
    baseline=form_state()

    def save():
        for _, note in problems.values():
            note.hide()
        try:
            if link_url.text().strip() and not add_link():  # an address typed but not added yet is not dropped silently
                return
            instant=reminder_value(task,reminder.text())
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
            corrected = {"habit_start_days": None if habit_days.value() < 0 else habit_days.value(),
                         "habit_clock": habit_clock.text().strip() or None}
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
    actions = QHBoxLayout()
    cancel = button("이 업무 취소하기…", cancel_task)
    cancel.setObjectName("task.detail.cancelTask")
    cancel.setAccessibleName("이 업무 취소하기")
    cancel.setToolTip("업무를 목록에서 내리고 취소한 업무로 기록에 남깁니다. 업무와 원본은 지워지지 않습니다.")
    cancel.setProperty("danger",True)
    cancel.setAutoDefault(False)
    actions.addWidget(cancel)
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
