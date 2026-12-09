import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlite3 import DatabaseError

from PySide6.QtCore import QIODevice, QSaveFile, Qt, QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QPixmap
from PySide6.QtWidgets import (QComboBox, QDialog, QFileDialog, QFormLayout, QFrame, QHBoxLayout, QLabel,
    QLineEdit, QMessageBox, QPushButton, QScrollArea, QSpinBox, QTabWidget, QTextEdit, QVBoxLayout, QWidget)
from .attachments import FILE_TODO, export_for_open, file_label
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
    return area


def show_task(parent,store,task,focus=None):
    dialog = build_task_dialog(parent, store, task, focus)
    fit_window_to_screen(dialog)
    return dialog.exec()


def build_task_dialog(parent,store,task,focus=None):
    from .task_semantics import DEADLINE_LABELS, IMPORTANCE_LABELS

    dialog=QDialog(parent)
    dialog.setWindowTitle("업무 상세")
    dialog.resize(650,760)
    root=QVBoxLayout(dialog)
    root.addWidget(heading("업무 상세"))
    tabs=QTabWidget()
    tabs.setObjectName("task.detail.tabs")
    root.addWidget(tabs, 1)
    page=QWidget()
    form=QFormLayout(page)
    tabs.addTab(_scrolling_tab(page),"일정·상태")
    if task.get("group_id"):
        from .qt_workspace_metadata import show_work_groups

        form.addRow(button("업무 묶음 보기…", lambda: show_work_groups(dialog, store, [task["group_id"]])))
    plan=task_plan(store,task["id"])
    problems={}
    def entry(label,value="",hint="",key=None):
        field=QLineEdit(value or "")
        field.setPlaceholderText(hint)
        form.addRow(label,field)
        if key:
            note=QLabel()
            note.setObjectName("task.detail.error."+key)
            note.setAccessibleName(label+" 오류")
            note.setStyleSheet("color:#B42318")
            note.setWordWrap(True)
            note.setTextFormat(Qt.TextFormat.PlainText)
            note.hide()
            form.addRow(note)
            problems[key]=(field,note)
        return field
    name=entry("업무명",task["title"])
    category=QComboBox()
    category.setAccessibleName("업무 구분")
    category.addItem("미분류", "")
    for row in store.categories():
        category.addItem(row["name"], row["name"])
    if task["category"] and category.findData(task["category"]) < 0:
        category.addItem(task["category"] + " · 보관", task["category"])
    category.setCurrentIndex(max(0, category.findData(task["category"])))
    form.addRow("업무 구분", category)
    from .qt_board import category_legend
    category.setToolTip(category_legend(store.categories()))
    due=entry("실제 마감",task["due"],"YYYY-MM-DD","due")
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
        form.addRow("마감 근거", evidence)
    from .task_recommendations import schedule_labels

    from .display_text import current_day

    schedule = list(schedule_labels(task, current_day()))
    if task.get("period_evidence") and task["period_evidence"] != task.get("deadline_raw"):
        schedule.append(task["period_evidence"])
    if schedule:
        plans = QLabel("\n".join(schedule))
        plans.setWordWrap(True)
        plans.setTextFormat(Qt.TextFormat.PlainText)
        form.addRow("기간·권장 처리일", plans)
    cutoff=entry("명시 마감 시각",plan.get("due_time"),"HH:MM","cutoff")
    internal=entry("내부 취합 마감",plan.get("internal_due"),"YYYY-MM-DD","internal")
    condition=entry("마감 조건",plan.get("condition"))
    completion=entry("완료 확인 문구",plan.get("completion_check"))
    from PySide6.QtWidgets import QPlainTextEdit

    from .task_semantics import MEMO_LIMIT
    memo=QPlainTextEdit(task.get("memo") or "")
    memo.setObjectName("task.detail.memo")
    memo.setAccessibleName("업무 메모")
    memo.setPlaceholderText("이 업무에만 남기는 메모 (여러 줄 · 최대 2,000자). 원본 자료의 메모와는 별개입니다.")
    memo.setFixedHeight(84)
    memo.setTabChangesFocus(True)
    form.addRow("메모",memo)
    memo_note=QLabel()
    memo_note.setObjectName("task.detail.error.memo")
    memo_note.setAccessibleName("메모 오류")
    memo_note.setStyleSheet("color:#B42318")
    memo_note.setWordWrap(True)
    memo_note.setTextFormat(Qt.TextFormat.PlainText)
    memo_note.hide()
    form.addRow(memo_note)
    problems["memo"]=(memo,memo_note)
    def memo_length():
        size=len(memo.toPlainText().strip())
        memo_note.setText(f"메모는 {MEMO_LIMIT:,}자까지 입력할 수 있습니다. (현재 {size:,}자)" if size>MEMO_LIMIT else "")
        memo_note.setVisible(size>MEMO_LIMIT)
    memo.textChanged.connect(memo_length)
    habits = QWidget()
    habit_form = QFormLayout(habits)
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
    tabs.addTab(_scrolling_tab(habits), "습관 교정")
    reminder=entry("알림 (한국 시각)",None,"YYYY-MM-DD HH:MM","reminder")
    kst=timezone(timedelta(hours=9))
    if task["reminder_utc"]:
        reminder.setText(datetime.fromisoformat(task["reminder_utc"]).astimezone(kst).strftime("%Y-%m-%d %H:%M"))
    priority=QComboBox()
    priority.addItems(IMPORTANCE_LABELS)
    priority.setCurrentIndex(task.get("importance", plan.get("priority", 0)))
    form.addRow("중요도",priority)
    anchor=QComboBox()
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
    recheck=entry("대기 재확인 날짜",task["recheck_date"],"YYYY-MM-DD","recheck")
    recheck.setAccessibleName("대기 재확인 날짜")
    check_clock=entry("재확인 시각 (한국 시각)",task.get("recheck_time"),"HH:MM · 선택","recheck_time")
    wait_mode=QComboBox()
    wait_mode.setAccessibleName("대기 방식")
    wait_mode.addItems(WAIT_MODES)
    wait_mode.setCurrentIndex(1 if auto_return_enabled(store._connection, task["id"]) else 0)
    form.addRow("대기 방식",wait_mode)
    def update_recheck(*_):
        waiting = status.currentText() == "기다리는 중"
        wait_mode.setEnabled(waiting)
        wait_mode.setVisible(waiting)
        form.labelForField(wait_mode).setVisible(waiting)
        recheck.setEnabled(waiting)
        check_clock.setEnabled(waiting)
    status.currentTextChanged.connect(update_recheck)
    update_recheck()
    originals=QTabWidget()
    for src in store.linked_sources(task["id"]):
        record=store.source(src["id"])
        if record: originals.addTab(source_view(record, store),src.get("number") or f"자료 {src['id']}")
    tabs.addTab(originals if originals.count() else QLabel("연결된 원본이 없습니다."),"연결 원본·근거")
    def save():
        for _, note in problems.values():
            note.hide()
        try:
            instant=reminder_value(task,reminder.text())
            anchor_value=anchor.currentData()
            academic_id = int(anchor_value.split(":", 1)[1]) if isinstance(anchor_value,str) and anchor_value.startswith("academic:") else None
            legacy_name = anchor_value.split(":", 1)[1] if isinstance(anchor_value,str) and anchor_value.startswith("legacy:") else None
            updated={"internal_due":internal.text(),"due_time":cutoff.text().strip(),"condition":condition.text(),
                     "completion_check":completion.text(),"priority":priority.currentIndex() if priority.currentIndex()<3 else 0,
                     "importance":priority.currentIndex(),"lead_days":days.value(),
                     "anchor_task":anchor_value if isinstance(anchor_value,int) else None,
                     "anchor_event":legacy_name,"anchor_event_id":academic_id,"memo":memo.toPlainText()}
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
    cancel.setStyleSheet("QPushButton{color:#B42318;border-color:#E3B5AF;}QPushButton:hover{background:#FDF1EF;border-color:#B42318;}")
    actions.addWidget(cancel)
    actions.addStretch()
    save_button = button("변경 저장", save, True)
    save_button.setObjectName("task.detail.save")
    actions.addWidget(save_button)
    root.addLayout(actions)
    if focus == "due":  # the right-click menu's 마감 변경…
        due.setFocus()
        due.selectAll()
    return dialog
