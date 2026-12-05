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
    QCheckBox, QComboBox, QDateEdit, QFormLayout, QGroupBox, QHBoxLayout, QKeySequenceEdit, QLabel, QLineEdit, QPushButton,
    QSpinBox, QTimeEdit, QVBoxLayout, QWidget,
)

from .workspace_settings import settings_table
from .desktop_timing import KST, MODE_LABELS, NotificationPreferences, reminder_stages
from .korean_holidays import KOREAN_HOLIDAYS
from .overlay_placement import DEFAULT_HOTKEY, FILTERS, PLACEMENTS, OverlaySettings, hotkey_text, parse_hotkey


_RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
_RUN_NAME = "ScheduleHelper"
_LEGACY_RUN_NAME = "ScheduleHelperSample"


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


def _button(title: str, callback: Callable[[], Any]) -> QPushButton:
    button = QPushButton(title)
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


class PreferencesPanel(QWidget):
    """Persistent settings only change when the user invokes a control."""

    def __init__(self, store: Any, changed: Callable[[], Any], parent: QWidget | None = None, *,
                 overlay: Callable[[], Any] | None = None, ordinary_workspace: bool | None = None,
                 diagnose: Callable[[], Any] | None = None):
        super().__init__(parent)
        self.store = store
        self.changed = changed
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._notice = QLabel()
        self._notice.setWordWrap(True)
        self._general_settings(root, overlay)
        advanced_toggle = QPushButton("세부 설정")
        advanced_toggle.setCheckable(True)
        advanced_toggle.setAccessibleDescription("근무일, 알림 예외, 단축키, 시작 프로그램 설정 펼치기")
        root.addWidget(advanced_toggle, alignment=Qt.AlignmentFlag.AlignLeft)
        advanced = QWidget()
        details = QVBoxLayout(advanced)
        details.setContentsMargins(0, 0, 0, 0)
        details.addWidget(self._panel_settings(overlay))
        advanced.hide()
        advanced_toggle.toggled.connect(advanced.setVisible)
        root.addWidget(advanced)

        work = QGroupBox("근무일과 마감")
        form = QFormLayout(work)
        default_end = store.get_setting("work_end") or ""
        end_enabled = QCheckBox("설정")
        end_enabled.setChecked(bool(default_end))
        end = _clock(default_end, "18:00")
        end.setAccessibleName("근무 종료 시각")
        end.setEnabled(end_enabled.isChecked())
        end_enabled.toggled.connect(end.setEnabled)
        form.addRow("일반 근무 종료", _line(end_enabled, end, _button("저장", lambda: self._save(
            "work_end", end.time().toString("HH:mm") if end_enabled.isChecked() else None))))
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
        alert_form = QFormLayout(alerts)
        grouping = QComboBox()
        for text, value in (("개별", "individual"), ("통합", "combined"), ("혼합", "mixed")):
            grouping.addItem(text, value)
        grouping.setCurrentIndex(max(0, grouping.findData(store.get_setting("notification_grouping", "mixed"))))
        grouping.activated.connect(lambda _: self._save("notification_grouping", grouping.currentData()))
        minutes = QSpinBox()
        minutes.setRange(1, 99)
        minutes.setSuffix("분")
        minutes.setValue(NotificationPreferences(store).group_minutes)
        minutes.editingFinished.connect(lambda: self._save("notification_group_minutes", str(minutes.value())))
        alert_form.addRow("여러 업무의 알림", _line(grouping, minutes))
        stages = QLineEdit(", ".join(map(str, NotificationPreferences(store).aggressive_minutes)))
        stages.setAccessibleName("적극적 알림 마감 전 분")
        stages.setToolTip("마감 전에 알릴 시간을 분으로 입력하세요. 쉼표로 나눈 각 값마다 한 번 알립니다.")
        def save_stages():
            try:
                minutes = reminder_stages(stages.text())
            except ValueError as error:
                self._notice.setText(str(error))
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
                self._notice.setText("시작과 종료 시각을 다르게 설정하세요.")
                return
            rule = f"{start.time().toString('HH:mm')}/{finish.time().toString('HH:mm')}" if quiet_enabled.isChecked() else None
            self._save("notification_quiet_hours", rule)

        alert_form.addRow("조용한 시간", _line(quiet_enabled, start, finish, _button("저장", save_quiet)))
        tasks = [task for task in store.tasks() if task.get("status") not in {"끝남", "완료", "취소", "보관"}]
        self._add_override(alert_form, "분류별", "notification_category:",
                           [(name or "미분류", name) for name in sorted({task.get("category") or "" for task in tasks} | {""})])
        self._add_override(alert_form, "업무별", "notification_task:", [(task["title"], str(task["id"])) for task in tasks])
        details.addWidget(alerts)

        system = QGroupBox("시작 프로그램")
        system_form = QFormLayout(system)
        startup = QCheckBox("Windows 로그인 시 실행")
        can_use_startup = self._is_default_database(store) if ordinary_workspace is None else ordinary_workspace
        startup.setEnabled(sys.platform == "win32" and can_use_startup)
        startup.toggled.connect(lambda enabled: self._save_login(startup, enabled))
        if startup.isEnabled():
            try:
                _migrate_login()
                current_command = _read_login() or ""
                startup.blockSignals(True)
                startup.setChecked(current_command.casefold() == _launch_command().casefold())
                startup.blockSignals(False)
                if current_command and not startup.isChecked():
                    self._notice.setText("다른 위치의 업무 비서가 등록되어 있습니다. 선택하면 이 위치로 바꿉니다.")
            except (OSError, ValueError) as error:
                self._notice.setText(str(error))
                startup.setEnabled(False)
        system_form.addRow(startup)
        details.addWidget(system)
        if diagnose is not None:
            details.addWidget(_button("버전·저장소 진단", diagnose), alignment=Qt.AlignmentFlag.AlignLeft)
        root.addWidget(self._notice)
        root.addStretch()

    def _general_settings(self, layout: QVBoxLayout, overlay: Callable[[], Any] | None) -> None:
        group = QGroupBox("기본 설정")
        form = QFormLayout(group)

        def option(label, labels, read, write):
            field = QComboBox()
            field.setAccessibleName(label)
            field.addItems(labels)
            field.setCurrentIndex(read())

            def set_index(index):
                if not write(index):
                    field.setCurrentIndex(read())

            field.activated.connect(set_index)
            form.addRow(label, field)

        def saved_index(key: str, count: int, default: int) -> int:
            value = self.store.get_setting(key)
            return int(value) if value in {str(index) for index in range(count)} else default

        option("알림 강도", MODE_LABELS,
               lambda: saved_index("notification_mode", len(MODE_LABELS), 1),
               lambda index: self._save("notification_mode", str(index)))
        option("패널 표시 방식", PLACEMENTS,
               lambda: OverlaySettings.read(self.store).placement,
               lambda index: self._save_panel(overlay, placement=index))
        option("패널에 표시할 업무", FILTERS,
               lambda: OverlaySettings.read(self.store).content,
               lambda index: self._save_panel(overlay, content=index))
        from .command_store import MODES, review_mode, set_review_mode

        def save_review(index):
            try:
                set_review_mode(self.store, MODES[index])
            except (OSError, ValueError, DatabaseError) as error:
                self._notice.setText(str(error))
                return False
            self._notice.setText("설정을 저장했습니다.")
            self.changed()
            return True

        option("AI 등록·대화 처리 방식", ("확인 우선", "자동 처리 우선", "위험도 기반"),
               lambda: MODES.index(review_mode(self.store)), save_review)
        if self.store.get_setting("ai_review_mode") in ("0", "1", "2"):
            form.addRow(QLabel("이전에 선택한 AI 등록 방식은 이 공통 설정을 적용할 때까지 유지됩니다."))
        layout.addWidget(group)

    def _panel_settings(self, overlay: Callable[[], Any] | None) -> QGroupBox:
        group = QGroupBox("상시 패널 세부 설정")
        form = QFormLayout(group)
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
                self._notice.setText(str(exc))
                return
            self._save_panel(overlay, side=side.currentData(), hotkey=hotkey, hover_transparency=transparency.value())

        def toggle():
            live = overlay() if overlay else None
            if live is not None:
                live._toggle_visible()

        form.addRow("패널 위치", side)
        form.addRow("포인터가 본문 위에 있을 때 투명도", transparency)
        form.addRow("숨김 단축키", _line(shortcut, _button("기본 단축키", lambda: shortcut.setKeySequence(
            QKeySequence(hotkey_text(DEFAULT_HOTKEY))))))
        actions = [_button("패널 설정 저장", save)]
        if overlay is not None:
            actions.append(_button("패널 표시 / 숨김", toggle))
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
            self._notice.setText(str(exc))
            return False
        self._notice.setText("패널 설정을 저장했습니다.")
        self.changed()
        return True

    def _add_override(self, form: QFormLayout, label: str, prefix: str, records: list[tuple[str, str]]) -> None:
        target, mode = QComboBox(), QComboBox()
        target.setAccessibleName(f"{label} 알림 대상")
        mode.setAccessibleName(f"{label} 알림 강도")
        mode.addItems(("상속",) + MODE_LABELS)
        for title, identifier in records:
            target.addItem(title, identifier)

        def key() -> str:
            return prefix + str(target.currentData())

        def load() -> None:
            value = self.store.get_setting(key())
            mode.setCurrentIndex(int(value) + 1 if value in {"0", "1", "2", "3"} else 0)

        target.currentIndexChanged.connect(load)
        save = _button("저장", lambda: self._save(key(), str(mode.currentIndex() - 1) if mode.currentIndex() else None))
        if records:
            load()
        else:
            save.setEnabled(False)
            mode.setEnabled(False)
        form.addRow(label, _line(target, mode, save))

    @staticmethod
    def _is_default_database(store: Any) -> bool:
        root = Path(os.environ.get("LOCALAPPDATA", Path.home()))
        target = root / "ScheduleHelper" / "data" / "schedule.db"
        return Path(store.path).resolve() == target.resolve()

    def _save(self, key: str, value: str | None) -> bool:
        try:
            self.store.set_setting(key, value)
        except (OSError, ValueError, DatabaseError) as error:
            self._notice.setText(str(error))
            return False
        self._notice.setText("설정을 저장했습니다.")
        self.changed()
        return True

    def _save_login(self, checkbox: QCheckBox, enabled: bool) -> None:
        try:
            _set_login(enabled)
            self._notice.setText("로그인 시 실행 설정을 저장했습니다.")
            self.changed()
        except (OSError, ValueError) as error:
            checkbox.blockSignals(True)
            checkbox.setChecked(not enabled)
            checkbox.blockSignals(False)
            self._notice.setText(str(error))
