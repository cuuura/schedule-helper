"""P4 of docs/design/ACADEMIC-EVENTS.md: Settings > 학사 일정 and the always-on panel's one line (AE-60..AE-68).
"""
from academic_support import *  # noqa: F401,F403
from academic_support import Base, event, TODAY, S1, YES, WINTER, MIDTERM, CLOSURE, ENROLL


# ------------------------------------------------------------------------------------------------------------- P4
class SettingsTests(Base):
    def test_ae60_display_choices_round_trip_and_defaults_are_not_stored(self):
        base = cal.display_settings(None)
        self.assertIsNone(self.store.get_setting(cal.DISPLAY_KEY))
        changed = cal.display_settings(None)
        changed["colors"]["행사"] = "#112233"
        changed["surfaces"]["panel"] = ["행사", "기타"]
        changed["surfaces"]["briefing"] = []
        changed["panel_mode"] = "soon"
        cal.save_display_settings(self.store, changed)
        read = cal.display_settings(self.store)
        self.assertEqual((read["colors"]["행사"], read["surfaces"]["panel"], read["surfaces"]["briefing"], read["panel_mode"]),
                         ("#112233", ["행사", "기타"], [], "soon"))
        self.assertEqual(read["surfaces"]["calendar"], base["surfaces"]["calendar"])
        cal.save_display_settings(self.store, base)
        self.assertIsNone(self.store.get_setting(cal.DISPLAY_KEY))

    def test_ae61_panel_line_text_for_each_mode(self):
        winter = event(1, "동기방학", "2026-12-21", "2027-02-28")
        fair = event(2, "겨울 특강", "2026-12-01", "2026-12-31", "행사")
        exam = event(3, "기말고사", "2026-12-14", "2026-12-18", "성적·시험")
        one = event(4, "개강", "2026-12-07", None)
        self.assertEqual(cal.panel_line([winter, exam], TODAY)[0], "")  # nothing in progress today
        text, lines = cal.panel_line([winter, fair], TODAY)
        self.assertEqual(text, "오늘: 겨울 특강 (12/1~12/31)")
        self.assertEqual(lines, ["행사 · 겨울 특강 · 진행 중 · 24일 남음"])
        text, _ = cal.panel_line([winter, fair, one], TODAY)
        self.assertEqual(text, "오늘: 겨울 특강 (12/1~12/31) 외 1건")  # the earliest start first
        self.assertEqual(cal.panel_line([one], TODAY)[0], "오늘: 개강 (12/7)")
        self.assertEqual(cal.panel_line([winter, exam], TODAY, "soon")[0], "7일 안 시작 1건")
        self.assertEqual(cal.panel_line([fair, exam], TODAY, "soon")[0], "오늘: 겨울 특강 (12/1~12/31) · 7일 안 시작 1건")
        self.assertEqual(cal.panel_line([fair], TODAY, "off"), ("", []))

    def test_ae62_settings_page_saves_colours_places_and_the_panel_mode_and_each_change_can_be_undone(self):
        self.seed()
        window = self.workspace()
        window.show_settings_category("academic")
        page = window.academic_settings
        self.assertEqual(window.settings_category(), "academic")
        self.assertEqual(window.settings_bar.buttons["academic"].text(), "학사 일정")
        self.assertEqual(len(page.colors), 6)
        # a colour
        with mock.patch.object(qt_academic.QColorDialog, "getColor", lambda *a, **k: QColor("#336699")):
            page.colors["행사"].click()
        self.assertEqual(cal.display_settings(self.store)["colors"]["행사"], "#336699")
        self.assertEqual(page.colors["행사"].text(), "#336699")
        # where an event shows: the calendar stops drawing 수강·등록
        self.assertTrue(page.surface_boxes["수강·등록", "calendar"].isChecked())
        page.surface_boxes["수강·등록", "calendar"].setChecked(False)
        self.assertNotIn("수강·등록", cal.display_settings(self.store)["surfaces"]["calendar"])
        self.assertIn("수강·등록", cal.display_settings(self.store)["surfaces"]["dashboard"])
        # the panel mode
        page.panel_mode.setCurrentIndex(page.panel_mode.findData("soon"))
        self.assertEqual(cal.display_settings(self.store)["panel_mode"], "soon")
        self.assertEqual(window.settings_bar.buttons["academic"].status_label.text(), "패널 줄 오늘 진행 중 + 7일 안 시작")
        # undo from the footer: the last change of the category
        footer = window.settings_pages["academic"].footer
        self.assertTrue(footer.undo_button.isEnabled())
        footer.undo_button.click()
        self.assertEqual(cal.display_settings(self.store)["panel_mode"], "today")
        self.assertEqual(page.panel_mode.currentData(), "today")
        # the reset button restores every default
        window.settings_pages["academic"].footer.reset_button.click()
        self.assertIsNone(self.store.get_setting(cal.DISPLAY_KEY))
        self.assertEqual(page.colors["행사"].text(), cal.KIND_COLORS["행사"].upper() if hasattr(cal, "KIND_COLORS") else "#2F7F8F")

    def test_ae63_the_import_default_for_public_holidays_is_a_setting(self):
        window = self.workspace()
        window.show_settings_category("academic")
        page = window.academic_settings
        self.assertTrue(page.skip_holidays.isChecked())
        page.skip_holidays.setChecked(False)
        self.assertEqual(self.store.get_setting(qt_academic.SKIP_HOLIDAYS_KEY), "0")
        page.skip_holidays.setChecked(True)
        self.assertIsNone(self.store.get_setting(qt_academic.SKIP_HOLIDAYS_KEY))

    def test_ae64_hiding_a_kind_from_the_calendar_hides_its_band_and_the_chips(self):
        self.seed()
        window = self.workspace()
        window.navigate("달력")
        cells = self.cells(window)
        self.assertTrue(any(cell.bands for cell in cells.values()))
        display = cal.display_settings(self.store)
        display["surfaces"]["calendar"] = [kind for kind in display["surfaces"]["calendar"] if kind != "학기·방학"]
        cal.save_display_settings(self.store, display)
        window.refresh()
        self.assertFalse(any(band.kind == "학기·방학" for cell in self.cells(window).values() for band in cell.bands))


class PanelLineTests(Base):
    def setUp(self):
        super().setUp()
        self.window = self.workspace()
        with mock.patch("schedule_helper.qt_overlay._WindowsInput", return_value=None):
            self.overlay = OverlayController(self.window.open_dashboard, self.window.open_input, self.window.complete,
                                             settings=self.store, screens=lambda: [S1], open_academic=self.window.show_academic_today)
        self.addCleanup(self.overlay.close)
        self.window.attach_overlay(self.overlay)
        self.overlay.show()

    def test_ae65_the_line_shows_what_is_in_progress_today_and_leaves_the_task_numbers_alone(self):
        self.store.add_manual("보고서 제출", "2026-12-30")
        self.window.refresh()
        before = self.overlay._count.text()
        self.assertEqual(self.overlay.academic_text(), "")
        self.assertTrue(self.overlay._academic_line.isHidden())  # no height when nothing applies
        self.seed(dict(WINTER, start="2026-12-01"), dict(ENROLL, start="2026-12-07", end="2026-12-09"), CLOSURE)
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "오늘: 동기방학 (12/1~2/28) 외 1건")
        self.assertFalse(self.overlay._academic_line.isHidden())
        self.assertIn("수강·등록 · 수강신청 · 오늘 시작", self.overlay._academic_line.toolTip())
        self.assertEqual(self.overlay._count.text(), before)  # 미완료 and the cards do not change
        self.assertEqual(len(self.overlay._cards_by_id), 1)

    def test_ae66_modes_and_kinds_in_the_settings_decide_the_line(self):
        self.seed(dict(WINTER, start="2026-12-01"), dict(MIDTERM, start="2026-12-09", end="2026-12-10"))
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "오늘: 동기방학 (12/1~2/28)")
        display = cal.display_settings(self.store)
        display["panel_mode"] = "soon"
        cal.save_display_settings(self.store, display)
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "오늘: 동기방학 (12/1~2/28) · 7일 안 시작 1건")
        display["surfaces"]["panel"] = ["성적·시험"]  # 학기·방학 is no longer a panel kind
        cal.save_display_settings(self.store, display)
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "7일 안 시작 1건")
        display["panel_mode"] = "off"
        cal.save_display_settings(self.store, display)
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "")

    def test_ae67_the_line_follows_the_date_and_is_clickable_only_while_the_panel_takes_input(self):
        self.seed(dict(WINTER, start="2026-12-01"))
        self.window.refresh()
        line = self.overlay._academic_line
        self.assertFalse(line.isEnabled())  # passive (click-through) panel, like the footer buttons
        self.overlay._set_input(True)
        self.assertTrue(line.isEnabled())
        self.overlay._set_input(False)
        self.assertFalse(line.isEnabled())
        self.clock = datetime(2027, 3, 1, 10, 0, tzinfo=KST)  # noqa: F405
        self.window.refresh()
        self.assertEqual(self.overlay.academic_text(), "")  # the winter break is over

    def test_ae68_a_click_opens_the_tab_filtered_to_today(self):
        self.seed(dict(WINTER, start="2026-12-01"), dict(MIDTERM, start="2026-12-09", end="2026-12-10"))
        self.window.refresh()
        self.overlay._set_input(True)
        with mock.patch.object(self.window, "open_dashboard") as shown:
            self.overlay._academic_line.click()
        shown.assert_called_once()
        self.assertEqual(self.window.section, "학사 일정")
        panel = self.window.academic_panel
        self.assertEqual(self.titles(panel), ["동기방학"])
        self.assertEqual(panel.day_filter, TODAY)
        self.assertTrue(panel.day_chip.isVisible())
        panel.day_chip.click()
        self.assertEqual(sorted(self.titles(panel)), ["동기방학", "중간고사"])
