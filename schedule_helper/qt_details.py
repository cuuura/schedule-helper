from datetime import datetime, timedelta, timezone

from PySide6.QtCore import Qt
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFormLayout, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QScrollArea, QSpinBox, QTabWidget, QTextEdit, QVBoxLayout, QWidget)
from .operations import deadline_change, save_details, task_plan
from .qt_input import button, heading


def confirm_completion(parent, question):
    dialog = QMessageBox(QMessageBox.Question, "업무 완료", question or "선택한 업무를 완료할까요?",
                         QMessageBox.Yes | QMessageBox.No, parent)
    dialog.setTextFormat(Qt.PlainText)
    return dialog.exec() == QMessageBox.Yes


def source_view(record):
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


def show_task(parent,store,task):
    dialog=QDialog(parent)
    dialog.setWindowTitle("업무 상세")
    dialog.resize(650,640)
    root=QVBoxLayout(dialog)
    root.addWidget(heading("업무 상세"))
    tabs=QTabWidget()
    root.addWidget(tabs)
    page=QWidget()
    form=QFormLayout(page)
    tabs.addTab(page,"일정·상태")
    plan=task_plan(store,task["id"])
    def entry(label,value="",hint=""):
        field=QLineEdit(value or "")
        field.setPlaceholderText(hint)
        form.addRow(label,field)
        return field
    name=entry("업무명",task["title"])
    category=entry("구분",task["category"])
    due=entry("실제 마감",task["due"],"YYYY-MM-DD")
    cutoff=entry("명시 마감 시각",plan.get("due_time"),"HH:MM")
    internal=entry("내부 취합 마감",plan.get("internal_due"),"YYYY-MM-DD")
    condition=entry("마감 조건",plan.get("condition"))
    completion=entry("완료 확인 문구",plan.get("completion_check"))
    reminder=entry("알림 (한국 시각)",None,"YYYY-MM-DD HH:MM")
    kst=timezone(timedelta(hours=9))
    if task["reminder_utc"]:
        reminder.setText(datetime.fromisoformat(task["reminder_utc"]).astimezone(kst).strftime("%Y-%m-%d %H:%M"))
    priority=QComboBox()
    priority.addItems(["보통","중요","긴급"])
    priority.setCurrentIndex(plan.get("priority",0))
    form.addRow("우선순위",priority)
    anchor=QComboBox()
    anchor.addItem("이 업무의 마감",None)
    for other in store.tasks():
        if other["id"]!=task["id"]:
            anchor.addItem(other["title"],other["id"])
    for row in store._connection.execute("SELECT DISTINCT name FROM academic_events ORDER BY name"):
        anchor.addItem("학사 · "+row[0],row[0])
    anchor.setCurrentIndex(max(0,anchor.findData(plan.get("anchor_task") or plan.get("anchor_event"))))
    form.addRow("착수 기준",anchor)
    days=QSpinBox()
    days.setRange(0,366)
    days.setValue(plan.get("lead_days",0))
    days.setSuffix(" 근무일 전")
    form.addRow("권장 착수",days)
    status=QComboBox()
    status.addItems(["할 일","하는 중","기다리는 중","끝남"])
    status.setCurrentText(task["status"])
    form.addRow("상태",status)
    recheck=entry("대기 재확인 날짜",task["recheck_date"],"YYYY-MM-DD")
    check_clock=entry("재확인 시각 (한국 시각)",task.get("recheck_time"),"HH:MM · 선택")
    def update_recheck(*_):
        waiting = status.currentText() == "기다리는 중"
        recheck.setEnabled(waiting)
        check_clock.setEnabled(waiting)
    status.currentTextChanged.connect(update_recheck)
    update_recheck()
    originals=QTabWidget()
    for src in store.linked_sources(task["id"]):
        record=store.source(src["id"])
        if record: originals.addTab(source_view(record),src.get("number") or f"자료 {src['id']}")
    tabs.addTab(originals if originals.count() else QLabel("연결된 원본이 없습니다."),"연결 원본·근거")
    def save():
        try:
            now=reminder.text().strip()
            rtc=datetime.strptime(now,"%Y-%m-%d %H:%M").replace(tzinfo=kst).astimezone(timezone.utc) if now else None
            instant=rtc.strftime("%Y-%m-%dT%H:%M:%S.%f")+"0Z" if rtc else None
            anchor_value=anchor.currentData()
            updated={"internal_due":internal.text(),"due_time":cutoff.text().strip(),"condition":condition.text(),
                     "completion_check":completion.text(),"priority":priority.currentIndex(),"lead_days":days.value(),
                     "anchor_task":anchor_value if isinstance(anchor_value,int) else None,
                     "anchor_event":anchor_value if isinstance(anchor_value,str) else None}
            if (status.currentText() == "끝남" and task["status"] != "끝남"
                    and not confirm_completion(dialog, completion.text())):
                return
            _, _, change = deadline_change(task, due.text().strip(), cutoff.text().strip())
            if change and QMessageBox.question(
                    dialog, "실제 마감 변경", f"{change}\n실제 마감을 변경할까요?",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                return
            save_details(store,task,name.text(),due.text(),updated,category.text(),recheck.text(),instant,
                         status=status.currentText(), recheck_time=check_clock.text().strip())
            dialog.accept()
        except (ValueError,RuntimeError) as exc:
            QMessageBox.warning(dialog,"입력 확인",str(exc))
    root.addWidget(button("변경 저장",save,True))
    return dialog.exec()
