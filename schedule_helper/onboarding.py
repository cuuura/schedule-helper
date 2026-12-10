"""First-run setup for the native desktop workspace."""
import re
from datetime import datetime, timezone

import importlib.util

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QFrame, QLabel, QLineEdit, QMessageBox, QPushButton, QScrollArea, QVBoxLayout, QWidget, QWizard,
    QWizardPage,
)
from .window_fit import fit_to_available
from .desktop_timing import MODE_LABELS
from .overlay_placement import OverlaySettings, PLACEMENTS, PLACEMENT_EFFECTS

# Page ids are the stored ``setup_step`` values: the AI page keeps id 1 (it only changed its content), so a step saved
# by an earlier version still resumes on the same page.
PAGE_INTRO, PAGE_AGENT, PAGE_VOICE, PAGE_IMPORT, PAGE_LAST = range(5)
STEP_VALUES = tuple(str(page) for page in range(5))

# Pre-filled in the wizard when no work end time is stored yet (the user can still clear it on a reopened wizard).
DEFAULT_WORK_END = "18:00"


def resume_page(stored):
    """The wizard page a stored ``setup_step`` value resumes on (anything unknown starts at the first page)."""
    return int(stored) if stored in STEP_VALUES else PAGE_INTRO


def agent_connection_available():
    return importlib.util.find_spec("schedule_helper.qt_agent_connection") is not None


def setup_needed(store):
    return store.get_setting("setup_completed_version") != "1"  # a blank work end is allowed ("설정 안 함")


def _import_academic(workspace, wizard):
    """The wizard's 학사일정 가져오기: the 학사 일정 screen's import (preview, undo), with the wizard as its dialogs' owner."""
    from .qt_academic import import_file

    import_file(workspace, parent=wizard)


class SetupWizard(QWizard):
    _voice_available = True

    def __init__(self, workspace, *, reopened=False):
        super().__init__(workspace)
        self.workspace = workspace
        self.store = workspace.store
        self._allow_blank = reopened  # the first run asks for a clear choice; a later visit may leave it blank
        self.setWindowTitle("처음 설정 다시 열기" if reopened else "첫 실행 · 시작 안내")
        self.setButtonText(QWizard.BackButton, "이전")
        self.setButtonText(QWizard.NextButton, "다음")
        self.setButtonText(QWizard.FinishButton, "설정 완료")
        self.setButtonText(QWizard.CancelButton, "닫기" if reopened else "나중에 계속")
        fit_to_available(self, 700, 540, min_width=480)  # never taller than the screen; each page scrolls inside
        self._reopened = reopened
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)  # the Aero style leaves an empty 75px band on top and pushes the buttons off a short window

        intro = self.page_layout("업무 비서 시작" if not reopened else "처음 설정 다시 보기",
                                 "업무와 원본은 이 PC에 저장합니다." if not reopened
                                 else "지금 설정이 채워져 있습니다. 바꾸지 않아도 되고, 업무 자료는 그대로입니다.")
        notice = QLabel("이 앱은 자료를 외부로 보내지 않습니다. AI 앱(Claude, ChatGPT)을 연결하면 그 앱이 이 PC의 업무 도구를 직접 사용합니다. "
                        "AI 연결 없이도 직접 등록과 알림을 사용할 수 있습니다.")
        notice.setWordWrap(True)
        intro.addWidget(notice)
        engine = self.page_layout("AI 앱 연결 (선택)", "Claude나 ChatGPT에서 말로 업무를 등록하려면 연결하세요. 건너뛰고 나중에 설정 › AI 연결에서 해도 됩니다.")
        about = QLabel("연결하면 AI 앱에서 \"이 공문 등록해줘\", \"업무 비서 입력함 정리해줘\"처럼 말할 수 있습니다. 앱이 자료를 AI로 보내지는 않습니다.")
        about.setWordWrap(True)
        engine.addWidget(about)
        self.agent_button = QPushButton("연결 안내 열기")
        self.agent_button.setObjectName("setup.agentGuide")
        self.agent_button.setEnabled(agent_connection_available())
        self.agent_button.setToolTip("" if self.agent_button.isEnabled() else "AI 연결 안내는 곧 제공됩니다. 설정 › AI 연결에서 나중에 열 수 있습니다.")
        self.agent_button.clicked.connect(self.open_agent_guide)
        engine.addWidget(self.agent_button, alignment=Qt.AlignmentFlag.AlignLeft)
        engine.addStretch()

        voice = self.page_layout("음성 입력 확인", "설치형에서 한국어 음성을 시험할 수 있습니다.")
        controller = getattr(workspace, "voice", None)
        self.transcript = QLabel()
        if controller:
            voice.addWidget(controller.controls(self.transcript.setText, lambda: self.currentId() == PAGE_VOICE, self))
        else:
            voice.addWidget(QLabel("이 PC에서는 음성 입력을 쓸 수 없습니다. 설치 버전에서 사용할 수 있습니다."))
        self._voice_available = bool(controller)  # without a voice helper the page is skipped (nextId / resume)
        voice.addWidget(self.transcript)

        imports = self.page_layout("기존 자료 가져오기", "선택 단계입니다. 가져올 행을 확인한 후 반영합니다.")
        for title, explanation, action in (
                ("업무일지 가져오기", "문서·표 등 형식이 자유로운 기존 업무일지를 읽고 반복 업무 후보를 찾습니다.", workspace.plan_panel._import_mixed),
                ("표준 업무일지 가져오기", "이 앱의 CSV·TSV 양식에 맞춰 정리한 업무 목록을 불러옵니다.", lambda: workspace.plan_panel._import(False)),
                ("학사일정 가져오기", "학사일정 CSV·TSV 파일(일정명·날짜 2열 또는 시작·종료·종류·출처가 있는 5열)을 불러와 달력과 학사 일정 탭에 표시합니다.",
                 lambda: _import_academic(workspace, self))):
            button = QPushButton(title)
            button.setAutoDefault(False)  # the first button must not look like a preselected choice
            button.setDefault(False)
            button.clicked.connect(action)
            imports.addWidget(button, alignment=Qt.AlignmentFlag.AlignLeft)
            note = QLabel(explanation)
            note.setObjectName("muted")
            note.setWordWrap(True)
            imports.addWidget(note)
        imports.addStretch()
        last = self.page_layout("패널과 근무 시간", "날짜만 있는 업무는 지정한 근무 종료 시각부터 마감 초과로 표시합니다.")
        form = QFormLayout()
        last.addLayout(form)
        self.placement = QComboBox()
        self.placement.addItems(PLACEMENTS)
        for index, effect in enumerate(PLACEMENT_EFFECTS):
            self.placement.setItemData(index, effect, Qt.ItemDataRole.ToolTipRole)
        self.placement.setCurrentIndex(OverlaySettings.read(self.store).placement)
        self.intensity = QComboBox()
        self.intensity.addItems(MODE_LABELS)
        level = self.store.get_setting("notification_mode", "1")
        self.intensity.setCurrentIndex(int(level) if level in ("0","1","2","3") else 1)
        self.end_time = QLineEdit(self.store.get_setting("work_end") or DEFAULT_WORK_END)
        self.end_time.setPlaceholderText("HH:MM · 비워 두면 설정 안 함")
        form.addRow("패널 표시", self.placement)
        form.addRow("알림 강도", self.intensity)
        form.addRow("평소 근무 종료 시각", self.end_time)
        self.error = QLabel()
        last.addWidget(self.error)
        # Only an interrupted first run resumes where it stopped; "처음 설정 다시 열기" always starts at the first page.
        self._resume_step = PAGE_INTRO if reopened else resume_page(self.store.get_setting("setup_step", "0"))
        if self._resume_step == PAGE_VOICE and not self._voice_available:
            self._resume_step = PAGE_IMPORT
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

    def nextId(self):
        following = super().nextId()
        if following == PAGE_VOICE and not self._voice_available:
            return PAGE_IMPORT  # a build without the voice helper has nothing to test on that page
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

    def page_layout(self, title, description):
        page = QWizardPage()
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
        self.addPage(page)
        return layout

    def showEvent(self, event):
        super().showEvent(event)
        fit_to_available(self, min_width=480)
        if self._resume_step:
            step, self._resume_step = self._resume_step, 0
            while self.currentId() < step:
                self.next()

    def reject(self):
        with self.store._write() as db:
            db.execute("UPDATE onboarding_state SET disposition='deferred' WHERE id=1 AND completed_utc IS NULL")
        super().reject()

    def _remember_step(self, step):
        if step >= 0:
            with self.store._write() as db:
                self.store.set_setting("setup_step", str(step))
                db.execute("""UPDATE onboarding_state SET step=?, disposition='started',
                    notice_ack_utc=COALESCE(notice_ack_utc,?) WHERE id=1 AND completed_utc IS NULL""",
                    (step, datetime.now(timezone.utc).isoformat() if step > 0 else None))

    def finish_setup(self):
        value = self.end_time.text().strip()
        if (value or not self._allow_blank) and not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
            self.error.setText("평소 근무 종료 시각을 24시간 형식 HH:MM으로 입력하거나 비워 두세요.")
            self.end_time.setFocus()
            return False
        with self.store._write() as db:
            for key, setting in (("work_end", value or None), ("overlay_placement", str(self.placement.currentIndex())),
                                 ("notification_mode", str(self.intensity.currentIndex())), ("first_run_notice","1"),
                                 ("setup_step","0"), ("setup_completed_version","1")):
                self.store.set_setting(key, setting)
            db.execute("UPDATE onboarding_state SET step=?, disposition='completed', completed_utc=? WHERE id=1",
                       (PAGE_LAST, datetime.now(timezone.utc).isoformat(),))
        self.workspace.refresh()
        if self.workspace.overlay:
            self.workspace.overlay.configure(OverlaySettings.read(self.store))
        return True

    def accept(self):
        if self.finish_setup():
            super().accept()
