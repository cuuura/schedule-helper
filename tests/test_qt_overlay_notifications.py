import os
import unittest
from datetime import date, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import mock
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtWidgets import QApplication, QCheckBox, QFrame, QLabel, QPushButton, QStyle, QStyleOptionButton
except ModuleNotFoundError:
    QApplication = None
else:
    from schedule_helper.desktop_store import DesktopStore
    from schedule_helper.desktop_timing import KST, ReminderRuntime, _stamp
    from schedule_helper.planning import PlanningStore
    from schedule_helper.qt_overlay import OverlayController, _PANEL_WIDTH


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class OverlayNotificationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def assert_floating_geometry(self, overlay):
        expected_width = min(_PANEL_WIDTH, overlay.header.screen().availableGeometry().width())
        header, body = (part.frameGeometry() for part in (overlay.header, overlay.body))
        for part in (overlay.header, overlay.body):
            self.assertEqual((part.minimumWidth(), part.maximumWidth()), (expected_width, expected_width))
            self.assertLessEqual(abs(part.width() - expected_width), 1)
        # Different Windows/DPI plugins can round individually exported frame edges by one logical pixel.
        self.assertLessEqual(abs(header.left() - body.left()), 1)
        self.assertLessEqual(abs(header.right() - body.right()), 1)
        self.assertLessEqual(abs(header.bottom() + 1 - body.top()), 1)

        heading = overlay._heading
        style_option = QStyleOptionButton()
        heading.initStyleOption(style_option)
        content = heading.style().subElementRect(QStyle.SubElement.SE_PushButtonContents, style_option, heading)
        self.assertGreaterEqual(content.width(), heading.fontMetrics().horizontalAdvance(heading.text()))
        dashboard = overlay.header.findChild(QPushButton, "dashboard")
        self.assertEqual(dashboard.accessibleName(), "패널 메뉴")  # ≡ opens the menu that holds 대시보드 열기
        self.assertTrue(overlay.header.rect().contains(dashboard.geometry()))

    def test_alert_can_mute_only_its_task_without_completing_it(self):
        with TemporaryDirectory() as folder, DesktopStore(Path(folder)/"mute.db") as store:
            ident = store.add_manual("회신 확인")
            overlay = OverlayController(lambda: None, lambda: None, lambda _: self.fail("unexpected completion"), settings=store)
            try:
                overlay.show_reminder("회신 확인", mode="persistent", task_id=ident)
                next(b for b in overlay._alert.findChildren(QPushButton) if b.property("role") == "mute").click()
                self.assertEqual(store.get_setting(f"notification_task:{ident}"), "0")
                self.assertEqual(store.tasks()[0]["status"], "할 일")
            finally:
                overlay.close()

    def test_estimate_and_low_importance_are_visible_without_an_actual_deadline(self):
        clock = mock.patch("schedule_helper.display_text._override", lambda: date(2026, 12, 6))
        clock.start()
        self.addCleanup(clock.stop)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update([dict(id=7, title="회신 자료", estimated_due="2030-04-03", importance=3, status="할 일",
                             recommended_finish="2030-04-02", period_start="2030-04-01", period_end="2030-04-03")])
        labels = [label.text() for label in overlay.body.findChildren(QLabel)]
        self.assertIn("추정 기한 · 2030/4/3(수)", labels)
        self.assertIn("권장 완료 · 2030/4/2(화)", labels)
        self.assertIn("기간 · 2030/4/1(월) ~ 2030/4/3(수)", labels)
        self.assertIn("낮음", labels)
        self.assertNotIn("마감 2030-04-03", labels)

    def test_hover_transparency_updates_live_and_survives_restart(self):
        from PySide6.QtWidgets import QSpinBox
        from schedule_helper.overlay_placement import OverlaySettings
        from schedule_helper.qt_preferences import PreferencesPanel
        with TemporaryDirectory() as folder:
            database = Path(folder) / "settings.sqlite3"
            with DesktopStore(database) as store:
                overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=store)
                panel = PreferencesPanel(store, lambda: None, overlay=lambda: overlay, ordinary_workspace=False)
                try:
                    field = next(spin for spin in panel.findChildren(QSpinBox)
                                 if spin.accessibleName() == "마우스를 올렸을 때 보이는 정도")
                    self.assertEqual(field.value(), 15)
                    overlay._hovered = True
                    field.setValue(40)
                    field.editingFinished.emit()
                    self.assertAlmostEqual(overlay.body.windowOpacity(), 0.4, delta=0.01)
                    overlay._set_input(True)
                    self.assertGreater(overlay.body.windowOpacity(), 0.98)
                finally:
                    panel.close()
                    overlay.close()
            with DesktopStore(database) as reopened:
                self.assertEqual(OverlaySettings.read(reopened).hover_transparency, 60)

    def test_urgent_outline_clears_without_replacing_actual_due_and_preparation_labels(self):
        clock = mock.patch("schedule_helper.display_text._override", lambda: date(2026, 12, 6))
        clock.start()
        self.addCleanup(clock.stop)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
        self.addCleanup(overlay.close)
        task = {"id": 1, "title": "확인서 제출", "due": "2026-12-09T18:00", "status": "1시간 이내",
                "recommended_start": "2026-12-07", "urgent_alert": True}

        overlay.update([task])
        self.assertTrue(overlay.header.property("urgent"))
        self.assertTrue(overlay.body.property("urgent"))
        self.assertEqual(overlay._count.text(), "미완료 1 · 임박 1")
        meta = overlay.body.findChild(QLabel, "taskMeta")
        prep = overlay.body.findChild(QLabel, "recommendedStart")
        self.assertEqual(meta.text().replace(chr(160), " "), "마감 12/9(수) 18:00 · 3일 남음")
        self.assertEqual(prep.text(), "권장 착수 · 12/7(월) · 내일")

        task["urgent_alert"] = False
        overlay.update([task])
        self.assertFalse(overlay.header.property("urgent"))
        self.assertFalse(overlay.body.property("urgent"))
        self.assertEqual(overlay._count.text(), "미완료 1")

    def test_editing_keeps_actions_at_natural_height_inside_scrollable_card_list(self):
        with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None,
                                        open_task=lambda _: None, wait_task=lambda _: None)
        self.addCleanup(overlay.close)
        overlay.update([{"id": index, "title": f"확인서 제출 {index}", "due": "2026-12-09T18:00", "status": "24시간 이내"}
                        for index in range(5)])
        overlay.show()
        self.app.processEvents()
        self.assert_floating_geometry(overlay)
        overlay._toggle_edit()
        self.app.processEvents()
        self.assert_floating_geometry(overlay)
        self.assertTrue(overlay.header.property("editing"))
        self.assertGreater(overlay._cards.height(), overlay.body.height() - 80)
        for card in overlay._cards.findChildren(QFrame, "taskCard"):
            if card.isVisible():
                self.assertGreaterEqual(card.height(), card.minimumSizeHint().height())
                self.assertEqual(len(card.findChildren(QPushButton)), 2)  # 대기, 상세
                self.assertEqual(len(card.findChildren(QCheckBox)), 1)  # the completion box

    def test_persistent_card_exposes_deadline_and_detail_at_fixed_width(self):
        opened = []
        with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            overlay = OverlayController(lambda: None, lambda: None, lambda _: None, open_task=opened.append)
        self.addCleanup(overlay.close)
        self.assertTrue(overlay.show_reminder("확인서 제출", "마감 10분 전\n기한 2026-12-09 18:00\n제출 서류를 확인해 주세요.",
                                              mode="persistent", task_id=7, snooze=lambda: None))
        alert = overlay._alert
        self.assertEqual(alert.width(), 352)
        self.assertEqual(alert.findChild(QLabel, "alertBand").text(), "마감 10분 전")
        self.assertEqual(alert.findChild(QLabel, "alertDeadline").text(), "기한 2026-12-09 18:00")
        next(button for button in alert.findChildren(QPushButton) if button.text() == "상세").click()
        self.assertEqual(opened, [7])

    def test_retired_persistent_card_immediately_releases_next_queued_alert(self):
        def silence(store, task):
            store.set_setting(f"notification_task:{task}", "0")

        retirements = {
            "completed": lambda store, task: store.set_status(task, "끝남"),
            "archived": lambda store, task: PlanningStore(store).archive_task(task),
            "quiet preset": silence,
        }
        for reason, retire in retirements.items():
            with self.subTest(reason=reason), TemporaryDirectory() as directory, DesktopStore(Path(directory) / "alert.db") as store:
                store.set_setting("notification_mode", "3")
                start = now = datetime(2027, 2, 8, 9, tzinfo=KST)
                first = store.add_manual("먼저 울린 업무")
                second = store.add_manual("다음 알림 업무")
                for offset, task in enumerate((first, second), start=1):
                    store._connection.execute("UPDATE tasks SET created_at=?,reminder_at=? WHERE id=?",
                                              (_stamp(start), _stamp(start + timedelta(minutes=offset)), task))
                with patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
                    overlay = OverlayController(lambda: None, lambda: None, lambda _: None)
                try:
                    runtime = ReminderRuntime(store, overlay, clock=lambda: now)
                    runtime.refresh(store.tasks())
                    now += timedelta(minutes=1)
                    runtime.refresh(store.tasks())
                    previous = overlay._alert
                    self.assertEqual(previous.findChild(QLabel, "alertTitle").text(), "먼저 울린 업무")
                    now += timedelta(minutes=1)
                    runtime.refresh(store.tasks())
                    self.assertIs(overlay._alert, previous)
                    retire(store, first)
                    runtime.refresh(store.tasks())
                    self.assertFalse(previous.isVisible())
                    self.assertTrue(overlay._alert.isVisible())
                    self.assertEqual(overlay._alert.findChild(QLabel, "alertTitle").text(), "다음 알림 업무")
                    journal = store._connection.execute("SELECT task_id,state FROM notification_dispatch ORDER BY id")
                    self.assertEqual([tuple(row) for row in journal], [(first, "delivered"), (second, "delivered")])
                finally:
                    overlay.close()
