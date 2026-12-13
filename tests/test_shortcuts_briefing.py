"""Shortcut registry + 설정 › 일반 › 단축키 card, and the reordered 브리핑 (review bundle D: 17-2 and 18)."""
import unittest
from datetime import date

from schedule_helper import shortcuts
from schedule_helper.briefing import briefing_plan, summary_text

from views_support import *  # noqa: F401,F403
from test_settings_apply import AppliedSettingsBase, QKeySequence, QKeySequenceEdit, QPushButton, QLabel, SettingsChangeLog  # noqa: F401


class RegistryTests(unittest.TestCase):
    def keys(self):
        return {item.id: shortcuts.normalize(item.default) for item in shortcuts.ENTRIES}

    def test_ids_are_unique_and_every_default_is_valid(self):
        self.assertEqual(len({item.id for item in shortcuts.ENTRIES}), len(shortcuts.ENTRIES))
        for item in shortcuts.CONFIGURABLE:
            if not item.storage:
                self.assertIsNone(shortcuts.window_key_problem(item.default), item.id)
        self.assertEqual(shortcuts.normalize("control+left"), "Ctrl+Left")
        self.assertEqual(shortcuts.display("Alt+Left"), "Alt+←")

    def test_a_key_in_use_is_refused_with_the_owner_named(self):
        message = shortcuts.problem("tab.dashboard", "Ctrl+3", self.keys())
        self.assertIn("업무 진행판 열기", message)
        self.assertIsNone(shortcuts.problem("tab.dashboard", "Ctrl+Shift+1", self.keys()))
        self.assertIn("패널 숨김·표시", shortcuts.problem("settings.open", "Ctrl+Alt+H", self.keys()))  # against a global key

    def test_reserved_and_bare_keys_are_refused(self):
        for key in ("Ctrl+Z", "Ctrl+C", "A", "Shift+3", "Esc", "Alt+F4"):
            self.assertTrue(shortcuts.problem("tab.dashboard", key, self.keys()), key)
        self.assertIsNone(shortcuts.problem("tab.dashboard", "F6", self.keys()))

    def test_views_of_different_screens_may_share_a_key(self):
        keys = self.keys()
        self.assertIsNone(shortcuts.conflict("day.prev", "Home", keys))  # Home is the 달력 screen's key
        self.assertIsNotNone(shortcuts.conflict("tab.dashboard", "Home", keys))  # a window key meets every screen's key
        self.assertIsNone(shortcuts.conflict("day.prev", "Alt+Up", keys))


class ShortcutCardTests(AppliedSettingsBase):
    def test_every_shortcut_is_listed_and_the_global_keys_moved_into_the_card(self):
        panel = self.panel()
        card = self.field(panel, "prefs.shortcuts")
        self.assertTrue(card.isAncestorOf(self.field(panel, "prefs.hotkey")))
        self.assertTrue(card.isAncestorOf(self.field(panel, "prefs.quickHotkey")))
        for item in shortcuts.CONFIGURABLE:
            if not item.storage:
                self.field(panel, f"prefs.shortcut.{item.id}", QKeySequenceEdit)
        for item in shortcuts.ENTRIES:
            if not item.configurable:
                self.assertEqual(self.field(panel, f"prefs.shortcutFixed.{item.id}", QLabel).text(), item.default)

    def test_a_new_key_is_saved_logged_and_undoable(self):
        panel = self.panel()
        editor = self.field(panel, "prefs.shortcut.tab.dashboard", QKeySequenceEdit)
        editor.setKeySequence(QKeySequence("Ctrl+Shift+1"))
        self.commit(editor)
        self.assertEqual(self.store.get_setting("shortcut:tab.dashboard"), "Ctrl+Shift+1")
        self.assertEqual(shortcuts.key_of(self.store, "tab.dashboard"), "Ctrl+Shift+1")
        self.assertEqual(self.log.latest("general").label, "단축키 · 통합 현황 열기")
        self.assertTrue(self.field(panel, "prefs.shortcutDefault.tab.dashboard", QPushButton).isEnabled())
        self.assertTrue(self.log.undo("general").ok)
        self.assertIsNone(self.store.get_setting("shortcut:tab.dashboard"))

    def test_a_conflict_is_refused_and_nothing_is_stored(self):
        panel = self.panel()
        editor = self.field(panel, "prefs.shortcut.tab.dashboard", QKeySequenceEdit)
        editor.setKeySequence(QKeySequence("Ctrl+3"))
        self.commit(editor)
        self.assertIn("업무 진행판 열기", self.error(panel, "shortcut.tab.dashboard"))
        self.assertIsNone(self.store.get_setting("shortcut:tab.dashboard"))
        self.assertEqual(self.log.entries, ())

    def test_a_global_key_cannot_take_a_window_key_and_the_old_setting_is_kept(self):
        panel = self.panel()
        editor = self.field(panel, "prefs.hotkey", QKeySequenceEdit)
        editor.setKeySequence(QKeySequence("Ctrl+Alt+1"))
        self.commit(editor)
        self.assertEqual(self.error(panel, "hotkey"), "")  # Ctrl+Alt+1 is free: the older setting stores it
        self.assertIsNotNone(self.store.get_setting("overlay_hotkey"))
        self.assertIsNone(self.store.get_setting("shortcut:" + shortcuts.HIDE_PANEL))  # nothing stored twice
        self.assertEqual(shortcuts.key_of(self.store, shortcuts.HIDE_PANEL), "Ctrl+Alt+1")
        self.store.set_setting("shortcut:tab.dashboard", "Ctrl+Alt+J")
        editor.setKeySequence(QKeySequence("Ctrl+Alt+J"))
        self.commit(editor)
        self.assertIn("통합 현황 열기", self.error(panel, "hotkey"))

    def test_default_button_and_group_reset_restore_everything_in_one_change(self):
        panel = self.panel()
        self.store.set_setting("shortcut:tab.board", "Ctrl+Shift+3")
        panel.refresh_saved_settings()
        self.field(panel, "prefs.shortcutDefault.tab.board", QPushButton).click()
        self.assertIsNone(self.store.get_setting("shortcut:tab.board"))
        self.store.set_setting("shortcut:tab.board", "Ctrl+Shift+3")
        self.store.set_setting("shortcut:settings.open", "Ctrl+Shift+,")
        editor = self.field(panel, "prefs.hotkey", QKeySequenceEdit)
        editor.setKeySequence(QKeySequence("Ctrl+Alt+J"))
        self.commit(editor)
        before = len(self.log.entries)
        self.assertTrue(panel.reset_shortcuts())
        self.assertEqual(shortcuts.all_keys(self.store), {item.id: shortcuts.normalize(item.default) for item in shortcuts.ENTRIES})
        self.assertEqual(len(self.log.entries), before + 1)
        self.assertTrue(self.log.undo("general").ok)
        self.assertEqual(shortcuts.key_of(self.store, "tab.board"), "Ctrl+Shift+3")
        self.assertTrue(panel.reset_shortcuts())
        self.assertFalse(panel.reset_shortcuts())  # already at the defaults: nothing to do

    def test_a_saved_key_that_is_no_longer_allowed_falls_back_to_the_default(self):
        self.store.set_setting("shortcut:tab.board", "Ctrl+Z")
        self.assertEqual(shortcuts.key_of(self.store, "tab.board"), "Ctrl+3")


class WindowFollowsTests(QtBase):  # noqa: F405
    def test_changed_keys_move_the_real_shortcuts_and_the_tooltips(self):
        self.store.set_setting("shortcut:tab.board", "Ctrl+Shift+3")
        self.store.set_setting("shortcut:day.prev", "Alt+Up")
        self.store.set_setting("shortcut:settings.open", "Ctrl+Shift+,")
        window = self.workspace()
        window.refresh()
        keys = {shortcut.key().toString(): name for shortcut, name in window.navbar._shortcut_target.items()}
        self.assertEqual(keys["Ctrl+Shift+3"], "업무 진행판")
        self.assertNotIn("Ctrl+3", keys)
        self.assertEqual(keys["Ctrl+Shift+,"], "설정")
        self.assertEqual(window.navbar.buttons["업무 진행판"].toolTip(), "업무 진행판 (Ctrl+Shift+3)")
        self.assertEqual(window.navbar.buttons["설정"].toolTip(), "설정 (Ctrl+Shift+,)")
        window.day(date(2026, 12, 9))
        self.assertEqual(window.prev.toolTip(), "이전 날 (Alt+Up)")
        self.assertEqual(window._day_step_shortcuts["day.prev"].key().toString(), "Alt+Up")
        self.store.set_setting("shortcut:tab.board", None)
        window.refresh()  # what the settings page's `changed` callback does
        self.assertEqual(window.navbar.buttons["업무 진행판"].toolTip(), "업무 진행판 (Ctrl+3)")


class BriefingPlanTests(unittest.TestCase):
    today = date(2026, 12, 7)

    def task(self, ident, title, due=None, **extra):
        return {"id": ident, "title": title, "due": due, "status": "할 일", "category": "", **extra}

    def plan(self, tasks, overdue=None, **kw):
        return briefing_plan(tasks, overdue or {}, self.today, kw.pop("academic", ()), **kw)

    def headings(self, plan):
        return [line[2] for line in plan if line[0] == "heading"]

    def test_empty_everything_is_an_empty_plan(self):
        self.assertEqual(self.plan([]), [])

    def test_order_of_sections_and_the_summary_line(self):
        tasks = [self.task(1, "지난 일", "2026-12-04"), self.task(2, "오늘 일", "2026-12-07"),
                 self.task(3, "수요일 일", "2026-12-09"), self.task(4, "먼 일", "2027-02-01")]
        plan = self.plan(tasks, {1: "마감 초과"}, review_kinds=["waiting", "annual", "annual"], pending=2)
        self.assertEqual(plan[0], ("summary", "마감 초과 1 · 오늘 마감 1 · 확인함 3 · 미처리 자료 2"))
        self.assertEqual([h.split(" ")[0] for h in self.headings(plan)[:4]], ["마감", "오늘", "확인함", "이번"])
        self.assertEqual([h.split(" ")[0] for h in self.headings(plan)[4:]], ["구분별", "최근", "이후·기한"])

    def test_today_is_in_time_order_then_untimed_then_recommended_starts(self):
        tasks = [self.task(1, "무시간", "2026-12-07"), self.task(2, "오후", "2026-12-07", due_time="15:00"),
                 self.task(3, "오전 재확인", None, recheck_date="2026-12-07", recheck_time="09:30"),
                 self.task(4, "권장 시작", "2026-12-20"), self.task(5, "시작 시각", None, period_start="2026-12-07",
                                                                  period_end="2026-12-08", start_time="11:00")]
        plan = self.plan(tasks, recommended={4})
        rows = [line[1] for line in plan[plan.index(next(l for l in plan if l[:2] == ("heading", "today"))):]
                if line[0] == "row"][:5]
        self.assertEqual(rows, [3, 5, 2, 1, 4])

    def test_empty_sections_say_so(self):
        plan = self.plan([self.task(1, "먼 일", "2027-02-01")])
        notes = [line[1] for line in plan if line[0] == "note"]
        self.assertIn("오늘 마감·재확인·시작할 일이 없습니다", notes)
        self.assertIn("확인함에서 기다리는 항목이 없습니다", notes)
        self.assertIn("이번 주에 잡힌 마감·일정이 없습니다", notes)
        self.assertEqual(plan[0], ("summary", summary_text({"overdue": 0, "due": 0, "recheck": 0, "review": 0, "pending": 0})))

    def test_this_week_is_split_by_weekday(self):
        tasks = [self.task(1, "수", "2026-12-09"), self.task(2, "수2", "2026-12-09"), self.task(3, "금", "2026-12-11")]
        subs = [line[1] for line in self.plan(tasks) if line[0] == "sub"]
        self.assertEqual(subs, ["12/9(수) · 2건", "12/11(금) · 1건"])

    def test_review_row_counts_by_kind_and_links_to_the_inbox(self):
        plan = self.plan([], review_kinds=["waiting", "waiting", "habit", "annual", "workspace_reset"], pending=0)
        row = next(line for line in plan if line[0] == "row")
        self.assertEqual(row[1:], ("go/확인함", "대기 재확인 2 · 연간 후보 1 · 학습 제안 1 · 그 밖의 확인 1", "확인함 열기"))

    def test_folded_sections_open_on_request(self):
        tasks = [self.task(1, "연구 업무", "2026-12-08", category="연구"), self.task(2, "먼 일", "2027-03-01")]
        closed = self.plan(tasks, ai_changes=[(1, "연구 업무", "마감 변경 · 12/6 10:00")])
        self.assertEqual([line for line in closed if line[0] == "heading" and line[3] is not None][0][3], True)
        self.assertFalse(any(line[0] == "row" and str(line[1]).startswith("filter/") for line in closed))
        opened = self.plan(tasks, ai_changes=[(1, "연구 업무", "마감 변경 · 12/6 10:00")], opened={"category", "ai", "later"})
        self.assertIn(("row", "filter/연구", "연구", "미완료 1 · 이번 주 마감 1"), opened)
        self.assertIn(("row", 1, "연구 업무", "마감 변경 · 12/6 10:00"), opened)
        self.assertTrue(any(line[0] == "row" and line[1] == 2 for line in opened))  # 이후 업무 is kept, just folded

    def test_search_word_filters_tasks_but_not_the_counts_of_other_sources(self):
        tasks = [self.task(1, "보고서", "2026-12-07"), self.task(2, "회의", "2026-12-07")]
        plan = self.plan(tasks, term="보고", pending=3)
        self.assertEqual(plan[0], ("summary", "오늘 마감 1 · 미처리 자료 3"))


class BriefingScreenTests(QtBase):  # noqa: F405
    def seed(self):
        self.store.set_setting("work_end", "18:00")
        self.add("지난 마감", "2026-12-04")
        self.add("오늘 오후", "2026-12-07", "15:00")
        self.add("오늘 종일", "2026-12-07")
        self.add("수요일", "2026-12-09")
        self.add("먼 마감", "2027-01-20")

    def test_screen_follows_the_plan_and_folded_sections_toggle(self):
        self.seed()
        window = self.workspace()
        window.navigate("브리핑")
        texts = [i.text() for i in self.rows(window)]
        self.assertTrue(texts[0].startswith("마감 초과 1 · 오늘 마감 2"), texts[0])
        order = [t for t in texts if t.startswith(("마감 초과 1건", "오늘 할 일", "이번 주")) or "눌러서 펼치기" in t or t.split(" ")[0] == "확인함"]
        self.assertEqual([t.split(" ")[0] for t in order], ["마감", "오늘", "확인함", "이번", "구분별", "최근", "이후·기한"])
        today = texts.index("오늘 할 일 2건")
        self.assertTrue(texts[today + 1].startswith("오늘 오후") and texts[today + 2].startswith("오늘 종일"))
        toggle = next(i for i in self.rows(window) if i.text().startswith("구분별 업무량") and "펼치기" in i.text())
        window.open_row(toggle)
        self.assertTrue(any(i.text().startswith("구분별 업무량") and "눌러서 접기" in i.text() for i in self.rows(window)))
        self.assertTrue(any((i.data(Qt.UserRole) or "").startswith("filter/") for i in self.rows(window)
                            if isinstance(i.data(Qt.UserRole), str)))

    def test_review_row_opens_the_inbox(self):
        self.seed()
        waiting = self.add("기다리는 일", "2026-12-20")
        self.plan.set_waiting(waiting, date(2026, 12, 7), recheck_time="09:00")
        window = self.workspace()
        window.navigate("브리핑")
        pending = [i for i in self.rows(window) if i.data(Qt.UserRole) == "go/확인함"]
        self.assertTrue(pending)
        window.open_row(pending[0])
        self.assertEqual(window.section, "확인함")

    def test_nothing_at_all_shows_the_empty_state(self):
        window = self.workspace()
        window.navigate("브리핑")
        self.assertEqual(window.entries.count(), 0)
        self.assertTrue(window.empty_note.isVisible())


if __name__ == "__main__":
    unittest.main()
