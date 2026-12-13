"""First-run setup for the native desktop workspace (docs/qa/ROLE-PRESETS.md §3, mockup first-run-setup.html).

Page ids are the stored ``setup_step`` values.  0..4 keep their earlier meaning (page 2, the old voice page, no longer
exists: a stored 2 resumes on the import page which now holds the voice controls); 5..7 are new and 8 is the 근무 시간 page
(split off the old 기본 설정 page, which is now 패널과 알림; an older stored 6 resumes on that page and walks on to 8).
The display order is ``PAGE_ORDER``.  Nothing but the step and a JSON draft (``setup_draft``) is written until the last page's finish button.
"""
import json
import re
import sqlite3
import sys
from datetime import date, datetime, timezone

import importlib.util

from PySide6.QtCore import QDate, QObject, Qt, Signal
from PySide6.QtWidgets import (
    QButtonGroup, QCheckBox, QDateEdit, QFileDialog, QFrame, QGridLayout, QHBoxLayout, QLabel, QLineEdit, QMenu, QMessageBox,
    QPushButton, QRadioButton, QScrollArea, QSizePolicy, QSpinBox, QVBoxLayout, QWidget, QWizard, QWizardPage,
)
from .window_fit import fit_to_available
from .desktop_timing import MODE_LABELS
from .overlay_placement import OverlaySettings, PLACEMENTS
from . import role_presets, standard_files, theme
from .role_presets import RoutineChoice
from .workspace_settings import write_setting
from .qt_common import set_shown

PAGE_INTRO, PAGE_AGENT, PAGE_VOICE, PAGE_IMPORT, PAGE_LAST, PAGE_ROLE, PAGE_BASIC, PAGE_ROUTINES, PAGE_WORK = range(9)
STEP_VALUES = tuple(str(page) for page in range(9))
# What the user sees, in order.  PAGE_VOICE has no page of its own any more (kept as a constant for compatibility).
PAGE_ORDER = (PAGE_INTRO, PAGE_ROLE, PAGE_BASIC, PAGE_WORK, PAGE_ROUTINES, PAGE_AGENT, PAGE_IMPORT, PAGE_LAST)
_STEP_TITLES = {PAGE_INTRO: "환영", PAGE_ROLE: "하는 일 고르기", PAGE_BASIC: "패널과 알림", PAGE_WORK: "근무 시간",
                PAGE_ROUTINES: "반복 업무", PAGE_AGENT: "AI 연결", PAGE_IMPORT: "기존 자료 가져오기", PAGE_LAST: "사용 준비 완료"}
_OPTIONAL = (PAGE_ROUTINES, PAGE_AGENT, PAGE_IMPORT)

# Pre-filled in the wizard when no work end time is stored yet (the user can still clear it on a reopened wizard).
DEFAULT_WORK_END = "18:00"
_TIME = re.compile(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]")
# Every option of the panel and alert choices is described on the card itself (the user compares them before choosing).
# The texts follow desktop_timing.py: stages 180/60/10 minutes before the cutoff are the defaults of 적극적으로,
# 확실하게 alerts 10 minutes before, and a date-only deadline is announced the day before and on the day at the
# 시각 미명시 마감 알림 time (17:00 unless changed), then at the work end.
ALERT_CARDS = ("패널에만 표시하고 Windows 알림은 띄우지 않습니다. 알림이 방해되는 분이나 패널을 자주 보는 분께 맞습니다.",
               "마감 시각이 되면 패널에 표시하고 Windows 알림을 1회 띄웁니다. 날짜만 있는 마감은 전날과 당일 오후(기본 17:00)에 미리 알려 줍니다. "
               "처음 쓰는 분께 권장하는 시작점입니다.",
               "마감 3시간 전, 1시간 전, 10분 전에 단계별로 강조하고 끝내지 않으면 다시 알립니다. 마감을 자주 놓치는 분께 맞습니다.",
               "마감 10분 전에 확인할 때까지 남아 있는 확인 창을 띄웁니다. 놓치면 안 되는 업무에만 쓰기를 권합니다(업무마다 따로 정할 수도 있습니다).")
ALERT_COMMON = ("3시간·1시간·10분 같은 시각은 기본값이며 설정에서 바꿀 수 있습니다. 나중에 설정 › 일반에서 바꿀 수 있고, 업무마다 알림 강도를 따로 정할 수도 있습니다. "
                "조용한 시간을 정하면 그 시간의 알림은 끝난 뒤 한꺼번에 알려 드립니다.")
PANEL_CARDS = ("업무 패널이 다른 창 위에 항상 떠 있습니다. 평소에는 펼쳐 두고, 마우스를 올리면 반투명해져 뒤의 화면이 보입니다. 처음 쓰는 분께 가장 단순합니다.",
               "패널이 화면 가장자리에 붙어 있다가, 마우스를 올리거나 평소 상태에 따라 화면 밖으로 숨습니다. 가장자리의 화살표를 눌러 다시 펼칩니다. "
               "작업 화면은 그대로 쓰고 필요할 때만 보고 싶을 때 좋습니다.",
               "Windows 작업 영역을 줄여 패널 자리를 따로 만듭니다. 다른 창이 패널 밑으로 들어가지 않아 항상 한눈에 보이지만 화면이 그만큼 좁아집니다. "
               "큰 모니터에서 항상 업무를 보고 싶을 때 좋습니다.")
_NO_ACADEMIC = "학사일정을 가져온 뒤 연간 업무 › 반복 규칙에서 만들 수 있습니다"
_MUTED = "color:@ink_muted@;"
_CARD = "border:1px solid @line@;border-radius:8px;background:@surface@;"


def resume_page(stored):
    """The wizard page a stored ``setup_step`` value resumes on (anything unknown starts at the first page)."""
    if stored == "2":
        return PAGE_IMPORT  # the old voice page: its controls moved to the import page
    return int(stored) if stored in STEP_VALUES else PAGE_INTRO


def agent_connection_available():
    return importlib.util.find_spec("schedule_helper.qt_agent_connection") is not None


def setup_needed(store):
    return store.get_setting("setup_completed_version") != "1"  # a blank work end is allowed ("설정 안 함")


def _import_academic(workspace, wizard, path=None):
    """The wizard's 학사일정 가져오기: the 학사 일정 screen's import (preview, undo), with the wizard as its dialogs' owner.
    Returns the import report (None when cancelled or failed)."""
    from .qt_academic import import_file

    return import_file(workspace, path, parent=wizard)


# -- Windows start-up (thin wrappers over qt_preferences so tests and non-Windows runs can replace them) ---------------
def _autostart_supported(store):
    if sys.platform != "win32":
        return False
    try:
        from .qt_preferences import PreferencesPanel

        return PreferencesPanel._is_default_database(store)
    except (ImportError, OSError, ValueError):
        return False


def _autostart_read():
    from . import qt_preferences as prefs

    try:
        return (prefs._read_login() or "").casefold() == prefs._launch_command().casefold()
    except (ImportError, OSError, ValueError):
        return False


def _autostart_write(enabled):
    from . import qt_preferences as prefs

    prefs._set_login(bool(enabled))


# -- small widgets ----------------------------------------------------------------------------------------------------
def _label(text="", *, muted=False, bold=False, wrap=True, size=None, name=""):
    label = QLabel(text)
    label.setWordWrap(wrap)
    style = (_MUTED if muted else "") + ("font-weight:bold;" if bold else "") + (f"font-size:{size}px;" if size else "")
    if style:
        theme.styled(label, style)
    if name:
        label.setObjectName(name)
    return label


def _box(text, name=""):
    note = _label(text, muted=True, name=name)
    theme.styled(note, "background:@surface_alt@;border-radius:6px;padding:10px 12px;color:@ink_muted@;")
    return note


def _chip(name, color):
    chip = QLabel(f'<span style="color:{color}">●</span> {name}')
    chip.setTextFormat(Qt.TextFormat.RichText)
    theme.styled(chip, "border:1px solid @line@;border-radius:11px;padding:2px 9px;background:@surface@;")
    chip.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
    return chip


def _clear(layout):
    while layout.count():
        item = layout.takeAt(0)
        widget, inner = item.widget(), item.layout()
        if widget is not None:
            widget.setParent(None)
            widget.deleteLater()
        elif inner is not None:
            _clear(inner)


class _ChoiceCard(QFrame):
    """One option as a card: a radio button with its title and the whole description under it (visible, not only when chosen)."""

    def __init__(self, name, title, text):
        super().__init__()
        self.setObjectName("setupChoiceCard")
        self.radio = QRadioButton(title)
        self.radio.setObjectName(name)
        self.radio.setAccessibleName(title)
        self.radio.setAccessibleDescription(text)
        theme.styled(self.radio, "QRadioButton{font-weight:bold;background:transparent;border:0}")
        self.description = _label(text, muted=True, size=11)
        self.description.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setCursor(Qt.CursorShape.PointingHandCursor)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 8, 12, 9)
        layout.setSpacing(2)
        layout.addWidget(self.radio)
        description = QHBoxLayout()
        description.setContentsMargins(24, 0, 0, 0)  # under the title, not under the radio dot
        description.addWidget(self.description)
        layout.addLayout(description)
        self.set_selected(False)

    def set_selected(self, selected):
        look = ("border:1.5px solid @primary@;background:@selection_bg@;" if selected else "border:1px solid @line@;background:@surface@;")
        theme.styled(self, "QFrame#setupChoiceCard{border-radius:7px;" + look + "}QLabel{border:0;background:transparent}")

    def mousePressEvent(self, event):  # noqa: N802
        if event.button() == Qt.MouseButton.LeftButton:
            self.radio.click()
            self.radio.setFocus()
        super().mousePressEvent(event)


class _ChoiceGroup(QObject):
    """Radio cards that behave like the combo box they replace: ``currentIndex`` / ``setCurrentIndex`` / ``currentIndexChanged``."""

    currentIndexChanged = Signal(int)

    def __init__(self, name, options):
        super().__init__()
        self.widget = QWidget()
        column = QVBoxLayout(self.widget)
        column.setContentsMargins(0, 0, 0, 0)
        column.setSpacing(6)
        self._buttons = QButtonGroup(self)
        self._buttons.setExclusive(True)
        self.cards = []
        self._index = -1
        for index, (title, text) in enumerate(options):
            card = _ChoiceCard(f"{name}.{index}", title, text)
            self._buttons.addButton(card.radio, index)
            card.radio.toggled.connect(lambda checked, index=index: checked and self._chosen(index))
            column.addWidget(card)
            self.cards.append(card)

    def _chosen(self, index):
        self._index = index
        for number, card in enumerate(self.cards):
            card.set_selected(number == index)
        self.currentIndexChanged.emit(index)

    def count(self):
        return len(self.cards)

    def itemText(self, index):  # noqa: N802
        return self.cards[index].radio.text()

    def currentIndex(self):  # noqa: N802
        return self._index

    def setCurrentIndex(self, index):  # noqa: N802
        if 0 <= index < len(self.cards):
            self.cards[index].radio.setChecked(True)


class _Page(QWizardPage):
    """A wizard page whose entry hook and completeness rule are plain callables set by the wizard."""

    def __init__(self):
        super().__init__()
        self.on_show = None
        self.is_ready = None

    def initializePage(self):  # noqa: N802
        if self.on_show is not None:
            self.on_show()

    def isComplete(self):  # noqa: N802
        return True if self.is_ready is None else bool(self.is_ready())


class _StepList(QWidget):
    """The left list of the seven steps: done ✓, current bold, optional marked, skipped struck through."""

    def __init__(self):
        super().__init__()
        self.setObjectName("setup.steps")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 14, 0, 14)
        layout.setSpacing(2)
        layout.addWidget(_label("설정 순서", muted=True, size=11))
        self.rows = {}
        for page in PAGE_ORDER:
            row = QLabel()
            row.setTextFormat(Qt.TextFormat.RichText)
            row.setContentsMargins(6, 4, 6, 4)
            layout.addWidget(row)
            self.rows[page] = row
        layout.addStretch()
        self.setMinimumWidth(150)
        self.update_steps(PAGE_INTRO, False)

    def update_steps(self, current, skip_routines):
        position = PAGE_ORDER.index(current) if current in PAGE_ORDER else 0
        for index, page in enumerate(PAGE_ORDER):
            skipped = page == PAGE_ROUTINES and skip_routines
            mark = "✓" if index < position and not skipped else str(index + 1)
            text = f"{mark}&nbsp;&nbsp;{_STEP_TITLES[page]}"
            if page in _OPTIONAL:
                text += theme.css('<br><small style="color:@ink_muted@">&nbsp;&nbsp;&nbsp;&nbsp;&nbsp;선택</small>')
            if skipped:
                text = f"<s>{text}</s>"
            row = self.rows[page]
            row.setText(text)
            color = "@primary@" if index == position else ("@ink@" if index < position and not skipped else "@ink_muted@")
            style = f"color:{color};"
            if index == position:
                style += "font-weight:bold;background:@selection_bg@;border-left:3px solid @primary@;"
            if skipped:
                style += "color:@ink_disabled@;"
            theme.styled(row, style)


class _RoleCard(QPushButton):
    def __init__(self, role):
        super().__init__()
        self.role = role
        self.setCheckable(True)
        self.setAutoDefault(False)
        self.setObjectName("setup.role." + role.id)
        self.setAccessibleName(f"{role.name}. {role.summary}")
        self.setMinimumHeight(86)
        # The card's own sheet carries the height: the app sheet's QPushButton{min-height:18px} would otherwise squash
        # the two lines inside (a widget's own sheet wins over the application sheet).
        theme.styled(self, "QPushButton{min-height:72px;padding:0;border:1.5px solid @line@;border-radius:7px;"
                           "background:@surface@;text-align:left}"
                           "QPushButton:hover{border-color:@line_strong@;background:@surface@}"
                           "QPushButton:focus{border-color:@line_strong@;background:@surface@}"
                           "QPushButton:checked,QPushButton:checked:focus,QPushButton:checked:hover"
                           "{border-color:@primary@;background:@selection_bg@}")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(11, 8, 11, 8)
        layout.setSpacing(2)
        title = _label(role.name, bold=True)
        summary = _label(role.summary, muted=True, size=11)
        for part, look in ((title, "font-weight:bold;"), (summary, _MUTED + "font-size:11px;")):
            part.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
            theme.styled(part, look + "background:transparent;border:0;")
            layout.addWidget(part)
        layout.addStretch()


class _RolePreview(QFrame):
    """The right-hand panel of the role page: the values the chosen role will fill in."""

    def __init__(self):
        super().__init__()
        self.setObjectName("setupPreview")
        theme.styled(self, "QFrame#setupPreview{border:1px solid @line@;border-radius:8px;background:@surface_alt@}")
        self.setFixedWidth(230)
        self._layout = QVBoxLayout(self)
        self.values = {}
        self.show_role(None, False)

    def show_role(self, role, reopened):
        _clear(self._layout)
        self.values = {}
        if role is None:
            empty = _label("왼쪽에서 하나를 고르면\n채워질 값이 여기 보입니다.", muted=True)
            empty.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self._layout.addWidget(empty)
            self._layout.addStretch()
            return
        self._layout.addWidget(_label("채워질 값", muted=True, size=12))
        for name, color in role.categories:
            self._layout.addWidget(_chip(name, color))
        rows = (("근무 종료", role.work_end or "설정 안 함"), ("알림 강도", MODE_LABELS[role.notification_mode]),
                ("패널", PLACEMENTS[role.overlay_placement]),
                ("학사 일정 탭", "그대로 둠" if reopened else ("표시" if role.show_academic else "숨김")),
                ("반복 업무 후보", f"{len(role.routines)}개"))
        for key, value in rows:
            line = QHBoxLayout()
            line.addWidget(_label(key, muted=True), 1)
            shown = _label(value, wrap=False)
            shown.setAlignment(Qt.AlignmentFlag.AlignRight)
            line.addWidget(shown)
            self._layout.addLayout(line)
            self.values[key] = shown
        self._layout.addStretch()


class _RoutineRow(QFrame):
    """One repeat-work candidate: a checkbox, its description and, once ticked, its first date and lead days."""

    _MIN_DATE = QDate(2000, 1, 1)

    def __init__(self, routine, match, today, changed):
        super().__init__()
        self.routine, self.match, self.changed = routine, match, changed
        self.setObjectName("setup.routine." + routine.key)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(12, 9, 12, 9)
        layout.setSpacing(2)
        self.check = QCheckBox(routine.title)
        self.check.setStyleSheet("font-weight:bold;")
        self.check.setAccessibleName(routine.title)
        layout.addWidget(self.check)
        layout.addWidget(_label(routine.description, muted=True, size=11))
        academic = routine.kind == "academic"
        if academic:
            note = f"기준: {match[1]}" if match else _NO_ACADEMIC
        else:
            note = routine.note
        self.note = _label(note, muted=True, size=11)
        set_shown(self.note, bool(note))
        layout.addWidget(self.note)
        self.hint = _label("첫 날짜를 지정해야 만들 수 있습니다.", size=11)
        theme.styled(self.hint, "color:@warning_ink@;")
        self.hint.setVisible(False)
        layout.addWidget(self.hint)
        self.first_edit = None
        self.lead = QSpinBox()
        self.lead.setRange(0, 60)
        self.lead.setValue(routine.lead_days)
        self.lead.setAccessibleName(f"{routine.title} 미리 알림 일수")
        self.edit = QWidget()
        edit = QHBoxLayout(self.edit)
        edit.setContentsMargins(24, 4, 0, 0)
        if not academic:
            self.first_edit = QDateEdit()
            self.first_edit.setCalendarPopup(True)
            self.first_edit.setDisplayFormat("yyyy-MM-dd")
            self.first_edit.setMinimumDate(self._MIN_DATE)
            self.first_edit.setAccessibleName(f"{routine.title} 첫 날짜")
            if routine.kind == "date_required":
                self.first_edit.setSpecialValueText("날짜를 지정하세요")  # the minimum date stands for "not set yet"
                self.first_edit.setDate(self._MIN_DATE)
            else:
                self.set_first(role_presets.default_first_date(routine, today) or today)
            self.first_edit.dateChanged.connect(self._edited)
            edit.addWidget(_label("첫 날짜", muted=True, wrap=False))
            edit.addWidget(self.first_edit)
        edit.addWidget(_label("미리 알림", muted=True, wrap=False))
        edit.addWidget(self.lead)
        edit.addWidget(_label("일 전" if academic else "근무일 전", muted=True, wrap=False))
        edit.addStretch()
        layout.addWidget(self.edit)
        self.edit.setVisible(False)
        self.check.setEnabled(not academic or match is not None)
        self.check.toggled.connect(self._toggled)
        theme.styled(self, "QFrame{border:0;border-top:1px solid @line_soft@}QLabel,QCheckBox{border:0}")

    def set_first(self, day):
        self.first_edit.setDate(QDate(day.year, day.month, day.day))

    def first(self):
        if self.first_edit is None:
            return None
        value = self.first_edit.date()
        if self.routine.kind == "date_required" and value == self._MIN_DATE:
            return None
        return value.toPython()

    def invalid(self):
        return self.check.isChecked() and self.routine.kind == "date_required" and self.first() is None

    def choice(self):
        if not self.check.isChecked():
            return None
        return RoutineChoice(self.routine.key, self.first(), self.lead.value())

    def _toggled(self, checked):
        self.edit.setVisible(checked)
        self._edited()

    def _edited(self, *_):
        self.hint.setVisible(self.invalid())
        self.changed()


class SetupWizard(QWizard):
    def __init__(self, workspace, *, reopened=False):
        super().__init__(workspace)
        self.workspace = workspace
        self.store = workspace.store
        self._allow_blank = reopened  # the first run asks for a clear choice; a later visit may leave it blank
        self._reopened = reopened
        self._role = None
        self._restoring = False
        self._routine_rows = []
        self._agent_page = None
        self.setWindowTitle("처음 설정 다시 열기" if reopened else "첫 실행 · 시작 안내")
        self.setButtonText(QWizard.BackButton, "이전")
        self.setButtonText(QWizard.NextButton, "다음")
        self.setButtonText(QWizard.FinishButton, "적용" if reopened else "시작하기")
        self.setButtonText(QWizard.CancelButton, "닫기" if reopened else "나중에 계속")
        fit_to_available(self, 820, 600, min_width=640)  # never taller than the screen; each page scrolls inside
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)  # the Aero style leaves an empty 75px band on top and pushes the buttons off a short window
        self.steps = _StepList()
        self.setSideWidget(self.steps)

        self._build_intro()
        self._build_role()
        self._build_basic()
        self._build_work()
        self._build_routines()
        self._build_agent()
        self._build_import()
        self._build_last()

        # Only an interrupted first run resumes where it stopped; "처음 설정 다시 열기" always starts at the first page.
        self._resume_step = PAGE_INTRO if reopened else resume_page(self.store.get_setting("setup_step", "0"))
        if self._resume_step and not reopened:
            self._restore_draft()
        self._autostart_start = self.autostart.isChecked()
        self.update_tags()
        self.preview.show_role(self.current_role(), reopened)
        with self.store._write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS onboarding_state(
                id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, step INTEGER NOT NULL,
                disposition TEXT NOT NULL, notice_ack_utc TEXT, completed_utc TEXT)""")
            if self.store.get_setting("setup_completed_version") == "1":
                # ES-19: a user who finished the setup stays completed however often the page is reopened and closed
                db.execute("INSERT OR IGNORE INTO onboarding_state VALUES(1,1,?,'completed',NULL,?)",
                           (PAGE_LAST, datetime.now(timezone.utc).isoformat()))
                db.execute("UPDATE onboarding_state SET disposition='completed',completed_utc=COALESCE(completed_utc,?) WHERE id=1",
                           (datetime.now(timezone.utc).isoformat(),))
            else:
                db.execute("INSERT OR IGNORE INTO onboarding_state VALUES(1,1,?,'started',NULL,NULL)",
                           (self._resume_step,))
        self.currentIdChanged.connect(self._remember_step)
        self.currentIdChanged.connect(lambda _id: self.refresh_steps())

    # -- page construction ---------------------------------------------------------------------------------------------
    def _new_page(self, page_id, title, description):
        page = _Page()
        page.setTitle(title)
        page.setSubTitle(description)
        outer = QVBoxLayout(page)
        outer.setContentsMargins(0, 0, 0, 0)
        body = QWidget()
        layout = QVBoxLayout(body)
        area = QScrollArea()  # the title stays, the body scrolls when the window is short
        area.setWidgetResizable(True)
        area.setFrameShape(QFrame.Shape.NoFrame)
        area.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        area.setWidget(body)
        outer.addWidget(area)
        page.area = area
        self.setPage(page_id, page)
        return page, layout

    def page_layout(self, title, description, page_id=None):
        """Kept for callers that add a page: the body layout of a new page (default id: the next free one)."""
        page_id = max(self.pageIds(), default=-1) + 1 if page_id is None else page_id
        return self._new_page(page_id, title, description)[1]

    def _build_intro(self):
        reopened = self._reopened
        page, layout = self._new_page(PAGE_INTRO, "업무 비서에 오신 것을 환영합니다" if not reopened else "처음 설정 다시 보기",
                                      "업무를 잊지 않게 다시 보여 주는 개인 비서입니다. 설정은 2분 정도 걸립니다." if not reopened
                                      else "지금 설정이 채워져 있습니다. 바꾸지 않아도 되고, 업무 자료는 그대로입니다.")
        cards = QHBoxLayout()
        for number, (title, text) in enumerate((
                ("빠르게 등록", "공문 캡처, 글, 파일, 음성으로 업무를 등록합니다."),
                ("패널에 다시 보여 줌", "다른 일을 하는 중에도 화면 가장자리에 할 일이 남아 있습니다."),
                ("제때 알림", "마감과 준비 시점에 맞춰 알려 줍니다.")), 1):
            card = QFrame()
            theme.styled(card, "QFrame{" + _CARD + "}QLabel{border:0}")
            inner = QVBoxLayout(card)
            badge = _label(str(number), bold=True, wrap=False)
            badge.setFixedSize(24, 24)
            badge.setAlignment(Qt.AlignmentFlag.AlignCenter)
            theme.styled(badge, "background:@selection_bg@;color:@selection_ink@;border-radius:12px;font-weight:bold;")
            inner.addWidget(badge)
            inner.addWidget(_label(title, bold=True))
            inner.addWidget(_label(text, muted=True, size=12))
            inner.addStretch()
            cards.addWidget(card, 1)
        layout.addLayout(cards)
        layout.addWidget(_box("업무와 원본 자료는 이 PC에만 저장됩니다. 이 앱은 업무 자료를 외부로 보내지 않습니다. "
                              "AI 앱(Claude, ChatGPT)을 연결하면 그 앱이 이 PC의 업무 도구를 직접 사용합니다. AI 연결 없이도 직접 등록과 알림을 사용할 수 있습니다. "
                              "여기서 고르는 값은 모두 나중에 설정에서 바꿀 수 있고, 마지막 단계의 시작하기를 누르기 전에는 아무것도 저장하지 않습니다."
                              if not reopened else
                              "다시 열어도 업무 자료는 바뀌지 않습니다. 이 앱은 업무 자료를 외부로 보내지 않습니다. 마지막 단계의 적용을 누르기 전에는 아무것도 저장하지 않으며, "
                              "다른 직군을 적용해도 없는 업무 구분만 추가합니다.", "setup.note"))
        layout.addStretch()

    def _build_role(self):
        page, layout = self._new_page(PAGE_ROLE, "어떤 일을 하시나요?",
                                      "고른 직군에 맞춰 업무 구분과 기본 설정을 채워 둡니다. 가짜 업무나 마감은 만들지 않습니다.")
        page.is_ready = lambda: self._role is not None
        row = QHBoxLayout()
        grid = QGridLayout()
        grid.setSpacing(8)
        self.role_group = QButtonGroup(self)
        self.role_group.setExclusive(True)
        self.role_cards = {}
        for index, role in enumerate(role_presets.PRESETS):
            card = _RoleCard(role)
            card.toggled.connect(lambda checked, role_id=role.id: checked and self._pick_role(role_id))
            self.role_group.addButton(card)
            self.role_cards[role.id] = card
            grid.addWidget(card, index // 2, index % 2)
        grid.setRowStretch(len(role_presets.PRESETS) // 2 + 1, 1)
        row.addLayout(grid, 1)
        self.preview = _RolePreview()
        row.addWidget(self.preview, 0, Qt.AlignmentFlag.AlignTop)
        layout.addLayout(row)

    def _section(self, layout, title, key, group, note=""):
        """One titled block of radio cards (every option's description stays visible) inside the panel page's frame."""
        holder = QWidget()
        column = QVBoxLayout(holder)
        column.setContentsMargins(14, 12, 14, 6)
        column.setSpacing(6)
        head = QHBoxLayout()
        head.addWidget(_label(title, bold=True), 0)
        tag = QLabel()
        theme.styled(tag, "color:@selection_ink@;background:@selection_bg@;border-radius:3px;padding:1px 6px;font-size:10px;")
        tag.setVisible(False)
        head.addWidget(tag)
        head.addStretch()
        column.addLayout(head)
        self.tags[key] = tag
        column.addWidget(group.widget)
        if note:
            column.addWidget(_label(note, muted=True, size=11))
        layout.addWidget(holder)

    def _build_basic(self):
        page, layout = self._new_page(PAGE_BASIC, "패널과 알림",
                                      "패널을 어떻게 보이고, 마감을 얼마나 강하게 알릴지 고릅니다. 직군에 맞춰 채워 두었으니 그대로 두거나 바꾸세요.")
        form = QVBoxLayout()
        form.setSpacing(0)
        frame = QFrame()
        theme.styled(frame, "QFrame#setupForm{border:1px solid @line@;border-radius:8px}")
        frame.setObjectName("setupForm")
        frame.setLayout(form)
        layout.addWidget(frame)
        self.tags = {}
        self.placement = _ChoiceGroup("setup.placement", [(name, PANEL_CARDS[index]) for index, name in enumerate(PLACEMENTS)])
        self.placement.setCurrentIndex(OverlaySettings.read(self.store).placement)
        self._section(form, "패널 표시 방식", "panel", self.placement,
                      "나중에 설정 › 일반에서 바꿀 수 있습니다.")
        self.intensity = _ChoiceGroup("setup.alert", [(name, ALERT_CARDS[index]) for index, name in enumerate(MODE_LABELS)])
        level = self.store.get_setting("notification_mode", "1")
        self.intensity.setCurrentIndex(int(level) if level in ("0", "1", "2", "3") else 1)
        self._section(form, "알림 강도", "alert", self.intensity, ALERT_COMMON)
        supported = _autostart_supported(self.store)
        self.autostart = QCheckBox("PC 켤 때 자동 실행")
        self.autostart.setObjectName("setup.autostart")
        self.autostart.setEnabled(supported)
        self.autostart.setChecked(_autostart_read() if supported else False)
        self.autostart_help = _label("꺼 두면 PC를 켠 뒤 앱을 직접 열기 전까지 알림이 오지 않습니다." if supported else
                                     "기본 업무 저장소를 쓰는 Windows에서만 설정할 수 있습니다.", muted=True, size=11)
        start = QWidget()
        column = QVBoxLayout(start)
        column.setContentsMargins(14, 12, 14, 12)
        column.setSpacing(4)
        column.addWidget(_label("PC 시작", bold=True))
        column.addWidget(self.autostart)
        column.addWidget(self.autostart_help)
        form.addWidget(start)
        layout.addStretch()
        self.intensity.currentIndexChanged.connect(self._basic_edited)
        self.placement.currentIndexChanged.connect(self._basic_edited)

    def _build_work(self):
        page, layout = self._new_page(PAGE_WORK, "근무 시간",
                                      "평소 근무가 끝나는 시각입니다. 마감 시각이 적혀 있지 않은 업무의 '마감 초과'와 알림 시각이 이 시각을 따릅니다.")
        page.is_ready = self._basic_ready
        frame = QFrame()
        theme.styled(frame, "QFrame#setupWork{border:1px solid @line@;border-radius:8px}")
        frame.setObjectName("setupWork")
        line = QHBoxLayout(frame)
        line.setContentsMargins(14, 12, 14, 12)
        line.addWidget(_label("평소 근무 종료", bold=True), 0, Qt.AlignmentFlag.AlignTop)
        line.itemAt(0).widget().setFixedWidth(130)
        column = QVBoxLayout()
        control = QHBoxLayout()
        self.end_time = QLineEdit(self.store.get_setting("work_end") or DEFAULT_WORK_END)
        self.end_time.setObjectName("setup.workEnd")
        self.end_time.setAccessibleName("평소 근무 종료 시각")
        self.end_time.setPlaceholderText("HH:MM · 비워 두면 설정 안 함" if self._allow_blank else "HH:MM (예: 18:00)")
        self.end_time.setFixedWidth(120)
        control.addWidget(self.end_time)
        tag = QLabel()
        theme.styled(tag, "color:@selection_ink@;background:@selection_bg@;border-radius:3px;padding:1px 6px;font-size:10px;")
        tag.setVisible(False)
        control.addWidget(tag)
        self.tags["end"] = tag
        control.addStretch()
        column.addLayout(control)
        self.end_help = _label("24시간 형식 HH:MM으로 입력합니다(예: 18:00).", muted=True, size=11)
        column.addWidget(self.end_help)
        line.addLayout(column, 1)
        layout.addWidget(frame)
        self.end_note = _box("", "setup.workNote")
        layout.addWidget(self.end_note)
        self.error = _label("", wrap=True)
        theme.styled(self.error, "color:@danger_ink@;")
        layout.addWidget(self.error)
        layout.addStretch()
        self.end_time.textChanged.connect(self._basic_edited)
        self._basic_edited()

    def _build_routines(self):
        page, layout = self._new_page(PAGE_ROUTINES, "자주 하는 반복 업무 (선택)",
                                      "체크한 것만 반복 규칙으로 만듭니다. 나중에 연간 업무 › 반복 규칙에서 고치거나 멈출 수 있습니다.")
        page.is_ready = lambda: not any(item.invalid() for item in self._routine_rows)
        page.on_show = self._refresh_routines
        self.routines_page = page
        self.routine_frame = QFrame()
        theme.styled(self.routine_frame, "QFrame#setupRoutines{border:1px solid @line@;border-radius:8px}")
        self.routine_frame.setObjectName("setupRoutines")
        self.routine_layout = QVBoxLayout(self.routine_frame)
        self.routine_layout.setContentsMargins(0, 0, 0, 0)
        self.routine_layout.setSpacing(0)
        layout.addWidget(self.routine_frame)
        self.routine_note = _box("학사 일정 기준 항목은 학사일정을 가져와야 고를 수 있습니다. 가져오기 전에는 비활성으로 남고, "
                                 "가져온 뒤 연간 업무 › 반복 규칙에서 만들 수 있습니다.", "setup.routineNote")
        layout.addWidget(self.routine_note)
        layout.addStretch()

    def _build_agent(self):
        page, layout = self._new_page(PAGE_AGENT, "AI 앱 연결 (선택)",
                                      "연결하면 Claude나 ChatGPT에서 말로 업무를 등록하고 물어볼 수 있습니다. 건너뛰어도 직접 등록과 알림은 모두 됩니다.")
        page.on_show = self._show_agent_page
        self.agent_layout = layout
        self.agent_button = QPushButton("연결 안내 열기")
        self.agent_button.setObjectName("setup.agentGuide")
        self.agent_button.setEnabled(agent_connection_available())
        self.agent_button.setToolTip("" if self.agent_button.isEnabled() else "AI 연결 안내는 곧 제공됩니다. 설정 › AI 연결에서 나중에 열 수 있습니다.")
        self.agent_button.clicked.connect(self.open_agent_guide)
        layout.addWidget(self.agent_button, alignment=Qt.AlignmentFlag.AlignLeft)
        self.agent_slot = QVBoxLayout()
        layout.addLayout(self.agent_slot)
        layout.addWidget(_label("연결한 뒤 AI 앱에서 이렇게 말해 보세요: \"업무 비서에 오늘 할 일 보여줘\", \"이 공문 업무 비서에 등록해줘\"", muted=True))
        layout.addWidget(_box("연결 확인은 업무 자료를 보내지 않습니다. 회사 관리 PC라 막혀 있으면 나중에 설정 › AI 연결에서 다시 시도할 수 있습니다. "
                              "앱이 자료를 AI로 보내지는 않습니다."))
        layout.addStretch()

    def _show_agent_page(self):
        """Embed the AI connection screen the first time the page is shown; fall back to the guide button."""
        if self._agent_page is not None or not agent_connection_available():
            return
        try:
            from .agent_registration import explicit_db_from_argv
            from .qt_agent_connection import AgentConnectionPage

            body = self.page(PAGE_AGENT)
            self._agent_page = AgentConnectionPage(self.store, explicit_db_from_argv(), parent=body)
        except (ImportError, TypeError):
            self._agent_page = None
            return
        self.agent_slot.addWidget(self._agent_page)
        self.agent_button.setVisible(False)
        # The connection screen scrolls by itself: a second scroll bar around it would only nest two bars.
        self.page(PAGE_AGENT).area.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)

    def _import_card(self, name, title, text):
        card = QFrame()
        card.setObjectName(name)
        theme.styled(card, "QFrame{" + _CARD + "}QLabel{border:0}")
        inner = QVBoxLayout(card)
        inner.setContentsMargins(14, 11, 14, 12)
        inner.setSpacing(5)
        inner.addWidget(_label(title, bold=True))
        if text:
            inner.addWidget(_label(text, muted=True, size=12))
        return card, inner

    def _status_label(self, name):
        status = _label("", wrap=True, name=name)
        status.setVisible(False)
        return status

    def _say(self, label, text, *, problem=False):
        theme.styled(label, "color:@danger_ink@;" if problem else "color:@success_ink@;")
        label.setText(text)
        label.setVisible(bool(text))

    def _build_import(self):
        page, layout = self._new_page(PAGE_IMPORT, "기존 자료 가져오기 (선택)",
                                      "학사일정과 지난 업무일지가 있으면 올해 달력과 반복 업무 후보가 빨리 채워집니다. 없거나 모르면 건너뛰세요.")
        page.on_show = self._refresh_import
        workspace = self.workspace
        self.import_counts = {"academic": 0, "journal": 0}
        self.import_hint = _box("이 직군은 학사일정을 먼저 가져오면 학사 기준 반복 업무를 만들 수 있습니다.", "setup.importHint")
        layout.addWidget(self.import_hint)

        # 1. a file in one of the app's standard layouts
        card, inner = self._import_card("setup.import.standard", "① 표준 양식 파일 열기",
                                        "이 앱의 표준 양식으로 정리한 CSV·TSV 파일을 엽니다. 업무일지(" + standard_files.COLUMNS[standard_files.JOURNAL]
                                        + ")인지 학사일정(" + standard_files.COLUMNS[standard_files.ACADEMIC]
                                        + ")인지는 열 구성을 보고 알아서 구분합니다. 가져오기 전에 미리 보고 확인합니다.")
        self.open_standard_button = QPushButton("표준 파일 열기")
        self.open_standard_button.setObjectName("setup.import.open")
        self.open_standard_button.setAutoDefault(False)
        self.open_standard_button.clicked.connect(self.open_standard_file)
        line = QHBoxLayout()
        line.addWidget(self.open_standard_button)
        line.addStretch()
        inner.addLayout(line)
        self.import_status = self._status_label("setup.import.status")
        inner.addWidget(self.import_status)
        layout.addWidget(card)

        # 2. the templates
        card, inner = self._import_card("setup.import.template", "② 양식 받기",
                                        "표준 양식 파일이 아직 없으면 여기서 받으세요. 엑셀 등에서 채워 저장한 뒤 ①의 '표준 파일 열기'로 가져옵니다. "
                                        "예시가 들어 있는 양식은 '예시 ·'로 시작하는 줄을 지우고 쓰세요.")
        self.template_button = QPushButton("양식 받기 ▾")
        self.template_button.setObjectName("setup.import.templateMenu")
        self.template_button.setAutoDefault(False)
        menu = QMenu(self.template_button)
        menu.setObjectName("setup.import.templateActions")
        self.template_actions = {}
        for kind, example in ((standard_files.JOURNAL, True), (standard_files.ACADEMIC, True),
                              (standard_files.JOURNAL, False), (standard_files.ACADEMIC, False)):
            caption = f"{standard_files.NAMES[kind]} 양식 · " + ("예시 줄 포함" if example else "머리글만")
            action = menu.addAction(caption, lambda kind=kind, example=example: self.save_template(kind, example))
            self.template_actions[kind, example] = action
        self.template_button.setMenu(menu)
        line = QHBoxLayout()
        line.addWidget(self.template_button)
        line.addStretch()
        inner.addLayout(line)
        self.template_status = self._status_label("setup.import.templateStatus")
        inner.addWidget(self.template_status)
        layout.addWidget(card)

        # 3. a free-form journal: the connected AI reads it and calls add_annual_observations
        card, inner = self._import_card("setup.import.journal", "③ 한글·Word·PDF·엑셀 등 자유 형식 업무일지", "")
        self.journal_text = _label("", muted=True, size=12, name="setup.import.journalText")
        inner.addWidget(self.journal_text)
        line = QHBoxLayout()
        self.ai_import_button = QPushButton("AI에 맡기기")
        self.ai_import_button.setObjectName("setup.import.ai")
        self.ai_import_button.setAutoDefault(False)
        self.ai_import_button.clicked.connect(self.hand_journal_to_ai)
        self.connect_ai_button = QPushButton("AI 연결 열기")
        self.connect_ai_button.setObjectName("setup.import.connect")
        self.connect_ai_button.setAutoDefault(False)
        self.connect_ai_button.clicked.connect(self.open_agent_guide)
        self.manual_journal_button = QPushButton("문서 보며 직접 정리하기")
        self.manual_journal_button.setObjectName("setup.import.manual")
        self.manual_journal_button.setAutoDefault(False)
        self.manual_journal_button.clicked.connect(workspace.plan_panel._import_mixed)
        for button in (self.ai_import_button, self.connect_ai_button, self.manual_journal_button):
            line.addWidget(button)
        line.addStretch()
        inner.addLayout(line)
        self.ai_status = self._status_label("setup.import.aiStatus")
        inner.addWidget(self.ai_status)
        layout.addWidget(card)

        layout.addWidget(_box("지금 하지 않아도 됩니다. 나중에 연간 업무 › 가져오기 / 학사 일정 › 가져오기에서 할 수 있습니다.", "setup.importFooter"))
        controller = getattr(workspace, "voice", None)
        self.transcript = QLabel()
        layout.addWidget(_label("음성 입력 시험", bold=True))
        if controller:
            layout.addWidget(controller.controls(self.transcript.setText, lambda: self.currentId() == PAGE_IMPORT, self))
        else:
            layout.addWidget(QLabel("이 PC에서는 음성 입력을 쓸 수 없습니다. 설치 버전에서 사용할 수 있습니다."))
        layout.addWidget(self.transcript)
        layout.addStretch()
        self._refresh_import()

    def connected_ai(self):
        """The AI app that is connected (``Claude`` / ``ChatGPT(Codex)`` label) or None; the page asks again each time it is shown."""
        try:
            from .agent_notice import connection_state

            return connection_state(self.store)[0]
        except (ImportError, OSError, ValueError):
            return None

    def _refresh_import(self):
        role = self.current_role()
        self.import_hint.setVisible(bool(role and role.show_academic))
        app = self.connected_ai()
        if app:
            self.journal_text.setText(
                f"{app}가 연결되어 있습니다. 'AI에 맡기기'를 누르면 AI 앱이 열리고 요청이 미리 입력됩니다. AI 앱 대화창에 업무일지 파일을 올리거나 글을 붙여 넣고 "
                "전송하면, AI가 읽어서 언제 어떤 업무를 했는지를 연간 업무에 등록합니다. 먼저 미리 보여 달라고 요청해 두었고, 등록한 뒤에는 AI 앱에서 "
                "'방금 거 되돌려줘'라고 하면 취소됩니다. 이 앱이 파일을 AI에 보내지는 않습니다.")
        else:
            self.journal_text.setText(
                "AI 앱(Claude, ChatGPT)을 연결하면 이런 문서를 AI에게 맡겨 정리할 수 있습니다. 앞 단계에서 연결하지 않았다면 'AI 연결 열기'로 연결하거나, "
                "나중에 설정 › AI 연결에서 할 수 있습니다. 지금은 '문서 보며 직접 정리하기'로 원문을 보며 표준 양식 칸에 옮겨 적을 수도 있습니다.")
        self.ai_import_button.setVisible(bool(app))
        self.connect_ai_button.setVisible(not app)

    # -- the import page's actions ----------------------------------------------------------------------------------------
    def _pick_standard_file(self):
        filename, _ = QFileDialog.getOpenFileName(self, "표준 CSV·TSV 파일 열기", "", "표준 구분 파일 (*.csv *.tsv *.txt)")
        return filename

    def _import_summary(self):
        names = (("academic", "학사일정"), ("journal", "업무일지"))
        text = "가져옴: " + " / ".join(f"{label} {self.import_counts[key]}건" for key, label in names if self.import_counts[key])
        return text + (" · 학사일정은 학사 일정 화면의 되돌리기로 취소할 수 있습니다." if self.import_counts["academic"] else "")

    def open_standard_file(self, path=None):
        """① 표준 파일 열기: the file's columns tell 업무일지 from 학사일정, then that kind's own preview and confirmation run."""
        path = path or self._pick_standard_file()
        if not path:
            return None
        try:
            _text, kind = standard_files.read_standard_file(path)
        except ValueError as error:
            self._say(self.import_status, str(error), problem=True)
            return None
        panel = self.workspace.plan_panel
        if kind == standard_files.ACADEMIC:
            report = _import_academic(self.workspace, self, path)
            done = len(report["added"]) + len(report["updated"]) if report else 0
            key = "academic"
        else:
            panel.feedback.setText("")
            done = panel._import(False, path=path, parent=self) or 0
            key = "journal"
            if not done and panel.feedback.text():
                self._say(self.import_status, panel.feedback.text(), problem=True)
                return None
        if done:
            self.import_counts[key] += done
            self._say(self.import_status, self._import_summary())
        return kind if done else None

    def save_template(self, kind, example, path=None):
        """② 양식 받기: save the bundled template (with its example rows, or the header only)."""
        if path is None:
            path, _ = QFileDialog.getSaveFileName(self, "양식 저장", standard_files.default_file_name(kind, example),
                                                  "탭 구분 파일 (*.tsv)")
        if not path:
            return None
        try:
            saved = standard_files.save_template(kind, path, example=example)
        except OSError as error:
            self._say(self.template_status, f"양식을 저장하지 못했습니다: {error}", problem=True)
            return None
        self._say(self.template_status, f"저장했습니다: {saved}. 엑셀 등에서 채운 뒤 ①의 '표준 파일 열기'로 가져오세요.")
        return saved

    def hand_journal_to_ai(self):
        """③ AI에 맡기기: open the connected AI app with a short request; the user attaches the file there."""
        from . import qt_ai_request

        result = qt_ai_request.request_ai(self.store, qt_ai_request.journal_prompt(), open_guide=self.open_agent_guide)
        self._say(self.ai_status, result.message + ("" if result.outcome == "no_ai" else " 대화창에 업무일지 파일을 올리거나 붙여 넣으세요."),
                  problem=result.outcome != "opened")
        return result

    def _build_last(self):
        page, layout = self._new_page(PAGE_LAST, "이제 사용할 수 있습니다",
                                      "아래 내용으로 시작합니다. 시작하기를 누르면 저장하고 패널이 나타납니다." if not self._reopened
                                      else "아래 내용을 적용합니다. 적용을 누르기 전에는 바뀌지 않습니다.")
        page.on_show = self._fill_summary
        self.summary_frame = QFrame()
        theme.styled(self.summary_frame, "QFrame#setupSummary{border:1px solid @line@;border-radius:8px}")
        self.summary_frame.setObjectName("setupSummary")
        self.summary = QVBoxLayout(self.summary_frame)
        layout.addWidget(self.summary_frame)
        tips = QHBoxLayout()
        for title, text in (("빠른 입력", "Ctrl+Space로 열고 공문 캡처나 글을 붙여 넣으세요."),
                            ("상시 패널", "화면 가장자리에서 오늘 챙길 일을 보여 줍니다."),
                            ("대시보드", "패널의 ≡ 메뉴 › 대시보드 열기에서 달력과 전체 업무를 봅니다.")):
            tip = QFrame()
            theme.styled(tip, "QFrame{" + _CARD + "}QLabel{border:0}")
            inner = QVBoxLayout(tip)
            inner.addWidget(_label(title, bold=True))
            inner.addWidget(_label(text, muted=True, size=12))
            inner.addStretch()
            tips.addWidget(tip, 1)
        layout.addLayout(tips)
        self.final_error = _label("", wrap=True)
        self.final_error.setObjectName("setup.finalError")
        theme.styled(self.final_error, "color:@danger_ink@;")
        layout.addWidget(self.final_error)
        layout.addStretch()

    # -- state ---------------------------------------------------------------------------------------------------------
    def _today(self):
        return date.today()

    def current_role(self):
        return role_presets.preset(self._role) if self._role else None

    def _has_routines(self):
        role = self.current_role()
        return bool(role and role.routines)

    def _pick_role(self, role_id):
        """Choosing a card (re)fills the basic page from the preset and clears the routine choices."""
        self._role = role_id
        role = role_presets.preset(role_id)
        self.end_time.setText(role.work_end)
        self.intensity.setCurrentIndex(role.notification_mode)
        self.placement.setCurrentIndex(role.overlay_placement)
        self._rebuild_routines([])
        self.preview.show_role(role, self._reopened)
        self.update_tags()
        self.page(PAGE_ROLE).completeChanged.emit()
        self.refresh_steps()

    def update_tags(self):
        role = self.current_role()
        show = role is not None and role.id != "custom"
        same = {} if role is None else {"end": self.end_time.text().strip() == role.work_end,
                                        "alert": self.intensity.currentIndex() == role.notification_mode,
                                        "panel": self.placement.currentIndex() == role.overlay_placement}
        for key, tag in self.tags.items():
            tag.setText(f"{role.name} 기본값" if role else "")
            tag.setVisible(bool(show and same.get(key)))

    def _time_problem(self):
        """What the red line says about a bad work end (the first run does not accept an empty one, a reopened window does)."""
        return ("평소 근무 종료 시각을 24시간 형식 HH:MM으로 입력하거나 비워 두세요." if self._allow_blank
                else "평소 근무 종료 시각을 24시간 형식 HH:MM(예: 18:00)으로 입력하세요.")

    def _basic_edited(self, *_):
        self.error.setText("" if self._basic_ready() else self._time_problem())
        self._refresh_end_note()
        self.update_tags()
        page = self.page(PAGE_WORK)
        if page is not None:
            page.completeChanged.emit()

    def _refresh_end_note(self):
        """Why the work end is asked, in the user's own number (desktop_timing: an untimed deadline falls due at the work end)."""
        value = self.end_time.text().strip()
        end = value if _TIME.fullmatch(value) else "근무 종료 시각"
        paragraphs = [f"이 시각은 마감 '시각'이 적혀 있지 않은 업무의 마감 시한으로 쓰입니다. 예를 들어 '12월 22일 마감'만 있고 시각이 없으면, "
                      f"12월 22일 {end}부터 '마감 초과'로 표시하고 알림도 이 시각을 기준으로 냅니다. "
                      "('적극적으로' 알림은 이 시각의 3시간·1시간·10분 전에 알립니다.)"]
        if self._allow_blank:
            paragraphs.append("비워 두면 날짜가 지난 다음 날부터 '마감 초과'로 표시하고, 시각 없는 마감 알림은 '시각 미명시 마감 알림' 시각(기본 17:00)에 나갑니다.")
        paragraphs.append("특정한 날만 일찍 끝나면 설정에서 '단축 근무일'로 그날만 바꿀 수 있습니다. 근무 종료 시각 자체도 설정 › 일반에서 나중에 바꿀 수 있습니다.")
        self.end_note.setText(chr(10).join(paragraphs))

    def _basic_ready(self):
        value = self.end_time.text().strip()
        return bool(_TIME.fullmatch(value)) if (value or not self._allow_blank) else True

    def refresh_steps(self):
        self.steps.update_steps(self.currentId(), not self._has_routines() and self._role is not None)

    # -- routines ------------------------------------------------------------------------------------------------------
    def _routine_state(self):
        state = []
        for item in self._routine_rows:
            if item.check.isChecked():
                first = item.first()
                state.append({"key": item.routine.key, "first": first.isoformat() if first else None, "lead": item.lead.value()})
        return state

    def _refresh_routines(self):
        self._rebuild_routines(self._routine_state())  # the academic matches may have changed on a later page

    def _rebuild_routines(self, state):
        _clear(self.routine_layout)
        self._routine_rows = []
        role = self.current_role()
        wanted = {entry.get("key"): entry for entry in state if isinstance(entry, dict)}
        today = self._today()
        for routine in (role.routines if role else ()):
            match = role_presets.academic_match(self.store._connection, routine, today) if routine.kind == "academic" else None
            item = _RoutineRow(routine, match, today, self._routines_changed)
            self.routine_layout.addWidget(item)
            self._routine_rows.append(item)
            entry = wanted.get(routine.key)
            if entry is not None and item.check.isEnabled():
                try:
                    if item.first_edit is not None and entry.get("first"):
                        item.set_first(date.fromisoformat(entry["first"]))
                    lead = entry.get("lead")
                    if type(lead) is int and 0 <= lead <= 60:
                        item.lead.setValue(lead)
                except (TypeError, ValueError):
                    pass
                item.check.setChecked(True)
        self.routine_note.setVisible(bool(role and role.show_academic))
        self._routines_changed()

    def _routines_changed(self):
        page = self.page(PAGE_ROUTINES)
        if page is not None:
            page.completeChanged.emit()

    def _choices(self):
        choices = []
        for item in self._routine_rows:
            if item.invalid():
                raise ValueError(f"'{item.routine.title}'은(는) 첫 날짜를 지정해야 만들 수 있습니다.")
            choice = item.choice()
            if choice is not None:
                choices.append(choice)
        return choices

    # -- draft ---------------------------------------------------------------------------------------------------------
    def draft(self):
        return {"role": self._role, "routines": self._routine_state(), "end": self.end_time.text(),
                "alert": self.intensity.currentIndex(), "panel": self.placement.currentIndex(),
                "autostart": self.autostart.isChecked()}

    def _save_draft(self):
        if not self._reopened and self.store.get_setting("setup_completed_version") != "1":
            self.store.set_setting("setup_draft", json.dumps(self.draft(), ensure_ascii=False))

    def _restore_draft(self):
        try:
            data = json.loads(self.store.get_setting("setup_draft") or "")
        except ValueError:
            return
        if not isinstance(data, dict):
            return
        self._restoring = True
        try:
            role = data.get("role")
            if role in self.role_cards:
                self.role_cards[role].setChecked(True)  # fills the preset values first, the draft overrides them below
            end = data.get("end")
            if isinstance(end, str):
                self.end_time.setText(end)
            for combo, key, top in ((self.intensity, "alert", len(MODE_LABELS)), (self.placement, "panel", len(PLACEMENTS))):
                if type(data.get(key)) is int and 0 <= data[key] < top:
                    combo.setCurrentIndex(data[key])
            if self.autostart.isEnabled() and isinstance(data.get("autostart"), bool):
                self.autostart.setChecked(data["autostart"])
            if isinstance(data.get("routines"), list):
                self._rebuild_routines(data["routines"])
        finally:
            self._restoring = False

    # -- navigation ----------------------------------------------------------------------------------------------------
    def nextId(self):  # noqa: N802
        current = self.currentId()
        if current not in PAGE_ORDER:
            return -1
        index = PAGE_ORDER.index(current) + 1
        following = PAGE_ORDER[index] if index < len(PAGE_ORDER) else -1
        if following == PAGE_ROUTINES and not self._has_routines():
            following = PAGE_AGENT  # a preset without candidates (or no preset yet) has nothing to tick
        return following

    def open_agent_guide(self):
        try:
            from PySide6.QtWidgets import QDialog, QDialogButtonBox

            from .agent_registration import explicit_db_from_argv
            from .qt_agent_connection import AgentConnectionPage
            guide = QDialog(self)
            guide.setWindowTitle("AI 연결")
            layout = QVBoxLayout(guide)
            layout.addWidget(AgentConnectionPage(self.store, explicit_db_from_argv(), parent=guide))
            close = QDialogButtonBox(QDialogButtonBox.StandardButton.Close)
            close.rejected.connect(guide.reject)
            layout.addWidget(close)
            fit_to_available(guide, 820, 640)
            guide.exec()
            guide.deleteLater()
        except (ImportError, TypeError) as error:
            QMessageBox.information(self, "AI 연결 안내", f"AI 연결 안내를 열 수 없습니다. 설정 › AI 연결에서 다시 시도하세요.\n{error}")
        refresh = getattr(self.workspace, "refresh_agent_chip", None)
        if refresh is not None:
            refresh()

    def showEvent(self, event):  # noqa: N802
        super().showEvent(event)
        fit_to_available(self, min_width=640)
        if self._resume_step:
            step, self._resume_step = self._resume_step, 0
            if step == PAGE_ROUTINES and not self._has_routines():
                step = PAGE_AGENT
            for _ in range(len(PAGE_ORDER)):  # walk the normal path so Back works from the resumed page
                if self.currentId() == step or self.currentId() == PAGE_LAST:
                    break
                before = self.currentId()
                self.next()
                if self.currentId() == before:
                    break
        self.refresh_steps()

    def reject(self):
        with self.store._write() as db:
            db.execute("UPDATE onboarding_state SET disposition='deferred' WHERE id=1 AND completed_utc IS NULL")
            self._save_draft()
        super().reject()

    def _remember_step(self, step):
        if step >= 0:
            with self.store._write() as db:
                self.store.set_setting("setup_step", str(step))
                db.execute("""UPDATE onboarding_state SET step=?, disposition='started',
                    notice_ack_utc=COALESCE(notice_ack_utc,?) WHERE id=1 AND completed_utc IS NULL""",
                    (step, datetime.now(timezone.utc).isoformat() if step > 0 else None))
                self._save_draft()

    # -- the last page -------------------------------------------------------------------------------------------------
    def _fill_summary(self):
        _clear(self.summary)
        self.final_error.setText("")
        role = self.current_role()

        def line(name, widget):
            holder = QHBoxLayout()
            holder.addWidget(_label(name, muted=True), 0, Qt.AlignmentFlag.AlignTop)
            holder.itemAt(0).widget().setFixedWidth(150)
            holder.addWidget(widget, 1)
            self.summary.addLayout(holder)

        line("하는 일", _label(role.name if role else "직군을 고르지 않음", wrap=False))
        plan, problem = None, ""
        if role is not None:
            try:
                plan = role_presets.plan_preset(self.store._connection, role.id, self._choices(), first_run=not self._reopened,
                                                today=self._today())
            except ValueError as error:
                problem = str(error)
        categories = QWidget()
        inner = QHBoxLayout(categories)
        inner.setContentsMargins(0, 0, 0, 0)
        if role is None:
            inner.addWidget(_label("바뀌지 않음", wrap=False))
        elif self._reopened and plan is not None:
            added = [(name, color) for name, color in plan.add]
            if added:
                inner.addWidget(_label("추가될 구분", muted=True, wrap=False))
                for name, color in added:
                    inner.addWidget(_chip(name, color))
            else:
                inner.addWidget(_label("바뀌지 않음", wrap=False))
        else:
            for name, color in role.categories:
                inner.addWidget(_chip(name, color))
        inner.addStretch()
        line("업무 구분", categories)
        end = self.end_time.text().strip() or "설정 안 함"
        line("근무 종료 · 알림 · 패널", _label(f"{end} · {MODE_LABELS[self.intensity.currentIndex()]} · "
                                           f"{PLACEMENTS[self.placement.currentIndex()]}", wrap=False))
        if role is not None and role.routines:
            count = len(plan.routines) if plan is not None else len(self._routine_state())
            line("반복 업무", _label(f"{count}개 만듦" if count else "만들지 않음", wrap=False))
        chip = getattr(self.workspace, "agent_chip", None)
        if chip is not None and chip.text():
            line("AI", _label(chip.text(), wrap=False))
        if problem:
            self.final_error.setText(problem)

    def _fail(self, message, focus=None):
        self.error.setText(message)
        self.final_error.setText(message)
        if focus is not None:
            focus.setFocus()
        return False

    def finish_setup(self):
        value = self.end_time.text().strip()
        if (value or not self._allow_blank) and not _TIME.fullmatch(value):
            return self._fail(self._time_problem(), self.end_time)
        try:
            choices = self._choices()
        except ValueError as error:
            return self._fail(str(error))
        today = self._today()
        try:
            with self.store._write() as db:  # one transaction: any failure below rolls everything back
                if self._role:
                    role_presets.apply_preset(db, self.workspace.planning, self._role, choices, first_run=not self._reopened,
                                              today=today)
                for key, setting in (("work_end", value or None), ("overlay_placement", str(self.placement.currentIndex())),
                                     ("notification_mode", str(self.intensity.currentIndex())), ("first_run_notice", "1"),
                                     ("setup_step", "0"), ("setup_completed_version", "1")):
                    self.store.set_setting(key, setting)
                write_setting(db, "setup_draft", None)
                db.execute("UPDATE onboarding_state SET step=?, disposition='completed', completed_utc=? WHERE id=1",
                           (PAGE_LAST, datetime.now(timezone.utc).isoformat(),))
        except (ValueError, OSError, sqlite3.Error) as error:
            return self._fail(str(error) if isinstance(error, ValueError) else f"저장하지 못했습니다. 아무것도 바꾸지 않았습니다. {error}")
        self._apply_autostart()
        if self._reopened:
            self.workspace.refresh()
        else:
            self.workspace.navigate("통합 현황")  # refreshes too; the main window is not forced open
        if self.workspace.overlay:
            self.workspace.overlay.configure(OverlaySettings.read(self.store))
        return True

    def _apply_autostart(self):
        wanted = self.autostart.isChecked()
        if not self.autostart.isEnabled() or wanted == self._autostart_start:
            return
        try:
            _autostart_write(wanted)
        except (OSError, ValueError, ImportError) as error:
            QMessageBox.warning(self, "PC 켤 때 자동 실행", f"자동 실행을 바꾸지 못했습니다. 설정 › 일반에서 다시 시도하세요.\n{error}")

    def accept(self):
        if self.finish_setup():
            super().accept()
