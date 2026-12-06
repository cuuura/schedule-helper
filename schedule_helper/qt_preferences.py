"""Embeddable workday, notification and Windows startup settings panel."""

from __future__ import annotations

import os
import subprocess
import sys
from collections.abc import Callable
from dataclasses import replace
from pathlib import Path
from sqlite3 import Error as DatabaseError
from typing import Any

from PySide6.QtCore import QDate, QTime, Qt
from PySide6.QtGui import QKeySequence
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QComboBox, QDateEdit, QFormLayout, QGroupBox, QHBoxLayout, QKeySequenceEdit, QLabel,
    QLineEdit, QPushButton, QRadioButton, QSizePolicy, QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from .workspace_settings import settings_table
from .desktop_timing import KST, MODE_LABELS, NotificationPreferences, reminder_stages
from .korean_holidays import KOREAN_HOLIDAYS
from .overlay_placement import DEFAULT_HOTKEY, FILTERS, PLACEMENTS, OverlaySettings, hotkey_text, parse_hotkey


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ScheduleHelper"
_LEGACY_RUN_NAME = "ScheduleHelperSample"
_ALERT_EFFECTS = ("패널에서만 표시합니다.", "패널과 Windows 알림에 표시합니다.",
                  "마감 전에 단계별로 알립니다.", "확인할 때까지 알림 창을 표시합니다.")
_STYLE = """
QLabel#presetTitle {color:#263f5b;font-weight:700;}
QLabel#presetHint {color:#54667b;font-size:9pt;}
QGroupBox#preferencesOverview {padding:9px 10px 4px;}
QRadioButton#preferenceOption {
    background:#fff;color:#243951;border:1px solid #bdcbd9;border-radius:5px;padding:4px 8px;spacing:0;
}
QRadioButton#preferenceOption::indicator {width:0;height:0;border:none;background:transparent;image:none;}
QRadioButton#preferenceOption:hover {background:#edf3fa;border-color:#7897b7;}
QRadioButton#preferenceOption:checked {background:#245c97;color:#fff;border-color:#245c97;}
QRadioButton#preferenceOption:focus {border:2px solid #316ba7;padding:3px 7px;}
QRadioButton#preferenceOption:checked:focus {border-color:#122f52;}
QRadioButton#preferenceOption:disabled {background:#edf2f7;color:#566881;border-color:#d3dce6;}
QPushButton#preferencesDisclosure {padding:3px 9px;}
QPushButton#preferencesDisclosure:checked {background:#eaf2fe;color:#204771;border-color:#7897b7;}
"""


def _launch_command() -> str:
    executable = Path(sys.executable).resolve()
    command = [str(executable)]
    if not getattr(sys, "frozen", False):
        pythonw = executable.with_name("pythonw.exe")
        if pythonw.is_file():
            command[0] = str(pythonw)
        package = str(Path(__file__).resolve().parent.parent)
        command.extend(("-c", f"import sys;sys.path.insert(0,{package!r});from schedule_helper.desktop import main;main()"))
    result = subprocess.list2cmdline(command)
    if len(result) >= 260:
        raise ValueError("Windows 로그인에 등록하기에는 실행 경로가 너무 깁니다.")
    return result


def _read_login() -> str | None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            value, _ = winreg.QueryValueEx(key, _RUN_NAME)
            return value if isinstance(value, str) else None
    except FileNotFoundError:
        return None


def _migrate_login() -> None:
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_QUERY_VALUE | winreg.KEY_SET_VALUE) as key:
            previous, _ = winreg.QueryValueEx(key, _LEGACY_RUN_NAME)
            command = _launch_command()
            if not isinstance(previous, str) or previous.casefold() != command.casefold():
                return
            current = _read_login()
            if current is None:
                winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, command)
                current = _read_login()
            if current and current.casefold() == command.casefold():
                winreg.DeleteValue(key, _LEGACY_RUN_NAME)
    except FileNotFoundError:
        return


def _set_login(enabled: bool) -> None:
    import winreg

    command = _launch_command()
    if enabled:
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, _RUN_KEY) as key:
            winreg.SetValueEx(key, _RUN_NAME, 0, winreg.REG_SZ, command)
    elif (_read_login() or "").casefold() == command.casefold():
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, _RUN_KEY, 0, winreg.KEY_SET_VALUE) as key:
            winreg.DeleteValue(key, _RUN_NAME)


def _button(title: str, callback: Callable[[], Any], name: str = "") -> QPushButton:
    button = QPushButton(title)
    if name:
        button.setObjectName(name)
        button.setAccessibleName(title)
    button.clicked.connect(callback)
    return button


def _line(*widgets: QWidget) -> QWidget:
    holder = QWidget()
    layout = QHBoxLayout(holder)
    layout.setContentsMargins(0, 0, 0, 0)
    for widget in widgets:
        layout.addWidget(widget)
    layout.addStretch()
    return holder


def _clock(value: str, default: str) -> QTimeEdit:
    selected = QTime.fromString(value or default, "HH:mm")
    clock = QTimeEdit(selected if selected.isValid() else QTime.fromString(default, "HH:mm"))
    clock.setDisplayFormat("HH:mm")
    return clock


def _form(group: QGroupBox) -> QFormLayout:
    form = QFormLayout(group)
    form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapLongRows)
    form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
    return form


class PreferencesPanel(QWidget):
    """Persistent settings only change when the user invokes a control."""

    def __init__(self, store: Any, changed: Callable[[], Any], parent: QWidget | None = None, *,
                 overlay: Callable[[], Any] | None = None, ordinary_workspace: bool | None = None,
                 diagnose: Callable[[], Any] | None = None, setup: Callable[[], Any] | None = None,
                 backup: Callable[[], Any] | None = None, reset_workspace: Callable[[], Any] | None = None,
                 retry_reset_cleanup: Callable[[], Any] | None = None, notice: QLabel | None = None):
        super().__init__(parent)
        self.store = store
        self.changed = changed
        self._loaders = []
        self.setStyleSheet(_STYLE)
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)
        self._notice = notice if notice is not None else QLabel()
        self._notice.setWordWrap(True)
        self._notice.setAccessibleName("설정 저장 결과")
        self._notice.hide()
        self._general_settings(root, overlay)
        advanced_toggle = QPushButton("세부 설정")
        advanced_toggle.setObjectName("preferencesDisclosure")  # stylesheet id; also the stable test identifier
        advanced_toggle.setAccessibleName("세부 설정")
        advanced_toggle.setCheckable(True)
        advanced_toggle.setAccessibleDescription("근무 예외, 알림 예외, 패널과 단축키 설정 펼치기")
        self._operating_settings(root, ordinary_workspace, advanced_toggle)
        shortcuts = [_button(label, action, name) for label, action, name in (
            ("처음 설정 다시 열기…", setup, "prefs.setup"), ("보관 및 백업…", backup, "prefs.backup"),
            ("버전·저장소 진단", diagnose, "prefs.diagnose"),
        ) if action is not None]
        if notice is None:
            root.addWidget(self._notice)
        advanced = QWidget()
        advanced.setObjectName("advancedPreferences")
        details = QVBoxLayout(advanced)
        details.setContentsMargins(0, 0, 0, 0)
        details.addWidget(self._panel_settings(overlay))
        if reset_workspace is not None:
            details.addWidget(_line(_button("업무 데이터 초기화…", lambda: reset_workspace(), "prefs.workspaceReset")))
        self.reset_cleanup = None
        if retry_reset_cleanup is not None:
            self.reset_cleanup = _line(_button("원본 사본 정리 다시 시도", retry_reset_cleanup, "prefs.resetCleanupRetry"))
            self.reset_cleanup.hide()
            details.addWidget(self.reset_cleanup)
        advanced.hide()
        def disclose(expanded):
            if expanded:
                self.refresh_saved_settings()
            advanced.setVisible(expanded)

        advanced_toggle.toggled.connect(disclose)
        root.addWidget(advanced)
        if shortcuts:
            root.addWidget(_line(*shortcuts))

        work = QGroupBox("근무일과 마감")
        form = _form(work)
        date_only = _clock(NotificationPreferences(store).date_only_alert.strftime("%H:%M"), "17:00")
        date_only.setAccessibleName("시각 미명시 마감 알림 기준")
        date_only.setToolTip("날짜만 명시된 마감의 내부 알림 시각입니다. 근무 종료가 이보다 이르면 근무 종료에 알립니다.")
        form.addRow("시각 미명시 마감 알림", _line(date_only, _button("저장", lambda: self._save(
            "notification_date_only_time", date_only.time().toString("HH:mm")))))
        from datetime import datetime
        today = datetime.now(KST).date()
        day = QDateEdit(QDate(today.year, today.month, today.day))
        day.setCalendarPopup(True)
        day.setDisplayFormat("yyyy-MM-dd")
        day.setAccessibleName("근무 예외 날짜")
        kind = QComboBox()
        kind.addItems(("기본 달력", "휴무일", "일반 근무일", "단축 근무일"))
        special_end = _clock("", "16:30")
        special_end.setAccessibleName("단축 근무 종료 시각")
        holiday_label = QLabel()
        holiday_label.setObjectName("presetHint")
        holiday_label.setWordWrap(True)

        def resolve_day() -> str:
            return day.date().toString("yyyy-MM-dd")

        def load_day() -> None:
            value = store.get_setting("workday_override:" + resolve_day()) or ""
            kind.setCurrentIndex(3 if value.startswith("short:") else {"holiday": 1, "workday": 2}.get(value, 0))
            if value.startswith("short:"):
                special_end.setTime(QTime.fromString(value[6:], "HH:mm"))
            special_end.setEnabled(kind.currentIndex() == 3)
            holiday_label.setText(KOREAN_HOLIDAYS.get(resolve_day(), "토·일과 1948–2100년 한국 공휴일이 기본 휴무일입니다."))

        def save_day() -> None:
            value = (None, "holiday", "workday", "short:" + special_end.time().toString("HH:mm"))[kind.currentIndex()]
            self._save("workday_override:" + resolve_day(), value)

        day.dateChanged.connect(load_day)
        kind.currentIndexChanged.connect(lambda index: special_end.setEnabled(index == 3))
        form.addRow("날짜별 예외", _line(day, kind, special_end, _button("저장", save_day)))
        form.addRow("", holiday_label)
        load_day()
        details.addWidget(work)

        alerts = QGroupBox("알림")
        alert_form = _form(alerts)
        grouping = QComboBox()
        for text, value in (("개별", "individual"), ("통합", "combined"), ("혼합", "mixed")):
            grouping.addItem(text, value)
        grouping.setCurrentIndex(max(0, grouping.findData(store.get_setting("notification_grouping", "mixed"))))
        grouping.activated.connect(lambda _: self._save("notification_grouping", grouping.currentData()))
        minutes = QSpinBox()
        minutes.setRange(1, 99)
        minutes.setSuffix("분")
        minutes.setAccessibleName("여러 업무 알림을 묶는 시간")
        minutes.setValue(NotificationPreferences(store).group_minutes)
        minutes.setEnabled(grouping.currentData() != "individual")
        grouping.currentIndexChanged.connect(lambda _: minutes.setEnabled(grouping.currentData() != "individual"))
        minutes.editingFinished.connect(lambda: self._save("notification_group_minutes", str(minutes.value())))
        alert_form.addRow("여러 업무의 알림", _line(grouping, minutes))
        stages = QLineEdit(", ".join(map(str, NotificationPreferences(store).aggressive_minutes)))
        stages.setAccessibleName("적극적 알림 마감 전 분")
        stages.setToolTip("마감 전에 알릴 시간을 분으로 입력하세요. 쉼표로 나눈 각 값마다 한 번 알립니다.")
        def save_stages():
            try:
                minutes = reminder_stages(stages.text())
            except ValueError as error:
                self._report(str(error))
                return
            if self._save("notification_aggressive_minutes", ",".join(map(str, minutes))):
                stages.setText(", ".join(map(str, minutes)))
        alert_form.addRow("적극적 알림 · 마감 전(분)", _line(stages, _button("저장", save_stages)))
        quiet = (store.get_setting("notification_quiet_hours") or "").split("/")
        quiet_enabled = QCheckBox("사용")
        quiet_enabled.setChecked(len(quiet) == 2)
        start = _clock(quiet[0] if len(quiet) == 2 else "", "22:00")
        finish = _clock(quiet[1] if len(quiet) == 2 else "", "07:00")
        start.setAccessibleName("조용한 시간 시작")
        finish.setAccessibleName("조용한 시간 종료")
        for ctrl in (start, finish):
            ctrl.setEnabled(quiet_enabled.isChecked())
            quiet_enabled.toggled.connect(ctrl.setEnabled)

        def save_quiet() -> None:
            if quiet_enabled.isChecked() and start.time() == finish.time():
                self._report("시작과 종료 시각을 다르게 설정하세요.")
                return
            rule = f"{start.time().toString('HH:mm')}/{finish.time().toString('HH:mm')}" if quiet_enabled.isChecked() else None
            self._save("notification_quiet_hours", rule)

        alert_form.addRow("조용한 시간", _line(quiet_enabled, start, finish, _button("저장", save_quiet)))
        self._add_override(alert_form, "분류별", "notification_category:",
                           lambda: [("미분류", ""), *((name, name) for name in store.ai_categories())])

        def active_tasks():
            counts = {}
            tasks = [task for task in store.tasks() if task["status"] not in {"끝남", "완료", "취소", "보관"}]
            for task in tasks:
                counts[task["title"]] = counts.get(task["title"], 0) + 1
            return [(task["title"] if counts[task["title"]] == 1 else f"{task['title']} · #{task['id']}",
                     str(task["id"])) for task in tasks]

        self._add_override(alert_form, "업무별", "notification_task:", active_tasks)
        details.addWidget(alerts)

        root.addStretch()

    def _operating_settings(self, layout, ordinary_workspace, advanced_toggle):
        system = QGroupBox("근무와 시작")
        system.setObjectName("preferencesOverview")
        system_form = _form(system)
        default_end = self.store.get_setting("work_end")
        end_enabled = QCheckBox("시각 지정")
        end_enabled.setChecked(bool(default_end))
        end = _clock(default_end or "", "18:00")
        end.setAccessibleName("근무 종료 시각")
        end.setAccessibleDescription("날짜만 있는 마감의 초과 판단에 적용하는 일반 근무 종료입니다.")
        end.setEnabled(end_enabled.isChecked())
        end_enabled.toggled.connect(end.setEnabled)
        save = _button("저장", lambda: self._save(
            "work_end", end.time().toString("HH:mm") if end_enabled.isChecked() else None))
        save.setAccessibleName("일반 근무 종료 저장")
        work_status = QLabel("미설정")
        work_status.setObjectName("presetHint")
        work_status.setHidden(end_enabled.isChecked())
        end_enabled.toggled.connect(work_status.setHidden)
        end_row = _line(end_enabled, end, save, work_status)
        system_form.addRow("근무 종료 시각", end_row)
        last_work_end = default_end

        def sync_end():
            nonlocal last_work_end
            current = self.store.get_setting("work_end")
            if current != last_work_end:
                end_enabled.setChecked(bool(current))
                end.setTime(QTime.fromString(current or "18:00", "HH:mm"))
                last_work_end = current

        self._loaders.append(sync_end)
        startup = QCheckBox("Windows 로그인 시 실행")
        can_use_startup = self._is_default_database(self.store) if ordinary_workspace is None else ordinary_workspace
        startup.setEnabled(sys.platform == "win32" and can_use_startup)
        if not startup.isEnabled():
            startup.setAccessibleDescription("Windows에서 기본 업무 저장소를 사용할 때 설정할 수 있습니다.")
        startup.toggled.connect(lambda enabled: self._save_login(startup, enabled))
        if startup.isEnabled():
            try:
                _migrate_login()
                current_command = _read_login() or ""
                startup.blockSignals(True)
                startup.setChecked(current_command.casefold() == _launch_command().casefold())
                startup.blockSignals(False)
                if current_command and not startup.isChecked():
                    self._report("다른 위치의 업무 비서가 등록되어 있습니다. 선택하면 이 위치로 바꿉니다.")
            except (OSError, ValueError) as error:
                self._report(str(error))
                startup.setEnabled(False)
        system_form.addRow("PC 시작", startup)
        current_hotkey = QLabel()
        current_hotkey.setObjectName("presetHint")
        self._loaders.append(lambda: current_hotkey.setText(hotkey_text(OverlaySettings.read(self.store).hotkey)))
        system_row = QWidget()
        system_actions = QHBoxLayout(system_row)
        system_actions.setContentsMargins(0, 0, 0, 0)
        system_actions.addWidget(current_hotkey)
        system_actions.addStretch()
        system_actions.addWidget(advanced_toggle)
        system_form.addRow("패널 숨김 단축키", system_row)
        layout.addWidget(system)
        self.refresh_saved_settings()

    def refresh_saved_settings(self):
        for load in self._loaders:
            load()

    def showEvent(self, event):
        self.refresh_saved_settings()
        super().showEvent(event)

    def _general_settings(self, layout: QVBoxLayout, overlay: Callable[[], Any] | None) -> None:
        group = QGroupBox("기본 설정")
        group.setObjectName("preferencesOverview")
        form = QVBoxLayout(group)
        form.setContentsMargins(9, 7, 9, 5)
        form.setSpacing(5)

        def option(key, label, labels, read, write, effects=()):
            caption = QLabel(label)
            caption.setObjectName("presetTitle")
            form.addWidget(caption)
            row = QWidget()
            row.setAccessibleName(label)
            choices = QHBoxLayout(row)
            choices.setContentsMargins(0, 0, 0, 0)
            choices.setSpacing(3)
            buttons = QButtonGroup(row)
            for index, item in enumerate(labels):
                field = QRadioButton(item)
                field.setObjectName("preferenceOption")
                field.setProperty("preset", label)
                field.setProperty("presetKey", key)
                field.setProperty("choiceIndex", index)
                field.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                field.setAccessibleName(f"{label} · {item}")
                if effects:
                    field.setToolTip(effects[index])
                    field.setAccessibleDescription(effects[index])
                buttons.addButton(field, index)
                choices.addWidget(field, 1)
            form.addWidget(row)
            hint = None
            if effects:
                hint = QLabel()
                hint.setObjectName("presetHint")
                hint.setWordWrap(True)
                form.addWidget(hint)

            def load():
                index = read()
                buttons.button(index).setChecked(True)
                if hint is not None:
                    hint.setText(effects[index])

            def set_index(index):
                write(index)
                load()

            load()
            self._loaders.append(load)
            buttons.idClicked.connect(set_index)

        def saved_index(key: str, count: int, default: int) -> int:
            value = self.store.get_setting(key)
            return int(value) if value in {str(index) for index in range(count)} else default

        option("notificationMode", "알림 강도", MODE_LABELS,
               lambda: saved_index("notification_mode", len(MODE_LABELS), 1),
               lambda index: self._save("notification_mode", str(index)), _ALERT_EFFECTS)
        option("panelPlacement", "패널 표시 방식", PLACEMENTS,
               lambda: OverlaySettings.read(self.store).placement,
               lambda index: self._save_panel(overlay, placement=index))
        option("panelContent", "패널에 표시할 업무", FILTERS,
               lambda: OverlaySettings.read(self.store).content,
               lambda index: self._save_panel(overlay, content=index))
        from .command_store import MODES, review_mode, set_review_mode

        def save_review(index):
            try:
                set_review_mode(self.store, MODES[index])
            except (OSError, ValueError, DatabaseError) as error:
                self._report(str(error))
                return False
            self._report("설정을 저장했습니다.")
            self.changed()
            return True

        option("reviewMode", "AI 등록·대화 처리 방식", ("확인 우선", "자동 처리 우선", "위험도 기반"),
               lambda: MODES.index(review_mode(self.store)), save_review)
        if self.store.get_setting("ai_review_mode") in ("0", "1", "2"):
            legacy = QLabel("이전에 선택한 AI 등록 방식은 이 공통 설정을 적용할 때까지 유지됩니다.")
            legacy.setObjectName("presetHint")
            legacy.setWordWrap(True)
            form.addWidget(legacy)
        layout.addWidget(group)

    def _panel_settings(self, overlay: Callable[[], Any] | None) -> QGroupBox:
        group = QGroupBox("상시 패널 세부 설정")
        group.setObjectName("prefs.panelGroup")
        form = _form(group)
        limit = QSpinBox()
        limit.setRange(0, 99)
        limit.setValue(OverlaySettings.read(self.store).preparation_limit)
        limit.setAccessibleName("일반 준비 업무 최대 건수")
        limit.editingFinished.connect(lambda: self._save_panel(overlay, preparation_limit=limit.value()))
        form.addRow("일반 준비 업무 최대 건수", limit)
        side = QComboBox()
        side.addItem("오른쪽", "right")
        side.addItem("왼쪽", "left")
        side.setAccessibleName("패널 위치")
        transparency = QSpinBox()
        transparency.setRange(0, 100)
        transparency.setSuffix(" %")
        transparency.setAccessibleName("포인터가 본문 위에 있을 때 패널 투명도")
        shortcut = QKeySequenceEdit()
        shortcut.setMaximumSequenceLength(1)
        shortcut.setAccessibleName("패널 숨김 단축키")

        def load():
            value = OverlaySettings.read(self.store)
            side.setCurrentIndex(side.findData(value.side))
            transparency.setValue(value.hover_transparency)
            shortcut.setKeySequence(QKeySequence(hotkey_text(value.hotkey)))

        def save():
            try:
                hotkey = parse_hotkey(shortcut.keySequence().toString(QKeySequence.SequenceFormat.PortableText))
            except ValueError as exc:
                self._report(str(exc))
                return
            self._save_panel(overlay, side=side.currentData(), hotkey=hotkey, hover_transparency=transparency.value())

        def toggle():
            live = overlay() if overlay else None
            if live is not None:
                live._toggle_visible()

        form.addRow("패널 위치", side)
        form.addRow("본문에 마우스를 올렸을 때 투명도", transparency)
        form.addRow("숨김 단축키", _line(shortcut, _button("기본 단축키", lambda: shortcut.setKeySequence(
            QKeySequence(hotkey_text(DEFAULT_HOTKEY))))))
        actions = [_button("패널 설정 저장", save, "prefs.panelSave")]
        if overlay is not None:
            actions.append(_button("패널 표시 / 숨김", toggle, "prefs.panelToggle"))
        form.addRow(_line(*actions))
        load()
        return group

    def _save_panel(self, overlay: Callable[[], Any] | None, **changes: Any) -> bool:
        live = overlay() if overlay else None
        before = OverlaySettings.read(self.store)
        requested = replace(before, **changes)
        try:
            if live is not None:
                live.configure(requested)
            try:
                with self.store._write() as connection:
                    connection.executemany(
                        f"INSERT INTO {settings_table(connection)}(key,value) VALUES (?,?) "
                        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                        ((f"overlay_{name}", str(value)) for name, value in changes.items()),
                    )
            except DatabaseError:
                if live is not None:
                    live.configure(before)
                raise
        except (OSError, ValueError, DatabaseError) as exc:
            self._report(str(exc))
            return False
        self._report("패널 설정을 저장했습니다.")
        self.refresh_saved_settings()
        self.changed()
        return True

    def _add_override(self, form: QFormLayout, label: str, prefix: str,
                      records: Callable[[], list[tuple[str, str]]]) -> None:
        target, mode = QComboBox(), QComboBox()
        target.setAccessibleName(f"{label} 알림 대상")
        mode.setAccessibleName(f"{label} 알림 강도")
        target.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        target.setMinimumContentsLength(12)
        mode.addItems(("상속",) + MODE_LABELS)
        def key() -> str:
            return prefix + str(target.currentData())

        def load() -> None:
            value = self.store.get_setting(key())
            mode.setCurrentIndex(int(value) + 1 if value in {"0", "1", "2", "3"} else 0)

        target.currentIndexChanged.connect(load)
        save = _button("저장", lambda: self._save(key(), str(mode.currentIndex() - 1) if mode.currentIndex() else None),
                       "prefs.overrideSave." + prefix.rstrip(":"))
        save.setAccessibleName(f"{label} 알림 예외 저장")
        current_records = None

        def load_records():
            nonlocal current_records
            updated = records()
            if current_records == updated:
                return
            selected = target.currentData()
            current_records = updated
            blocked = target.blockSignals(True)
            target.clear()
            for title, identifier in updated:
                target.addItem(title, identifier)
                target.setItemData(target.count() - 1, title, Qt.ItemDataRole.ToolTipRole)
            if updated:
                target.setCurrentIndex(max(0, target.findData(selected)))
            else:
                target.addItem("열린 업무 없음")
            target.blockSignals(blocked)
            for field in (target, mode, save):
                field.setEnabled(bool(updated))
            if updated:
                load()

        load_records()
        self._loaders.append(load_records)
        form.addRow(label, _line(target, mode, save))

    @staticmethod
    def _is_default_database(store: Any) -> bool:
        root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        target = root / "ScheduleHelper" / "data" / "schedule.db"
        return Path(store.path).resolve() == target.resolve()

    def _report(self, text: str) -> None:
        self._notice.setText(text)
        self._notice.setVisible(bool(text))

    def _save(self, key: str, value: str | None) -> bool:
        try:
            self.store.set_setting(key, value)
        except (OSError, ValueError, DatabaseError) as error:
            self._report(str(error))
            return False
        self._report("설정을 저장했습니다.")
        self.refresh_saved_settings()
        self.changed()
        return True

    def _save_login(self, checkbox: QCheckBox, enabled: bool) -> None:
        try:
            _set_login(enabled)
            self._report("로그인 시 실행 설정을 저장했습니다.")
            self.changed()
        except (OSError, ValueError) as error:
            checkbox.blockSignals(True)
            checkbox.setChecked(not enabled)
            checkbox.blockSignals(False)
            self._report(str(error))
