"""Native controls for managed work categories, work habits, and work groups."""
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor
from PySide6.QtWidgets import (
    QCheckBox, QColorDialog, QComboBox, QDialog, QDialogButtonBox, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSpinBox, QStackedWidget, QVBoxLayout, QWidget,
)
from sqlite3 import Error as DatabaseError

from .desktop_timing import MODE_LABELS
from .workspace_metadata import HABIT_LABELS, LEGACY_HABIT_LABEL, OFFERED_HABIT_KINDS

# The color a new 업무 구분 starts with is user data (stored with the category), so it does not follow the theme.
DEFAULT_CATEGORY_COLOR = QColor(100, 116, 139).name().upper()


def _button(text, action, name=""):
    button = QPushButton(text)
    if name:
        button.setObjectName(name)
        button.setAccessibleName(text)
    button.clicked.connect(action)
    return button


def _label(text=""):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


def _actions(layout, *controls, per_row=3):
    """Buttons in rows of at most ``per_row`` (balanced: four become 2 + 2, six 3 + 3), so that the page never needs a
    horizontal scroll bar at 900 px or at the window's minimum width (SW-03)."""
    rows = max(1, -(-len(controls) // per_row))
    size = -(-len(controls) // rows)
    for start in range(0, len(controls), size):
        row = QHBoxLayout()
        for control in controls[start:start + size]:
            row.addWidget(control)
        row.addStretch()
        layout.addLayout(row)


def _choice(values):
    field = QComboBox()
    for label, value in values:
        field.addItem(label, value)
    return field


class _Declined(Exception):
    """The user answered no to a confirmation inside a save dialog; the dialog stays open."""


def _save_dialog(dialog, layout, operation):
    status = _label()
    layout.addWidget(status)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    actions.button(QDialogButtonBox.Save).setText("저장")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    layout.addWidget(actions)

    def accept():
        try:
            operation()
        except _Declined:
            return
        except (ValueError, DatabaseError) as error:
            status.setText(str(error))
            return
        dialog.accept()

    actions.accepted.connect(accept)
    actions.rejected.connect(dialog.reject)
    return dialog.exec() == QDialog.Accepted


def _category_editor(parent, store, row):
    dialog = QDialog(parent)
    dialog.setWindowTitle("업무 구분 편집")
    root = QVBoxLayout(dialog)
    form = QFormLayout()
    root.addLayout(form)
    name = QLineEdit(row.get("name", ""))
    name.setMinimumWidth(200)
    color = QLineEdit(row.get("color", DEFAULT_CATEGORY_COLOR))
    color.setMaxLength(7)

    def choose_color():
        selected = QColorDialog.getColor(QColor(color.text()), dialog, "업무 구분 색상")
        if selected.isValid():
            color.setText(selected.name().upper())

    colors = QHBoxLayout()
    colors.addWidget(color)
    colors.addWidget(_button("색상 선택…", choose_color))
    order = QSpinBox()
    order.setRange(0, 9999)
    order.setValue(row.get("sort_order", 100))
    notice = _choice((("전역 설정 사용", -1), *((label, i) for i, label in enumerate(MODE_LABELS))))
    recorded = store.get_setting("notification_category:" + name.text())
    notice.setCurrentIndex(int(recorded) + 1 if recorded in {"0", "1", "2", "3"} else 0)
    calendar, board = QCheckBox("달력 표시"), QCheckBox("진행판 표시")
    calendar.setChecked(bool(row.get("show_calendar", True)))
    board.setChecked(bool(row.get("show_board", True)))
    form.addRow("이름", name)
    form.addRow("색상", colors)
    form.addRow("표시 순서", order)
    form.addRow("알림 강도", notice)
    form.addRow(calendar)
    form.addRow(board)
    return _save_dialog(dialog, root, lambda: store.save_category(
        name.text(), color.text(), category_id=row.get("id"), sort_order=order.value(),
        show_calendar=calendar.isChecked(), show_board=board.isChecked(), notification=notice.currentData(),
    ))


def _habit_editor(parent, store, row):
    dialog = QDialog(parent)
    dialog.setWindowTitle("업무 습관 편집")
    root = QVBoxLayout(dialog)
    form = QFormLayout()
    root.addLayout(form)
    match = QLineEdit(row.get("match_text", ""))
    match.setPlaceholderText("예: 연말 정산")
    match.setMinimumWidth(240)
    legacy = row.get("kind") == "split"  # 업무 분리: only the removed AI analysis used it; shown so it can be stopped
    kind = _choice(((LEGACY_HABIT_LABEL, "split"),) if legacy else ((HABIT_LABELS[value], value) for value in OFFERED_HABIT_KINDS))
    kind.setCurrentIndex(max(0, kind.findData(row.get("kind"))))
    category = _choice((item["name"], str(item["id"])) for item in store.categories())
    if row.get("kind") == "category" and category.findData(row.get("effect")) < 0:
        # The rule's category was archived: show it instead of silently selecting the first category.
        archived = next((item["name"] for item in store.categories(include_archived=True)
                         if str(item["id"]) == row.get("effect")), "보관한 구분")
        category.addItem(archived + " · 보관", row.get("effect"))
    days = QSpinBox()
    days.setRange(0, 366)
    days.setSuffix("일 전")
    split = _choice((("한 업무로 묶기", "combine"), ("독립 결과물 분리", "separate")))
    clock = QLineEdit()
    clock.setPlaceholderText("HH:MM")
    value_control = QStackedWidget()
    fields = {"category": category, "reminder_start": days, "split": split, "default_clock": clock}
    for field in fields.values():
        value_control.addWidget(field)
    for field in (category, split):
        field.setCurrentIndex(max(0, field.findData(row.get("effect"))))
    if row.get("kind") == "reminder_start":
        days.setValue(int(row["effect"]))
    if row.get("kind") == "default_clock":
        clock.setText(row["effect"])
    kind.currentIndexChanged.connect(lambda: value_control.setCurrentWidget(fields[kind.currentData()]))
    value_control.setCurrentWidget(fields[kind.currentData()])
    priority = QSpinBox()
    priority.setRange(0, 100)
    priority.setValue(row.get("priority", 0))
    enabled = QCheckBox("사용")
    enabled.setChecked(bool(row.get("enabled", True)))
    if legacy:
        old = _label("이 종류는 더 이상 쓰이지 않습니다. 필요 없으면 ‘사용’을 끄고 저장해 중지하세요.")
        form.addRow(old)
    form.addRow("입력에 포함된 문구", match)
    form.addRow("동작", kind)
    form.addRow("적용 값", value_control)
    form.addRow("우선순위", priority)
    form.addRow(enabled)

    def save():
        selected = kind.currentData()
        effect = {"category": category.currentData(), "reminder_start": str(days.value()),
                  "split": split.currentData(), "default_clock": clock.text().strip()}[selected]
        store.save_habit(selected, match.text(), effect, priority=priority.value(), enabled=enabled.isChecked(),
                         habit_id=row.get("id"), expected_revision=row.get("revision"))

    return _save_dialog(dialog, root, save)


def habit_sentence(row, names):
    """One habit as the sentence the settings list and 모든 습관 보기 show."""
    value = row["effect"]
    if row["kind"] == "category":
        description = f"‘{names.get(value, '보관한 구분')}’ 구분을 제안합니다."
    elif row["kind"] == "reminder_start":
        description = f"마감 {value}일 전부터 알립니다."
    elif row["kind"] == "split":
        description = (f"{LEGACY_HABIT_LABEL}: " + ("기한과 목적이 같은 항목을 한 업무로 묶습니다." if value == "combine"
                                                  else "독립 결과물마다 업무를 나눕니다."))
    else:
        description = f"기본 알림 시각을 {value}으로 사용합니다."
    priority = f" · 우선순위 {row['priority']}" if row.get("priority") else ""  # ES-06: same text, different priority
    state = " · 중지" if not row["enabled"] else ""
    return f"‘{row['match_text']}’ 자료에서 {description}{priority}{state}"


HABIT_ACTOR = "manual"  # a person's own change in a dialog (same value as desktop.py's manual registration)
_CONFLICT_TEXT = ("같은 문구의 다른 습관과 겹쳐 그 칸은 자동으로 채워지지 않습니다. "
                  "설정 › 업무 습관에서 우선순위를 정하세요.")


def _overlap(habits, kind, phrase, effect):
    """What ``workspace_metadata._refuse_overlap`` would say for a new priority-0 habit: 'same' (identical rule exists),
    'refused' (another value for an overlapping phrase at the same priority) or '' (fine).  Uses the matcher's folding."""
    from .workspace_metadata import _fold

    phrase, found = _fold(phrase), ""
    for row in habits:
        if row["kind"] != kind or not row["enabled"] or row.get("priority", 0) != 0:
            continue
        other = _fold(row["match_text"])
        if phrase == other and row["effect"] == effect:
            return "same"
        if row["effect"] != effect and (phrase in other or other in phrase):
            found = "refused"
    return found


def habit_from_task(parent, store, *, title, category_name, start_days, clock):
    """업무 상세 › 이 업무로 습관 만들기…: one dialog that turns a task's category / 알림 시작일 / 기본 알림 시각 into 습관
    rules (§5.3, AT-23).  The task itself is not changed.  Returns the new habit ids (one transaction), [] on cancel."""
    from .workspace_metadata import _fold

    dialog = QDialog(parent)
    dialog.setWindowTitle("이 업무로 습관 만들기")
    root = QVBoxLayout(dialog)
    match = QLineEdit(title or "")
    match.setObjectName("habitFromTask.match")
    match.setMinimumWidth(320)
    form = QFormLayout()
    form.addRow("입력에 포함된 문구", match)
    root.addLayout(form)
    root.addWidget(_label("업무명을 줄여 쓰면 비슷한 업무에도 적용됩니다."))
    root.addWidget(_label("이 문구가 들어간 새 업무에 채울 값"))
    active = {item["name"]: str(item["id"]) for item in store.categories()}
    archived = {item["name"] for item in store.categories(include_archived=True)} - set(active)
    clock = (clock or "").strip()
    entries = []  # (kind, effect or None, label, name, missing-reason)
    if category_name and category_name in active:
        entries.append(("category", active[category_name], f"업무 구분 → {category_name}", "habitFromTask.category", ""))
    else:
        reason = " (보관된 구분)" if category_name in archived else " (값 없음)"
        entries.append(("category", None, f"업무 구분 → {category_name or '없음'}", "habitFromTask.category", reason))
    if start_days is None or str(start_days).strip() == "":
        entries.append(("reminder_start", None, "알림 시작일", "habitFromTask.reminderStart", " (값 없음)"))
    else:
        days = str(int(start_days))
        entries.append(("reminder_start", days, f"알림 시작일 → 마감 {days}일 전", "habitFromTask.reminderStart", ""))
    if clock:
        entries.append(("default_clock", clock, f"기본 알림 시각 → {clock}", "habitFromTask.defaultClock", ""))
    else:
        entries.append(("default_clock", None, "기본 알림 시각", "habitFromTask.defaultClock", " (값 없음)"))
    boxes = []
    for kind, effect, text, name, reason in entries:
        box = QCheckBox(text)
        box.setObjectName(name)
        box.setProperty("base_text", text)
        box.stateChanged.connect(lambda *_: update_save())
        root.addWidget(box)
        boxes.append((box, kind, effect, reason))
    conflict = _label(_CONFLICT_TEXT)
    conflict.setObjectName("habitFromTask.conflict")
    root.addWidget(conflict)
    root.addWidget(_label("체크한 항목마다 습관이 하나씩 설정 › 업무 습관에 추가됩니다. 이 업무는 바뀌지 않습니다."))
    status = _label()
    status.setObjectName("habitFromTask.error")
    root.addWidget(status)
    actions = QDialogButtonBox(QDialogButtonBox.Save | QDialogButtonBox.Cancel)
    save_button = actions.button(QDialogButtonBox.Save)
    save_button.setObjectName("habitFromTask.save")
    actions.button(QDialogButtonBox.Cancel).setText("취소")
    root.addWidget(actions)
    state = {"enabled": set()}

    def refresh_rules():
        habits = store.work_habits()
        phrase = match.text()
        warn = False
        previous = {id(box): box.isChecked() for box, *_ in boxes}
        old_enabled = state["enabled"]
        state["enabled"] = set()
        for box, kind, effect, reason in boxes:
            why = reason
            if not why:
                verdict = _overlap(habits, kind, phrase, effect) if phrase.strip() else ""
                if verdict == "same":
                    why = " (이미 있음)"
                elif verdict == "refused":
                    why = " (다른 값의 습관이 있음)"
                elif any(r["kind"] == kind and r["enabled"] and _fold(r["match_text"]) == _fold(phrase)
                         and r["effect"] != effect for r in habits) and phrase.strip():
                    warn = True
            box.blockSignals(True)
            box.setText(box.property("base_text") + why)
            box.setEnabled(not why)
            if not why:
                state["enabled"].add(id(box))
                box.setChecked(previous[id(box)] if id(box) in old_enabled else True)
            else:
                box.setChecked(False)
            box.blockSignals(False)
        conflict.setVisible(warn)
        update_save()

    def update_save():
        count = sum(1 for box, *_ in boxes if box.isEnabled() and box.isChecked())
        save_button.setText(f"습관 {count}개 저장")
        save_button.setEnabled(count > 0 and bool(match.text().strip()))

    created = []

    def accept():
        phrase = match.text().strip()
        stopped = {(row["kind"], _fold(row["match_text"]), row["effect"]): row["id"] for row in store.work_habits()
                   if not row["enabled"] and row.get("priority", 0) == 0}
        add, revive = [], []
        for box, kind, effect, _ in boxes:
            if not (box.isEnabled() and box.isChecked()):
                continue
            again = stopped.get((kind, _fold(phrase), effect))
            if again is not None:  # the same rule was stopped before (e.g. made and cancelled): use it again, no copy
                revive.append({"id": again, "match_text": phrase, "enabled": True})
            else:
                add.append({"kind": kind, "match_text": phrase, "effect": effect, "priority": 0})
        try:
            outcome = store.apply_habit_changes(add=add, update=revive, actor=HABIT_ACTOR)
        except (ValueError, DatabaseError) as error:
            status.setText(str(error))
            return
        created.extend(outcome["added"] + outcome["updated"])
        revisions = {row["id"]: row["revision"] for row in store.work_habits()}
        _CREATED_REVISIONS.update((habit_id, revisions[habit_id]) for habit_id in created if habit_id in revisions)
        from .metadata_bus import notify

        notify()
        dialog.accept()

    match.textChanged.connect(lambda *_: refresh_rules())
    actions.accepted.connect(accept)
    actions.rejected.connect(dialog.reject)
    refresh_rules()
    return list(created) if dialog.exec() == QDialog.Accepted else []


_CREATED_REVISIONS = {}  # habit id -> revision right after habit_from_task made or re-enabled it


def undo_created_habits(store, ids):
    """Stop habits that ``habit_from_task`` just made or re-enabled (the undo of that action), in one transaction.  One
    that was edited or stopped since (revision changed) or no longer exists is skipped silently, never overwritten."""
    current = {row["id"]: row for row in store.work_habits()}
    stop = [habit_id for habit_id in ids if habit_id in current and current[habit_id]["enabled"]
            and current[habit_id]["revision"] == _CREATED_REVISIONS.get(habit_id)]
    if stop:
        store.apply_habit_changes(disable=stop, actor=HABIT_ACTOR)
    from .metadata_bus import notify

    notify()


class _Section(QWidget):
    """One settings page worth of the metadata panel; reloads the shared lists whenever it is shown."""

    def __init__(self, refresh):
        super().__init__()
        self._refresh = refresh

    def showEvent(self, event):
        self._refresh()
        super().showEvent(event)


class WorkspaceMetadataPanel(QWidget):
    """Both halves share one store and one refresh: ``categories_section`` is the 업무 구분 settings page and
    ``habits_section`` the 업무 습관 page. Standalone the panel shows both stacked; the workspace moves each
    section onto its own settings page."""

    def __init__(self, store, changed):
        super().__init__()
        self.store = store
        self.changed = changed
        from .metadata_bus import follow

        follow(self, self.refresh_if_changed)  # e.g. 업무 상세 › 이 업무로 습관 만들기 while this page is open
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.notice = _label()
        self.category_notice = _label()
        self.categories_section = _Section(self.refresh)
        self.categories_section.setObjectName("meta.categoriesSection")
        category_layout = QVBoxLayout(self.categories_section)
        category_layout.setContentsMargins(0, 0, 0, 0)
        categories, self.category_rows = self._group(category_layout, "업무 구분")
        self.category_rows.setAccessibleName("등록된 업무 구분")
        self.category_rows.setMinimumHeight(125)
        _actions(categories, _button("구분 추가…", lambda: self._category(), "meta.categoryAdd"),
                 _button("선택 구분 편집…", lambda: self._edit_selected(self.category_rows, self._category), "meta.categoryEdit"),
                 _button("소속 업무 이동…", self._move_category, "meta.categoryMove"),
                 _button("구분 보관", lambda: self._remove_category(True), "meta.categoryArchive"),
                 _button("사용 재개", self._restore_category, "meta.categoryRestore"), _button("구분 삭제…", lambda: self._remove_category(False), "meta.categoryDelete"))
        categories.addWidget(self.category_notice)
        category_layout.addStretch()
        layout.addWidget(self.categories_section)
        self.habits_section = _Section(self.refresh)
        self.habits_section.setObjectName("meta.habitsSection")
        habit_layout = QVBoxLayout(self.habits_section)
        habit_layout.setContentsMargins(0, 0, 0, 0)
        habits, self.habit_rows = self._group(habit_layout, "자동 채움 규칙")
        habits.parentWidget().setObjectName("meta.rulesGroup")
        habits.insertWidget(0, _label("업무 제목이나 원문에 정해 둔 글자가 들어 있으면 업무 구분, 알림 시작일, 기본 알림 시각을 "
                                      "자동으로 채웁니다. 직접 등록 창과 AI 앱의 등록에 적용되며, 등록 전에 바꿀 수 있습니다."))
        self.habit_rows.setAccessibleName("등록된 업무 습관")
        self.habit_empty = _label("아직 등록한 규칙이 없습니다. 예: ‘공문’이 들어간 업무는 업무 구분 ‘학사’로 채우기. "
                                  "[습관 추가…]로 만들거나 AI 앱에 “공문이 들어가면 학사로 분류해줘”라고 말하세요.")
        self.habit_empty.setObjectName("meta.habitEmpty")
        habits.insertWidget(2, self.habit_empty)
        _actions(habits, _button("습관 추가…", lambda: self._habit(), "meta.habitAdd"),
                 _button("선택 습관 편집…", lambda: self._edit_selected(self.habit_rows, self._habit), "meta.habitEdit"),
                 _button("습관 중지", self._stop_habit, "meta.habitStop"), _button("변경 되돌리기", self._undo_habit, "meta.habitUndo"))
        heading = _label("반복 수정 제안")
        heading.setObjectName("meta.suggestionHeading")
        heading.setStyleSheet("font-weight:600;margin-top:8px;")
        habits.addWidget(heading)
        auto = QCheckBox("반복 수정에서 자동으로 습관 제안")
        auto.setObjectName("meta.autoLearning")
        auto.setToolTip("같은 제목의 업무를 세 번 같은 값으로 고치면 규칙으로 만들지 제안합니다. 승인하기 전에는 규칙이 만들어지지 않습니다.")
        auto.setChecked(store.get_setting("rule_auto_learning", "0") == "1")
        auto.toggled.connect(self._toggle_learning)
        habits.addWidget(auto)
        self.suggestion_rows = QListWidget()
        self.suggestion_rows.setMaximumHeight(120)
        self.suggestion_rows.setAccessibleName("반복 수정 기반 습관 제안")
        self.suggestion_rows.currentItemChanged.connect(lambda *_: self._sync_suggestion_buttons())
        habits.addWidget(self.suggestion_rows)
        self.suggestion_buttons = {}
        _actions(habits, *(self.suggestion_buttons.setdefault(name, _button(text, action, name)) for name, text, action in (
            ("meta.suggestionScan", "반복 수정 검토", self._scan_suggestions),
            ("meta.suggestionApprove", "제안 승인…", self._review_suggestion),
            ("meta.suggestionDismiss", "제안 제외", self._dismiss_suggestion),
            ("meta.suggestionUndo", "제안 승인 취소", self._undo_suggestion))))
        self._sync_suggestion_buttons()
        routine = QGroupBox("정기 준비 알림")
        routine.setObjectName("meta.routineGroup")
        routine_body = QVBoxLayout(routine)
        routine_body.addWidget(_label("같은 업무를 매일 또는 매주 세 번 이어 끝내면 ‘정기 준비 알림’을 만들지 제안합니다. "
                                      "제안은 검토 항목으로 나타나며, 승인하기 전에는 알림이 만들어지지 않습니다. 위의 자동 채움 규칙과는 별개입니다."))
        completion = QCheckBox("완료 기록에서 준비 알림 제안")
        completion.setObjectName("meta.completionLearning")
        completion.setToolTip("같은 업무를 매일·매주 세 번 이어 끝내면 준비 알림을 제안합니다. 기본은 꺼짐이며, 승인 전에는 알림이 만들어지지 않습니다.")
        completion.setChecked(store.get_setting("completion_learning", "0") == "1")
        completion.toggled.connect(self._toggle_completion_learning)
        routine_body.addWidget(completion)
        habit_layout.addWidget(routine)
        habit_layout.addWidget(self.notice)
        habit_layout.addStretch()
        layout.addWidget(self.habits_section)
        self.refresh()

    @staticmethod
    def _group(layout, title):
        group = QGroupBox(title)
        body = QVBoxLayout(group)
        listing = QListWidget()
        listing.setMinimumHeight(95)
        listing.setMaximumHeight(175)
        body.addWidget(listing)
        layout.addWidget(group)
        return body, listing

    @staticmethod
    def _selected(listing):
        item = listing.currentItem()
        return item.data(Qt.UserRole) if item else None

    @staticmethod
    def _row(listing, title, data):
        item = QListWidgetItem(title)
        item.setData(Qt.UserRole, data)
        listing.addItem(item)
        return item

    def refresh(self):
        self.category_rows.clear()
        self.habit_rows.clear()
        rows, habits = self.store.categories(include_archived=True), self.store.work_habits()
        previous, self._shown = getattr(self, "_shown", None), repr((rows, habits))
        if previous is not None and previous != self._shown:
            from .metadata_bus import notify

            notify()  # open forms (빠른 입력 popup) follow the new 구분 and 습관 (ES-08, ES-09)
        names = {str(row["id"]): row["name"] for row in rows}
        for row in rows:
            state = " · 보관" if row["archived"] else ""
            self._row(self.category_rows, row["name"] + state, row).setToolTip(f"표시 순서 {row['sort_order']} · {row['color']}")
        known = getattr(self, "_habit_ids", None)  # id -> enabled when last shown
        self._habit_ids = {row["id"]: bool(row["enabled"]) for row in habits}
        newest = None
        for row in habits:
            item = self._row(self.habit_rows, habit_sentence(row, names), row)
            if known is not None and row["enabled"] and not known.get(row["id"], False):
                newest = item  # added or turned back on elsewhere (업무 상세, AI 앱) while open: show it, not below the fold
        if newest is not None:
            self.habit_rows.setCurrentItem(newest)
            self.habit_rows.scrollToItem(newest)
        self.habit_empty.setVisible(not habits)
        self._load_suggestions(self.store.habit_suggestions(include_resolved=True))

    def refresh_if_changed(self):
        """Another process (the AI app's MCP server) wrote categories or habits: redraw only then, so the selection
        in the lists survives the workspace's periodic refresh."""
        if repr((self.store.categories(include_archived=True), self.store.work_habits())) != getattr(self, "_shown", None):
            self.refresh()

    def showEvent(self, event):
        self.refresh()
        super().showEvent(event)

    def _run(self, operation, notice=None):
        notice = notice or self.notice
        try:
            if operation() is False:
                notice.setText("바뀐 것이 없습니다.")
                return
            notice.setText("저장했습니다.")
            self.refresh()
            self.changed()
        except (ValueError, DatabaseError) as error:
            notice.setText(str(error))

    def _edit_selected(self, listing, edit):
        row = self._selected(listing)
        if row:
            edit(row)

    def _category(self, row=None):
        if _category_editor(self, self.store, row or {}):
            self.refresh()
            self.changed()

    log = None  # the shared SettingsChangeLog (set by the workspace); its footer shows messages that changed nothing

    def _tell(self, category):
        if self.log is not None:
            self.log.tell(category, "이미 기본값입니다. 바꿀 것이 없습니다.")

    NOTHING_SELECTED = "선택한 항목이 없습니다. 목록에서 항목을 먼저 고르세요."

    def _remove_category(self, archive):
        row = self._selected(self.category_rows)
        if row is None:
            self.category_notice.setText(self.NOTHING_SELECTED)
            return
        if not archive and QMessageBox.question(self, "업무 구분 삭제", f"‘{row['name']}’ 구분을 삭제할까요?",
                                                QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
            return
        self._run(lambda: self.store.delete_category(row["id"], archive=archive), self.category_notice)

    def _restore_category(self):
        row = self._selected(self.category_rows)
        if row is None:
            self.category_notice.setText(self.NOTHING_SELECTED)
        else:
            self._run(lambda: self.store.restore_category(row["id"]), self.category_notice)

    def _move_category(self):
        row = self._selected(self.category_rows)
        if not row:
            return
        dialog = QDialog(self)
        dialog.setWindowTitle("소속 업무 이동")
        layout = QVBoxLayout(dialog)
        layout.addWidget(_label(f"‘{row['name']}’에 속한 업무의 새 구분을 선택하세요."))
        choices = _choice((item["name"], item["id"]) for item in self.store.categories() if item["id"] != row["id"])
        choices.setAccessibleName("이동 대상 업무 구분")
        layout.addWidget(choices)
        moved = []

        def move():
            count = self.store.category_task_count(row["id"])
            if not count:
                raise ValueError("옮길 업무가 없습니다.")
            if QMessageBox.question(
                    dialog, "소속 업무 이동", f"‘{row['name']}’ 구분의 업무 {count}건을 ‘{choices.currentText()}’ 구분으로 "
                    "옮길까요?\n업무 기록 › 변경 이력에서 업무별로 되돌릴 수 있습니다.",
                    QMessageBox.Yes | QMessageBox.No, QMessageBox.No) != QMessageBox.Yes:
                raise _Declined
            moved.append((self.store.move_category_tasks(row["id"], choices.currentData()), choices.currentText()))

        if _save_dialog(dialog, layout, move):
            self.category_notice.setText(f"{moved[0][0]}건을 ‘{moved[0][1]}’ 구분으로 옮겼습니다.")
            self.refresh()
            self.changed()

    def _habit(self, row=None):
        if _habit_editor(self, self.store, row or {}):
            self.refresh()
            self.changed()
            return True
        return False

    def _stop_habit(self):
        row = self._selected(self.habit_rows)
        if row is None:
            self.notice.setText(self.NOTHING_SELECTED)
        elif not row["enabled"]:
            self.notice.setText("이미 중지된 습관입니다.")
        else:
            self._run(lambda: self.store.save_habit(row["kind"], row["match_text"], row["effect"], enabled=False,
                                                  habit_id=row["id"], expected_revision=row["revision"]))

    def _undo_habit(self):
        row = self._selected(self.habit_rows)
        if row is None:
            self.notice.setText(self.NOTHING_SELECTED)
        else:
            self._run(lambda: self.store.undo_habit(row["id"], row["revision"]))

    def _sync_suggestion_buttons(self):
        """Approve / exclude need a pending suggestion selected, cancel-approval an approved one."""
        row = self._selected(self.suggestion_rows)
        state = row["state"] if row else None
        for name, enabled in (("meta.suggestionApprove", state == "pending"), ("meta.suggestionDismiss", state == "pending"),
                              ("meta.suggestionUndo", state == "accepted")):
            self.suggestion_buttons[name].setEnabled(enabled)

    def _load_suggestions(self, rows):
        self.suggestion_rows.show()
        self.suggestion_rows.clear()
        rows = [row for row in rows if row["kind"] != "split"]  # 업무 분리는 더 이상 제안하지 않음
        categories = {str(item["id"]): item["name"] for item in self.store.categories(include_archived=True)}
        for row in rows:
            value = row["effect"]
            if row["kind"] == "category":
                value = categories.get(value, "보관한 구분")
            elif row["kind"] == "reminder_start":
                value += "일 전"
            state = " · 승인됨" if row["state"] == "accepted" else ""
            caption = f"‘{row['match_text']}’ · {HABIT_LABELS[row['kind']]} {value} · {row['observations']}건 교정{state}"
            self._row(self.suggestion_rows, caption, row)
        if not self.suggestion_rows.count():
            self._row(self.suggestion_rows, "검토할 반복 수정 제안이 없습니다. 같은 제목의 업무를 세 번 같은 값(예: 업무 구분)으로 고치면 "
                      "여기에 나타납니다.", None)
        self._sync_suggestion_buttons()

    def _review_suggestion(self):
        row = self._selected(self.suggestion_rows)
        if row and row["state"] == "pending" and QMessageBox.question(
            self, "습관 제안 승인", self.suggestion_rows.currentItem().text(),
            QMessageBox.Yes | QMessageBox.No, QMessageBox.No,
        ) == QMessageBox.Yes:
            self._run(lambda: self.store.accept_habit_suggestion(row["id"], row["revision"]))

    def _dismiss_suggestion(self):
        row = self._selected(self.suggestion_rows)
        if row and row["state"] == "pending":
            self._run(lambda: self.store.dismiss_habit_suggestion(row["id"], row["revision"]))

    def _undo_suggestion(self):
        row = self._selected(self.suggestion_rows)
        if row and row["state"] == "accepted":
            self._run(lambda: self.store.undo_habit_suggestion(row["id"], row["revision"]))

    def reset_category_defaults(self) -> bool:
        """업무 구분 화면의 기본값: every active category shows in the calendar and on the board again. Names, colors,
        archived state and tasks stay."""
        from .qt_settings_nav import confirm_reset

        hidden = [row["name"] for row in self.store.categories()
                  if not row["show_calendar"] or not row["show_board"]]
        if not hidden:
            self.category_notice.setText("이 화면은 이미 기본값입니다.")
            self._tell("categories")
            return False
        listing = "\n".join(f"• {name}: 달력·진행판 표시 켬" for name in hidden)
        if not confirm_reset(self, "이 화면 기본값으로",
                             f"업무 구분 화면의 표시 설정을 기본값으로 되돌립니다.\n\n{listing}\n\n"
                             "구분 이름·색·보관 상태와 업무는 바뀌지 않습니다."):
            return False
        with self.store._write() as db:
            db.execute("UPDATE work_categories SET show_calendar=1,show_board=1 WHERE archived=0")
        self.category_notice.setText("기본값으로 되돌렸습니다.")
        self.changed()
        self.refresh()
        return True

    def reset_habit_defaults(self) -> bool:
        """업무 습관 화면의 기본값: the two automatic suggestion switches go back to off. Habits stay."""
        from .qt_settings_nav import confirm_reset

        rows = [(key, label) for key, label in (("rule_auto_learning", "반복 수정에서 자동으로 습관 제안"),
                                                ("completion_learning", "완료 기록에서 준비 알림 제안"))
                if self.store.get_setting(key, "0") == "1"]
        if not rows:
            self.notice.setText("이 화면은 이미 기본값입니다.")
            self._tell("habits")
            return False
        listing = "\n".join(f"• {label}: 켬 → 끔" for _, label in rows)
        if not confirm_reset(self, "이 화면 기본값으로",
                             f"업무 습관 화면의 설정을 기본값으로 되돌립니다.\n\n{listing}\n\n등록된 습관과 업무는 바뀌지 않습니다."):
            return False
        with self.store._write():
            for key, _ in rows:
                self.store.set_setting(key, None)
        for name, key in (("meta.autoLearning", "rule_auto_learning"), ("meta.completionLearning", "completion_learning")):
            box = self.findChild(QCheckBox, name)
            if box is not None:
                box.blockSignals(True)
                box.setChecked(False)
                box.blockSignals(False)
        self.notice.setText("기본값으로 되돌렸습니다.")
        self.changed()
        return True

    def _scan_suggestions(self):
        self.suggestion_rows.show()
        self._run(self.store.refresh_habit_suggestions)

    def _toggle_completion_learning(self, enabled):
        def save():
            self.store.set_setting("completion_learning", str(int(enabled)))
            if enabled:
                from .planning import PlanningStore
                PlanningStore(self.store).refresh_habits()
        self._run(save)

    def _toggle_learning(self, enabled):
        def save():
            self.store.set_setting("rule_auto_learning", str(int(enabled)))
            if enabled:
                self.store.refresh_habit_suggestions()
        self._run(save)


def show_work_groups(parent, store, identifiers):
    groups = [group for identifier in identifiers if (group := store.work_group(identifier))]
    if not groups:
        return
    dialog = QDialog(parent)
    dialog.setWindowTitle("업무 묶음")
    dialog.resize(520, 390)
    layout = QVBoxLayout(dialog)
    choices = _choice((group["title"], group["id"]) for group in groups)
    choices.setAccessibleName("업무 묶음 선택")
    layout.addWidget(choices)
    progress = _label()
    layout.addWidget(progress)
    tasks = QListWidget()
    tasks.setAccessibleName("묶음의 개별 업무")
    layout.addWidget(tasks, 1)

    def refresh():
        group = next(item for item in groups if choices.currentData() == item["id"])
        done, opened, cancelled = group["progress"]
        archived = f" · 보관 {group['archived']}건" if group.get("archived") else ""
        progress.setText(f"{group['state']} · 끝남 {done}/{done + opened}건 · 취소 {cancelled}건{archived} · 연결 원본 {len(group['sources'])}건")
        tasks.clear()
        for task in group["tasks"]:
            tasks.addItem(" · ".join(filter(None, (task["title"], task["status"], task["due"]))))

    choices.currentIndexChanged.connect(refresh)
    refresh()
    layout.addWidget(_button("닫기", dialog.accept), alignment=Qt.AlignRight)
    dialog.exec()
