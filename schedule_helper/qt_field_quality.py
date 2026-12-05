"""Compare labeled field documents with previously recorded responses on this PC."""
from __future__ import annotations

from pathlib import Path
import re
from threading import Event, Thread

from PySide6.QtCore import Qt, Signal, Slot
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QFormLayout, QHBoxLayout, QLabel, QPlainTextEdit,
    QProgressBar, QPushButton, QVBoxLayout,
)

_ENGINE_NAMES = {"claude-code": "Claude Code", "codex": "Codex"}
_VERSION = re.compile(r"[0-9]{1,6}\.[0-9]{1,6}\.[0-9]{1,6}(?:-(?:alpha|beta|rc)\.?[0-9]{1,6})?")
_COUNTERS = {
    "coverage": "notices recorded valid invalid missing no_response",
    "outcomes": "expected_tasks expected_reference_only expected_unreadable correct missing fabricated",
    "items": "expected predicted matched missing fabricated",
    "deadlines": "expected expected_with_clock predicted date_correct exact_correct missing wrong_date wrong_detail false_claims false_on_unreadable",
}
_IDENTITY_FIELDS = {"number": "문서번호", "sender": "발신처", "issued": "시행일"}


def _counts(mapping, keys):
    return {key: value for key in keys.split() if type(value := mapping.get(key)) is int and value >= 0}


def _aggregate(report):
    """Keep local paths, annotations, IDs and response bodies out of display/export."""
    provenance = "caller_attested_real_redacted"
    if (report.get("schema_version") != 1 or report.get("provenance") != provenance
            or report.get("field_measurement") not in {"minimum_met", "insufficient_recorded_responses"}):
        raise ValueError("Unsupported aggregate report")
    cleaned = {
        "schema_version": 1, "provenance": provenance, "field_measurement": report["field_measurement"],
        **_counts(report, "minimum_notices notices_total"), "groups": [],
    }
    if not {"minimum_notices", "notices_total"} <= cleaned.keys():
        raise ValueError("Missing aggregate totals")
    for group in report["groups"]:
        engine, version = group.get("engine"), group.get("version")
        if engine not in _ENGINE_NAMES or not isinstance(version, str) or not _VERSION.fullmatch(version):
            raise ValueError("Unsupported engine metadata")
        totals = {name: _counts(group.get(name, {}), keys) for name, keys in _COUNTERS.items()}
        identity = group.get("identity", {})
        totals["identity"] = {
            **_counts(identity, "expected_documents complete_correct unexpected_documents"),
            **{name: _counts(identity.get(name, {}), "expected predicted correct missing wrong fabricated")
               for name in _IDENTITY_FIELDS},
        }
        cleaned["groups"].append({
            "engine": engine, "version": version, "meets_minimum": group.get("meets_minimum") is True,
            **totals,
        })
    return cleaned


def _summary(report):
    minimum, total = report["minimum_notices"], report["notices_total"]
    lines = [f"비식별 공문 {total}건 · 현장 검증에 필요한 기록 응답 {minimum}건 이상",
             "기록 응답 수 충족" if report["field_measurement"] == "minimum_met" else "기록 응답 수 부족 · 기준 미충족"]
    for group in report["groups"]:
        lines.extend(("", f"{_ENGINE_NAMES[group['engine']]} {group['version']} · "
                     f"{'표본 수 충족' if group['meets_minimum'] else '표본 수 부족'}"))
        coverage, outcomes, items, deadlines, identity = (
            group[name] for name in ("coverage", "outcomes", "items", "deadlines", "identity")
        )
        lines.append(f"기록 {coverage.get('recorded', 0)}/{coverage.get('notices', total)}건 · "
                     f"유효 {coverage.get('valid', 0)} · 형식 오류 {coverage.get('invalid', 0)} · "
                     f"미기록 {coverage.get('missing', 0)} · 응답 없음 {coverage.get('no_response', 0)}")
        lines.append(f"업무·참고·판독 불가 구분 일치 {outcomes.get('correct', 0)}/{coverage.get('notices', total)}건")
        lines.append(f"추출 업무 일치 {items.get('matched', 0)}/{items.get('expected', 0)}건 · "
                     f"누락 {items.get('missing', 0)} · 근거 없는 제안 {items.get('fabricated', 0)}")
        lines.append(f"마감일 일치 {deadlines.get('date_correct', 0)}/{deadlines.get('expected', 0)}건 · "
                     f"날짜·시각·판독 상태 일치 {deadlines.get('exact_correct', 0)}/{deadlines.get('expected', 0)}건 "
                     f"(시각 포함 정답 {deadlines.get('expected_with_clock', 0)}건)")
        lines.append(f"허위 날짜 {deadlines.get('false_claims', 0)}건 · "
                     f"판독 불가 자료의 허위 날짜 {deadlines.get('false_on_unreadable', 0)}건")
        for key, label in _IDENTITY_FIELDS.items():
            current = identity[key]
            lines.append(f"{label} 일치 {current.get('correct', 0)}/{current.get('expected', 0)}건")
    return "\n".join(lines)


def _label(text):
    label = QLabel(text)
    label.setTextFormat(Qt.TextFormat.PlainText)
    label.setWordWrap(True)
    return label


class FieldQualityDialog(QDialog):
    _progress = Signal(int, int)
    _completed = Signal(str, object)

    def __init__(self, parent=None, *, scorer=None, writer=None):
        super().__init__(parent)
        self.setWindowTitle("현장 공문 오프라인 비교")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.resize(640, 475)
        self._scorer = scorer
        self._writer = writer
        self._inputs = {}
        self._report = None
        self._cancel = None
        self._close_pending = False

        layout = QVBoxLayout(self)
        layout.setContentsMargins(22, 20, 22, 20)
        layout.setSpacing(12)
        heading = _label("현장 공문 오프라인 비교")
        heading.setObjectName("heading")
        layout.addWidget(heading)
        layout.addWidget(_label("비식별 공문 정답과 같은 자료에서 기록한 AI 응답을 비교합니다. "
                                "이 PC에서 파일을 읽고 집계하며, 저장할 때는 건수와 엔진 정보만 내보냅니다."))
        form = QFormLayout()
        self._pickers = {}
        for key, purpose in (("annotations", "비식별 공문 정답"), ("receipts", "기록된 AI 응답")):
            row = QHBoxLayout()
            selected = _label("선택한 파일 없음")
            selected.setAccessibleName(purpose + " 파일")
            select = QPushButton("파일 선택…")
            select.setAccessibleName(purpose + " JSON 선택")
            select.clicked.connect(lambda _checked=False, key=key, purpose=purpose: self._choose(key, purpose))
            row.addWidget(selected, 1)
            row.addWidget(select)
            form.addRow(purpose, row)
            self._pickers[key] = (selected, select)
        layout.addLayout(form)
        self.status = _label("비식별 정답 JSON과 기록 응답 JSON을 선택하세요.")
        self.status.setAccessibleName("오프라인 비교 상태")
        layout.addWidget(self.status)
        self.progress = QProgressBar()
        self.progress.setAccessibleName("오프라인 비교 진행률")
        self.progress.hide()
        layout.addWidget(self.progress)
        self.summary = QPlainTextEdit()
        self.summary.setReadOnly(True)
        self.summary.setAccessibleName("현장 자료 비교 집계")
        layout.addWidget(self.summary, 1)
        actions = QHBoxLayout()
        actions.addStretch()
        self.compare = QPushButton("비교 시작")
        self.compare.setProperty("primary", True)
        self.compare.setEnabled(False)
        self.compare.clicked.connect(self.start)
        self.save = QPushButton("집계 저장…")
        self.save.setEnabled(False)
        self.save.clicked.connect(self.save_report)
        self.stop = QPushButton("비교 중단")
        self.stop.hide()
        self.stop.clicked.connect(self.cancel)
        close = QPushButton("닫기")
        close.clicked.connect(self.reject)
        for action in (self.stop, self.save, close, self.compare):
            actions.addWidget(action)
        layout.addLayout(actions)
        self._progress.connect(self._show_progress, Qt.ConnectionType.QueuedConnection)
        self._completed.connect(self._show_result, Qt.ConnectionType.QueuedConnection)

    def _choose(self, key, purpose):
        path, _ = QFileDialog.getOpenFileName(self, purpose + " 선택", "", "JSON (*.json)")
        if not path:
            return
        self._inputs[key] = Path(path)
        self._pickers[key][0].setText(Path(path).name)
        self._report = None
        self.save.setEnabled(False)
        self.summary.clear()
        ready = len(self._inputs) == 2
        self.compare.setEnabled(ready)
        self.status.setText("두 파일이 선택됐습니다. 비교 시작을 누르세요." if ready else "나머지 JSON 파일을 선택하세요.")

    def start(self):
        if self._cancel is not None or len(self._inputs) != 2:
            return
        annotations, receipts = (self._inputs[key] for key in ("annotations", "receipts"))
        event = self._cancel = Event()
        self._report = None
        self.summary.clear()
        self.compare.setEnabled(False)
        self.save.setEnabled(False)
        for _, select in self._pickers.values():
            select.setEnabled(False)
        self.stop.setEnabled(True)
        self.stop.show()
        self.progress.setRange(0, 0)
        self.progress.show()
        self.status.setText("선택한 파일을 읽고 오프라인에서 비교합니다.")

        def run():
            status, report = "complete", None
            try:
                scorer = self._scorer
                if scorer is None:
                    from .field_quality import score_files

                    scorer = score_files
                result = scorer(annotations, receipts, cancel=event, progress=self._progress.emit)
                report = _aggregate(result)
            except InterruptedError:
                status = "cancelled"
            except (ValueError, UnicodeError):
                status = "invalid"
            except OSError:
                status = "unreadable"
            except (AttributeError, KeyError, TypeError, RuntimeError, ImportError):
                status = "failed"
            try:
                self._completed.emit("cancelled" if event.is_set() else status, report)
            except RuntimeError:
                return

        Thread(target=run, daemon=True).start()

    @Slot(int, int)
    def _show_progress(self, done, total):
        if self._cancel is not None and not self._cancel.is_set() and total > 0:
            self.progress.setRange(0, total)
            self.progress.setValue(done)
            self.status.setText(f"오프라인 비교 중 · {done}/{total}건")

    @Slot(str, object)
    def _show_result(self, status, report):
        self._cancel = None
        if self._close_pending:
            super().reject()
            return
        self.progress.hide()
        self.stop.hide()
        self.compare.setEnabled(True)
        for _, select in self._pickers.values():
            select.setEnabled(True)
        if status != "complete":
            self.status.setText({
                "cancelled": "오프라인 비교를 중단했습니다.",
                "invalid": "정답과 응답 JSON의 형식, 표본 식별자와 응답 묶음을 확인하세요.",
                "unreadable": "선택한 파일을 읽을 수 없습니다.",
                "failed": "오프라인 비교를 완료하지 못했습니다.",
            }[status])
            return
        self._report = report
        self.summary.setPlainText(_summary(report))
        self.status.setText(f"오프라인 비교 완료 · 공문 {report['notices_total']}건")
        self.save.setEnabled(True)

    def cancel(self):
        if self._cancel is not None:
            self._cancel.set()
            self.stop.setEnabled(False)
            self.status.setText("비교를 중단하고 있습니다.")

    def reject(self):
        if self._cancel is not None:
            self._close_pending = True
            self.cancel()
            return
        super().reject()

    def closeEvent(self, event):
        if self._cancel is not None:
            event.ignore()
            self.reject()
            return
        super().closeEvent(event)

    def save_report(self):
        if self._report is None:
            return
        path, _ = QFileDialog.getSaveFileName(self, "비교 집계 저장", "field-quality-report.json", "JSON (*.json)",
                                             options=QFileDialog.Option.DontConfirmOverwrite)
        if not path:
            return
        try:
            writer = self._writer
            if writer is None:
                from .field_quality import write_report

                writer = write_report
            writer(self._report, Path(path))
        except FileExistsError:
            self.status.setText("이미 있는 파일입니다. 새 파일 이름을 선택하세요.")
        except (OSError, ValueError, ImportError):
            self.status.setText("비교 집계를 저장하지 못했습니다.")
        else:
            self.status.setText("비교 집계를 저장했습니다.")
