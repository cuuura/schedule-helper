"""First-run setup for the native desktop workspace."""
import re
from datetime import datetime, timezone

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QComboBox, QFormLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout, QWizard, QWizardPage,
)
from .desktop_timing import MODE_LABELS
from .overlay_placement import OverlaySettings, PLACEMENTS, PLACEMENT_EFFECTS
from .qt_ai_settings import AiSettings


def setup_needed(store):
    return store.get_setting("setup_completed_version") != "1"  # a blank work end is allowed ("설정 안 함")


class SetupWizard(QWizard):
    def __init__(self, workspace, *, reopened=False):
        super().__init__(workspace)
        self.workspace = workspace
        self.store = workspace.store
        self._allow_blank = reopened  # the first run asks for a clear choice; a later visit may leave it blank
        self.setWindowTitle("처음 설정 다시 열기 · 자료 처리 안내" if reopened else "첫 실행 · 자료 처리 안내")
        self.setButtonText(QWizard.BackButton, "이전")
        self.setButtonText(QWizard.NextButton, "다음")
        self.setButtonText(QWizard.FinishButton, "설정 완료")
        self.setButtonText(QWizard.CancelButton, "나중에 계속")
        self.resize(700, 540)

        intro = self.page_layout("업무 비서 시작" if not reopened else "처음 설정 다시 보기",
                                 "업무와 원본은 이 PC에 저장합니다." if not reopened
                                 else "지금 설정이 채워져 있습니다. 바꾸지 않아도 되고, 업무 자료는 그대로입니다.")
        notice = QLabel("AI 분석을 선택하면 지정한 자료를 외부 구독 서비스에 보냅니다. 기관의 자료 반출 기준을 먼저 확인하세요. AI 연결 없이도 직접 등록과 알림을 사용할 수 있습니다.")
        notice.setWordWrap(True)
        intro.addWidget(notice)
        engine = self.page_layout("AI 연결", "공식 CLI 설치와 로그인 상태를 확인하세요. 연결은 나중에 설정할 수 있습니다.")
        self.engine = AiSettings(self.store, workspace.refresh_input_engine)
        self.engine.engine_changed.connect(workspace.refresh_input_engine)
        self.engine.engine_changed.connect(workspace.ai_settings.refresh_engine)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setWidget(self.engine)
        engine.addWidget(scroll)

        voice = self.page_layout("음성 입력 확인", "설치형에서 한국어 음성을 시험할 수 있습니다.")
        controller = getattr(workspace, "voice", None)
        self.transcript = QLabel()
        if controller:
            voice.addWidget(controller.controls(self.transcript.setText, lambda: self.currentId() == 2, self))
        else:
            voice.addWidget(QLabel("현재 실행 환경에는 음성 헬퍼가 없습니다."))
        voice.addWidget(self.transcript)

        imports = self.page_layout("기존 자료 가져오기", "선택 단계입니다. 가져올 행을 확인한 후 반영합니다.")
        for title, action in (("업무일지 가져오기", workspace.plan_panel._import_mixed),
                              ("표준 업무일지 가져오기", lambda: workspace.plan_panel._import(False)),
                              ("학사일정 가져오기", lambda: workspace.plan_panel._import(True))):
            button = QPushButton(title)
            button.clicked.connect(action)
            imports.addWidget(button)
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
        self.end_time = QLineEdit(self.store.get_setting("work_end", ""))
        self.end_time.setPlaceholderText("HH:MM · 비워 두면 설정 안 함")
        form.addRow("패널 표시", self.placement)
        form.addRow("알림 강도", self.intensity)
        form.addRow("평소 근무 종료 시각", self.end_time)
        self.error = QLabel()
        last.addWidget(self.error)
        step = self.store.get_setting("setup_step", "0")
        self._resume_step = int(step) if step in ("0","1","2","3","4") else 0
        with self.store._write() as db:
            db.execute("""CREATE TABLE IF NOT EXISTS onboarding_state(
                id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL, step INTEGER NOT NULL,
                disposition TEXT NOT NULL, notice_ack_utc TEXT, completed_utc TEXT)""")
            db.execute("INSERT OR IGNORE INTO onboarding_state VALUES(1,1,?,'started',NULL,NULL)",
                       (self._resume_step,))
        self.currentIdChanged.connect(self._remember_step)

    def page_layout(self, title, description):
        page = QWizardPage()
        page.setTitle(title)
        page.setSubTitle(description)
        layout = QVBoxLayout(page)
        self.addPage(page)
        return layout

    def showEvent(self, event):
        super().showEvent(event)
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
                    notice_ack_utc=COALESCE(notice_ack_utc,?) WHERE id=1""",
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
            db.execute("UPDATE onboarding_state SET step=4, disposition='completed', completed_utc=? WHERE id=1",
                       (datetime.now(timezone.utc).isoformat(),))
        self.workspace.refresh()
        if self.workspace.overlay:
            self.workspace.overlay.configure(OverlaySettings.read(self.store))
        return True

    def accept(self):
        if self.finish_setup():
            super().accept()
