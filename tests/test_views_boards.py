"""VW-01/02/07/08/09/10/15: dashboard, board, day list, briefing, panel card (docs/qa/VIEWS-FIXES.md)."""
from views_support import *  # noqa: F401,F403


class DashboardTests(QtBase):
    def test_vw01_summary_counts(self):
        self.store.set_setting("work_end", "18:00")
        for title, due in (("오늘 1", "2026-12-07"), ("오늘 2", "2026-12-07"), ("지남 1", "2026-12-04"),
                           ("지남 2", "2026-12-05"), ("내일", "2026-12-08")):
            self.add(title, due)
        window = self.workspace()
        window.navigate("통합 현황")
        text = plain(window.summary.text())
        self.assertIn("미완료 5 · 마감 초과 2 · 오늘 마감 2", text)
        self.assertNotIn("확인할 항목", text)
        window.search.setText("")
        self.assertEqual(plain(window.summary.accessibleName()), text)

    def test_vw01_zero_counts_are_dimmed(self):
        self.add("내일", "2026-12-08")
        window = self.workspace()
        window.navigate("통합 현황")
        html = window.summary.text()
        self.assertRegex(html, r"<span[^>]*color[^>]*>마감 초과 0</span>")
        self.assertRegex(html, r"<span[^>]*color[^>]*>오늘 마감 0</span>")
        self.assertNotRegex(html, r"<span[^>]*>미완료 1</span>")

    def test_vw02_board_lanes_are_urgency_ordered(self):
        self.store.set_setting("work_end", "18:00")
        ids = {}
        for title, due in (("오늘", "2026-12-07"), ("내일", "2026-12-08"), ("12/9", "2026-12-09"),
                           ("초과 3일", "2026-12-04"), ("먼 미래", "2032-03-10"), ("초과 2020", "2020-01-01"),
                           ("기한 없음", None)):
            ids[title] = self.add(title, due)
        window = self.workspace()
        window.navigate("통합 현황")
        order = [ident for ident, _ in self.lane(window, "할 일")]
        expected = [ids[t] for t in ("초과 2020", "초과 3일", "오늘", "내일", "12/9", "먼 미래", "기한 없음")]
        self.assertEqual(order, expected)

    def test_vw12_far_dates_on_the_board(self):
        self.add("먼 미래", "2032-03-10")
        self.add("한참 전", "2020-01-01")
        window = self.workspace()
        window.navigate("업무 진행판")
        text = " ".join(t for _, t in self.lane(window, "할 일"))
        self.assertNotRegex(text, r"\d{3,}일\s(남음|지남)")
        self.assertIn("2032", text)


class DayListTests(QtBase):
    moment = datetime(2026, 12, 31, 23, 59, 30, tzinfo=KST)

    def test_vw08_day_rows_use_board_wording(self):
        self.store.set_setting("work_end", "18:00")
        timed = self.add("시각 있는 마감", "2026-12-31", "18:00")
        untimed = self.add("시각 없는 마감", "2026-12-31")
        window = self.workspace()
        window.day(date(2026, 12, 31))
        texts = {i.data(Qt.UserRole): self.row_text(i) for i in self.rows(window)}
        self.assertIn("마감 초과", texts[timed])
        self.assertIn("18:00", texts[timed])
        self.assertIn("오늘", texts[timed])
        self.assertIn("마감 초과", texts[untimed])
        self.assertIn("근무 종료 지남", texts[untimed])

    def test_vw15_navigation_empty_day_and_escape(self):
        self.clock = NOW
        self.add("12/9 업무", "2026-12-09")
        window = self.workspace()
        window.day(date(2026, 12, 9))
        self.assertTrue(window.nxt.isVisible() and window.prev.isVisible())
        self.assertEqual(window.nxt.accessibleName(), "다음 날")
        window.nxt.click()
        self.assertEqual(window.selected_day, date(2026, 12, 10))
        self.assertEqual(window.title.text(), "12/10(목) 업무")
        self.assertEqual(window.entries.count(), 0)
        self.assertTrue(window.empty_note.isVisible())
        self.assertEqual(window.empty_note.text(), "이 날 할 일이 없습니다")
        QTest.keyClick(window.entries, Qt.Key.Key_Left, Qt.KeyboardModifier.AltModifier)
        self.app.processEvents()
        self.assertEqual(window.selected_day, date(2026, 12, 9))
        self.assertFalse(window.empty_note.isVisible())
        QTest.keyClick(window.entries, Qt.Key.Key_Right, Qt.KeyboardModifier.AltModifier)
        self.assertEqual(window.selected_day, date(2026, 12, 10))
        QTest.keyClick(window.entries, Qt.Key.Key_Escape)
        self.app.processEvents()
        self.assertEqual(window.section, "달력")


class BriefingTests(QtBase):
    def test_vw09_vw10_groups(self):
        from schedule_helper.task_recommendations import adopt_schedule
        self.store.set_setting("work_end", "18:00")
        over = self.add("지난 마감", "2026-12-04")
        timed_over = self.add("시각 지난 마감", "2026-12-07", "09:00")
        today = self.add("오늘 마감", "2026-12-07")
        waiting = self.add("재확인 대기", "2026-12-20")
        self.plan.set_waiting(waiting, date(2026, 12, 7), recheck_time="10:00")
        week = self.add("이번 주 마감", "2026-12-10")
        later = self.add("먼 마감", "2026-12-28")
        period = self.add("기간 업무", None)
        with self.store._write() as db:
            adopt_schedule(db, period, None, {"schedule": {"period_start": "2026-12-08", "period_end": "2026-12-12",
                                                           "period_evidence": "x"}}, None)
        self.plan.import_annual("종강\t2026-12-07", academic=True)
        window = self.workspace()
        window.navigate("브리핑")
        items = self.rows(window)
        sections = ("마감 초과", "오늘 할 일", "확인함", "이번 주")  # the 브리핑 order (summary line first)
        headings = [i.text() for i in items if i.data(Qt.UserRole) is None and i.text().startswith(sections)
                    and " · " not in i.text()]  # not the summary line
        self.assertEqual([next(o for o in sections if h.startswith(o)) for h in headings], list(sections))
        group, seen = None, {}
        for item in items:
            if item.data(Qt.UserRole) is None:
                group = item.text() if item.text().startswith(sections) and " · " not in item.text() else group
            else:
                seen[item.data(Qt.UserRole)] = (group, self.row_text(item))
        self.assertTrue(seen[over][0].startswith("마감 초과"))
        self.assertTrue(seen[timed_over][0].startswith("마감 초과"))
        self.assertIn("마감 초과", seen[timed_over][1])
        self.assertIn("09:00", seen[timed_over][1])
        self.assertTrue(seen[today][0].startswith("오늘 할 일"))
        self.assertTrue(seen[waiting][0].startswith("오늘 할 일"))
        self.assertIn("재확인 10:00", seen[waiting][1])
        self.assertTrue(seen[week][0].startswith("이번 주"))
        self.assertTrue(seen[period][0].startswith("이번 주"))
        self.assertIn("기간", seen[period][1])
        self.assertNotIn("기한 미정", seen[period][1])
        self.assertTrue(any("종강" in self.row_text(i) for i in items if i.data(Qt.UserRole) is not None))

    def test_vw09_briefing_uses_the_board_overdue_rule(self):
        self.clock = datetime(2026, 12, 31, 23, 59, 30, tzinfo=KST)
        self.store.set_setting("work_end", "18:00")
        ident = self.add("저녁 마감", "2026-12-31", "18:00")
        window = self.workspace()
        window.navigate("업무 진행판")
        self.assertIn("마감 초과", dict(self.lane(window, "할 일"))[ident])
        window.navigate("브리핑")
        text = {i.data(Qt.UserRole): self.row_text(i) for i in self.rows(window)}[ident]
        self.assertIn("마감 초과", text)

    def test_vw15_empty_briefing_is_explained(self):
        window = self.workspace()
        window.navigate("브리핑")
        self.assertTrue(window.empty_note.isVisible())


class PanelCardTests(QtBase):
    def test_vw07_panel_date_line_is_not_split_at_the_separator(self):
        from schedule_helper.qt_overlay import OverlayController
        self.store.set_setting("work_end", "18:00")
        self.add("교육청 제출 보고서 작성", "2026-12-08")
        self.add("시각 있는 마감", "2026-12-07", "15:30")
        self.add("지난 마감 업무입니다", "2026-12-04")
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store)
        self.addCleanup(overlay.close)
        overlay.today_source = lambda: date(2026, 12, 7)
        overlay.update(decorate_tasks(self.store.tasks(), read_workday_calendar(self.store), self.clock))
        overlay.show()
        self.app.processEvents()
        metas = [lab for lab in overlay.body.findChildren(QLabel) if lab.objectName() == "taskMeta"]
        self.assertEqual(len(metas), 3)
        for label in metas:
            card = label.parentWidget()
            while card is not None and card.objectName() != "taskCard":
                card = card.parentWidget()
            self.assertGreaterEqual(label.width(), card.width() * 0.7, label.text())
            for width in range(60, 300, 7):
                layout = QTextLayout(label.text(), label.font())
                layout.beginLayout()
                starts = []
                while (line := layout.createLine()).isValid():
                    line.setLineWidth(width)
                    starts.append(label.text()[line.textStart():line.textStart() + line.textLength()].lstrip())
                layout.endLayout()
                for text in starts:
                    self.assertFalse(text.startswith("·"), (width, starts))
        reasons = [lab for lab in overlay.body.findChildren(QLabel) if lab.objectName() == "workflowStatus"]
        self.assertTrue(reasons)

    def test_vw07_board_tooltip_lists_every_part_on_its_own_line(self):
        self.store.set_setting("work_end", "18:00")
        ident = self.add("지난 마감 업무입니다", "2026-12-04")
        window = self.workspace()
        window.navigate("업무 진행판")
        rows = window._dashboard_board_rows["할 일"]
        tip = rows.item(0).toolTip()
        self.assertIn("근무 종료 지남", tip)
        self.assertIn("<br>", tip)
        self.assertEqual(rows.item(0).data(Qt.UserRole), ident)
        self.assertGreaterEqual(tip.count("<br>"), 6)
