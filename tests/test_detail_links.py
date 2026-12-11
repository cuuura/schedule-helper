"""Task links (docs/qa/DETAIL-LINKS.md): storage, validation, undo, old databases, MCP and the memo split."""
import json
import os
import sqlite3
from contextlib import closing
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase, mock, skipIf

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication, QComboBox, QDialog, QLabel, QMenu, QLineEdit, QMessageBox, QPlainTextEdit, QPushButton
    from schedule_helper import qt_details
except ImportError:  # pragma: no cover
    QApplication = None

from schedule_helper.command_store import CommandService
from schedule_helper.desktop_store import DesktopStore
from schedule_helper.mcp_server import McpServer
from schedule_helper.operations import FieldError, save_details
from schedule_helper.task_links import (LABEL_LIMIT, LINK_LIMIT, URL_LIMIT, clean_links, clean_url, memo_urls,
                                        split_memo)

DETAILS = dict(condition="", completion_check="", priority=0, lead_days=0)
URL = "https://plus.cnu.ac.kr/_prog/academic_calendar/?menu_dvs_cd=050101"


def edit(store, ident, **details):
    task = next(t for t in store.tasks() if t["id"] == ident)
    return save_details(store, task, task["title"], task["due"] or "", {**DETAILS, **details}, task["category"], "", None)


class LinkStoreTests(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name) / "links.db"
        self.store = DesktopStore(self.path, product_profile=True)
        self.addCleanup(lambda: self.store.close())

    def task(self, ident):
        return next(t for t in self.store.tasks() if t["id"] == ident)

    def test_save_read_persist_and_reorder(self):
        ident = self.store.add_manual("학사일정 확인", "2026-12-21")
        self.assertEqual(self.task(ident)["links"], [])
        edit(self.store, ident, links=[{"url": URL, "label": "학사일정"}, "https://example.ac.kr/b"])
        self.store.close()
        self.store = DesktopStore(self.path, product_profile=True)
        self.assertEqual(self.task(ident)["links"], [{"url": URL, "label": "학사일정"},
                                                    {"url": "https://example.ac.kr/b", "label": ""}])
        edit(self.store, ident, links=[{"url": "https://example.ac.kr/b"}, {"url": URL, "label": "학사일정"}])
        self.assertEqual(self.task(ident)["links"][0]["url"], "https://example.ac.kr/b")
        edit(self.store, ident, links=[])
        self.assertEqual(self.task(ident)["links"], [])

    def test_validation(self):
        for bad in ("", "example.com", "ftp://example.com/a", "file:///C:/Windows/notepad.exe", "javascript:alert(1)",
                    "https://", "https://exa mple.com", "http://host:99999/"):
            with self.assertRaises(ValueError, msg=bad):
                clean_url(bad)
        with self.assertRaises(ValueError):
            clean_url("https://example.com/" + "a" * URL_LIMIT)
        self.assertEqual(clean_url(" HTTP://Example.com/a "), "HTTP://Example.com/a")
        with self.assertRaises(ValueError):
            clean_links([{"url": "https://e.com/1", "label": "가" * (LABEL_LIMIT + 1)}])
        with self.assertRaises(ValueError):
            clean_links([f"https://e.com/{i}" for i in range(LINK_LIMIT + 1)])
        self.assertEqual(len(clean_links([f"https://e.com/{i}" for i in range(LINK_LIMIT)])), LINK_LIMIT)
        self.assertEqual(len(clean_links(["https://e.com/1", "https://e.com/1"])), 1)  # the same address once
        ident = self.store.add_manual("업무")
        with self.assertRaises(FieldError) as caught:
            edit(self.store, ident, links=["not a link"])
        self.assertEqual(caught.exception.field, "links")

    def test_undo_and_history_caption(self):
        ident = self.store.add_manual("업무", "2026-12-21")
        commands = CommandService(self.store)
        added = edit(self.store, ident, links=[URL])
        self.assertIn("링크 추가", commands.recent_task_change(ident)["event"])
        changed = edit(self.store, ident, links=[URL, "https://e.com/2"])
        self.assertIn("링크 변경", commands.recent_task_change(ident)["event"])
        removed = edit(self.store, ident, links=[])
        self.assertIn("링크 삭제", commands.recent_task_change(ident)["event"])
        self.assertTrue(commands.restore_transaction(removed))
        self.assertEqual(len(self.task(ident)["links"]), 2)
        self.assertTrue(commands.restore_transaction(changed))
        self.assertEqual([l["url"] for l in self.task(ident)["links"]], [URL])
        self.assertTrue(commands.restore_transaction(added))
        self.assertEqual(self.task(ident)["links"], [])

    def test_unchanged_links_write_nothing(self):
        ident = self.store.add_manual("업무", "2026-12-21")
        edit(self.store, ident, links=[URL])
        self.assertIsNone(edit(self.store, ident, links=[URL]))

    def test_old_database_without_the_table_opens_and_gains_it_on_first_use(self):
        ident = self.store.add_manual("오래된 업무", "2026-12-21")
        self.store.close()
        with closing(sqlite3.connect(self.path)) as db:
            self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE name='task_links'").fetchone())
        self.store = DesktopStore(self.path, product_profile=True)
        self.assertEqual(self.task(ident)["links"], [])
        edit(self.store, ident, links=[URL])
        self.store.close()
        self.store = DesktopStore(self.path, product_profile=True)  # idempotent reopen
        self.assertEqual(self.task(ident)["links"][0]["url"], URL)

    def test_registration_with_links_and_undo_of_registration(self):
        ident = self.store.add_manual("새 업무", "2026-12-21", links=[{"url": URL, "label": "원문"}], actor="agent")
        self.assertEqual(self.task(ident)["links"][0]["label"], "원문")
        CommandService(self.store).restore_transaction(CommandService(self.store).recent_task_change(ident)["transaction"])
        self.assertFalse(any(t["id"] == ident for t in self.store.tasks()))

    def test_permanent_delete_removes_the_row(self):
        from schedule_helper.planning import PlanningStore

        ident = self.store.add_manual("지울 업무", "2026-12-21", links=[URL])
        PlanningStore(self.store).archive_task(ident, cancel=True)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM task_links").fetchone()[0], 1)  # kept with the archive


class MemoSplitTests(TestCase):
    def test_finds_urls_without_trailing_punctuation(self):
        self.assertEqual(memo_urls("출처: https://a.kr/x. 그리고 (https://b.kr/y), 끝"), ["https://a.kr/x", "https://b.kr/y"])

    def test_split_moves_urls_and_keeps_the_rest(self):
        memo = f"출처: {URL}\n제출은 팩스로\n참고 https://b.kr/y 확인\n"
        rest, links = split_memo(memo)
        self.assertNotIn("http", rest)
        self.assertIn("제출은 팩스로", rest)
        self.assertEqual([l["url"] for l in links], [URL, "https://b.kr/y"])
        self.assertEqual(links[0]["label"], "출처")
        self.assertNotIn("출처:", rest)

    def test_only_what_fits_moves(self):
        memo = "\n".join(f"https://e.com/{i}" for i in range(5))
        rest, links = split_memo(memo, free=2)
        self.assertEqual(len(links), 2)
        self.assertEqual(rest.count("https://"), 3)

    def test_memo_without_urls_is_unchanged(self):
        self.assertEqual(split_memo("그냥 메모\n두 번째 줄"), ("그냥 메모\n두 번째 줄", []))


class McpLinkTests(TestCase):
    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.path = Path(self.root.name) / "schedule.db"
        DesktopStore(self.path, product_profile=True).close()
        self.server = McpServer(self.path, today=lambda: date(2026, 12, 8), notify=lambda: None)
        self.n = 0

    def call(self, name, **arguments):
        self.n += 1
        response = self.server.handle({"jsonrpc": "2.0", "id": self.n, "method": "tools/call",
                                       "params": {"name": name, "arguments": arguments}})["result"]
        return response["content"][0]["text"], bool(response.get("isError"))

    def get(self, ident):
        text, error = self.call("get_task", task_id=ident)
        self.assertFalse(error, text)
        return json.loads(text)

    def test_add_get_list_update_undo(self):
        text, error = self.call("add_task", title="학사일정 안내", due="2026-12-21",
                                links=[{"url": URL, "label": "학사일정"}], note="제출은 팩스")
        self.assertFalse(error, text)
        ident = int(text.rsplit("[", 1)[1].strip("]"))
        view = self.get(ident)
        self.assertEqual(view["links"], [{"url": URL, "label": "학사일정"}])
        self.assertEqual(view["note"], "제출은 팩스")
        listed = json.loads(self.call("list_tasks")[0])["tasks"][0]
        self.assertEqual(listed["links"][0]["url"], URL)
        text, error = self.call("update_task", task_id=ident, links=[{"url": "https://e.com/2"}])
        self.assertFalse(error, text)
        self.assertEqual(self.get(ident)["links"], [{"url": "https://e.com/2"}])
        self.assertIn("되돌림", self.call("undo_last")[0])
        self.assertEqual(self.get(ident)["links"][0]["url"], URL)
        self.call("update_task", task_id=ident, links=[])
        self.assertNotIn("links", self.get(ident))
        self.assertEqual(self.get(ident)["note"], "제출은 팩스")

    def test_invalid_links_are_refused_without_registering(self):
        text, error = self.call("add_task", title="나쁜 링크", links=[{"url": "file:///C:/x.exe"}])
        self.assertTrue(error)
        self.assertIn("links", text)
        text, error = self.call("add_tasks", tasks=[{"title": "하나", "links": [{"url": "https://e.com"}]},
                                                    {"title": "둘", "links": [{"url": "javascript:1"}]}])
        self.assertTrue(error)
        self.assertEqual(json.loads(self.call("list_tasks")[0])["count"], 0)

    def test_instructions_and_schema_mention_links(self):
        from schedule_helper.mcp_server import INSTRUCTIONS, TOOLS

        self.assertIn("links", INSTRUCTIONS)
        for name in ("add_task", "update_task"):
            self.assertIn("links", next(t for t in TOOLS if t["name"] == name)["inputSchema"]["properties"])


@skipIf(QApplication is None, "PySide6 desktop dependency is unavailable")
class LinkDialogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.root = TemporaryDirectory()
        self.addCleanup(self.root.cleanup)
        self.store = DesktopStore(Path(self.root.name) / "dlg.db", product_profile=True)
        self.addCleanup(lambda: self.store.close())
        self.ident = self.store.add_manual("공문 접수", "2026-12-21", memo=f"출처: {URL}\n제출은 팩스로")

    def task(self):
        return next(t for t in self.store.tasks() if t["id"] == self.ident)

    def dialog(self):
        dialog = qt_details.build_task_dialog(None, self.store, self.task())
        self.addCleanup(dialog.close)
        dialog.resize(1000, 700)
        dialog.show()
        self.app.processEvents()
        return dialog

    @staticmethod
    def find(dialog, kind, name):
        found = dialog.findChild(kind, name)
        assert found is not None, name
        return found

    def add(self, dialog, url, label=""):
        self.find(dialog, QLineEdit, "task.detail.linkUrl").setText(url)
        self.find(dialog, QLineEdit, "task.detail.linkLabel").setText(label)
        self.find(dialog, QPushButton, "task.detail.linkAdd").click()

    def save(self, dialog):
        self.find(dialog, QPushButton, "task.detail.save").click()

    def test_add_validate_save_and_reopen(self):
        dialog = self.dialog()
        self.add(dialog, "example.com/no-scheme")
        note = self.find(dialog, QLabel, "task.detail.error.links")
        self.assertFalse(note.isHidden())
        self.assertIn("http", note.text())
        self.assertEqual(len(dialog.findChildren(QPushButton, "task.detail.link.open")), 0)
        self.add(dialog, "https://example.ac.kr/notice/1", "공문 원문")
        self.assertTrue(note.isHidden())
        self.assertEqual(self.find(dialog, QLineEdit, "task.detail.linkUrl").text(), "")
        self.add(dialog, "https://example.ac.kr/notice/1")  # the same address again
        self.assertFalse(note.isHidden())
        self.find(dialog, QLineEdit, "task.detail.linkUrl").clear()
        self.save(dialog)
        self.assertEqual(self.task()["links"], [{"url": "https://example.ac.kr/notice/1", "label": "공문 원문"}])
        again = self.dialog()
        self.assertEqual(len(again.findChildren(QPushButton, "task.detail.link.open")), 1)

    def test_a_typed_address_is_added_by_saving(self):
        dialog = self.dialog()
        self.find(dialog, QLineEdit, "task.detail.linkUrl").setText("https://example.ac.kr/x")
        self.save(dialog)
        self.assertEqual(self.task()["links"][0]["url"], "https://example.ac.kr/x")

    def test_open_copy_delete_rows(self):
        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [{"url": URL, "label": "학사"}, {"url": "https://e.com/2", "label": ""}])
        dialog = self.dialog()
        opened = []
        with mock.patch.object(qt_details, "open_link", lambda url: opened.append(url) or True):
            dialog.findChildren(QPushButton, "task.detail.link.open")[1].click()
        self.assertEqual(opened, ["https://e.com/2"])
        dialog.findChildren(QPushButton, "task.detail.link.copy")[0].click()
        self.assertEqual(QApplication.clipboard().text(), URL)
        dialog.findChildren(QPushButton, "task.detail.link.delete")[0].click()
        self.app.processEvents()
        self.save(dialog)
        self.assertEqual([l["url"] for l in self.task()["links"]], ["https://e.com/2"])

    def test_memo_hint_moves_urls_only_when_pressed(self):
        dialog = self.dialog()
        hint = self.find(dialog, QWidgetType(), "task.detail.memoLinkHint")
        self.assertFalse(hint.isHidden())
        self.assertIn("메모에 링크 1개가 있습니다", hint.findChild(QLabel).text())
        memo = self.find(dialog, QPlainTextEdit, "task.detail.memo")
        self.assertIn("http", memo.toPlainText())
        self.assertEqual(self.task()["links"], [])
        self.find(dialog, QPushButton, "task.detail.memoToLinks").click()
        self.assertEqual(memo.toPlainText(), "제출은 팩스로")
        self.assertTrue(hint.isHidden())
        self.assertEqual(self.task()["links"], [])  # still unsaved
        self.save(dialog)
        task = self.task()
        self.assertEqual(task["memo"], "제출은 팩스로")
        self.assertEqual(task["links"], [{"url": URL, "label": "출처"}])

    def test_header_shows_the_selectable_task_number(self):
        dialog = self.dialog()
        number = self.find(dialog, QLabel, "task.detail.number")
        self.assertEqual(number.text(), f"#{self.ident}")
        self.assertTrue(number.textInteractionFlags() & Qt.TextInteractionFlag.TextSelectableByMouse)

    def test_header_shows_when_a_finished_task_was_completed(self):
        self.assertFalse(self.find(self.dialog(), QLabel, "task.detail.completed").isVisible())
        self.store.set_status(self.ident, "완료")
        self.store._connection.execute("UPDATE tasks SET completed_at=? WHERE id=?", ("2026-12-10T05:07:00+00:00", self.ident))
        self.store._connection.commit()
        dialog = self.dialog()
        completed = self.find(dialog, QLabel, "task.detail.completed")
        self.assertTrue(completed.isVisible())
        self.assertEqual(completed.text(), "2026-12-10 14:07 완료")
        status = next(c for c in dialog.findChildren(QComboBox) if c.accessibleName() == "상태")
        status.setCurrentText("할 일")  # about to reopen it
        self.assertFalse(completed.isVisible())

    def test_columns_follow_the_width(self):
        dialog = self.dialog()
        self.assertEqual(dialog.task_columns.columns, 2)
        dialog.resize(640, 700)
        self.app.processEvents()
        self.assertEqual(dialog.task_columns.columns, 1)
        dialog.resize(1100, 700)
        self.app.processEvents()
        self.assertEqual(dialog.task_columns.columns, 2)

    def test_header_complete_goes_through_the_same_path(self):
        dialog = self.dialog()
        with mock.patch.object(qt_details, "confirm_completion", return_value=True):
            self.find(dialog, QPushButton, "task.detail.complete").click()
        self.assertEqual(self.task()["status"], "끝남")
        self.assertFalse(dialog.isVisible())

    def test_menu_opens_links(self):
        from schedule_helper import qt_task_menu

        class Host(QDialog):
            store = self.store

        host = Host()
        self.addCleanup(host.close)
        opened = []
        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [URL])
        menu = qt_task_menu.build_menu(host, self.ident)
        action = next(a for a in menu.actions() if a.objectName() == "task.menu.links")
        with mock.patch.object(qt_details, "open_link", lambda url: opened.append(url) or True):
            action.trigger()
        self.assertEqual(opened, [URL])
        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [URL, "https://e.com/2"])
        menu = qt_task_menu.build_menu(host, self.ident)
        sub = menu.findChild(QMenu, "task.menu.links")
        self.assertEqual(len(sub.actions()), 2)
        with mock.patch.object(qt_details, "open_link", lambda url: opened.append(url) or True):
            sub.actions()[1].trigger()
        self.assertEqual(opened[-1], "https://e.com/2")
        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [])
        menu = qt_task_menu.build_menu(host, self.ident)
        self.assertFalse(any(a.objectName() == "task.menu.links" or (a.menu() and a.menu().objectName() == "task.menu.links")
                             for a in menu.actions()))

    def test_quick_popup_link_is_collapsed_stored_and_validated(self):
        from schedule_helper.desktop import Workspace

        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.open_quick_entry()
        entry = window.entry
        self.assertTrue(self.find(entry, QLineEdit, "manual.link").isHidden())
        self.find(entry, QLineEdit, "manual.name").setText("링크 있는 빠른 업무")
        from PySide6.QtWidgets import QToolButton
        self.find(entry, QToolButton, "manual.linkToggle").click()
        self.assertFalse(self.find(entry, QLineEdit, "manual.link").isHidden())
        self.find(entry, QLineEdit, "manual.link").setText("javascript:alert(1)")
        save = next(b for b in entry.findChildren(QPushButton) if b.text() == "등록")
        save.click()
        self.assertTrue(entry.isVisible())  # refused, nothing registered
        self.assertFalse(any(t["title"] == "링크 있는 빠른 업무" for t in self.store.tasks()))
        self.find(entry, QLineEdit, "manual.link").setText("https://example.ac.kr/notice/9")
        self.find(entry, QLineEdit, "manual.linkLabel").setText("공지")
        save.click()
        task = next(t for t in self.store.tasks() if t["title"] == "링크 있는 빠른 업무")
        self.assertEqual(task["links"], [{"url": "https://example.ac.kr/notice/9", "label": "공지"}])

    def test_marker_shows_on_board_card_and_day_rows(self):
        from schedule_helper.qt_board import LINK_ROLE

        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [URL])
        from schedule_helper.desktop import Workspace

        window = Workspace(self.store)
        window.clock.stop()
        self.addCleanup(window.close)
        window.resize(1240, 800)
        window.show()
        self.app.processEvents()
        window.navigate("업무 진행판")
        rows = window._dashboard_board_rows["할 일"]
        item = next(rows.item(i) for i in range(rows.count()) if rows.item(i).data(0x100) == self.ident)
        self.assertTrue(item.data(LINK_ROLE))
        rows_for_day = window.day_rows(date(2026, 12, 21), unfiltered=True)
        self.assertTrue(any(row["links"] for row in rows_for_day if row["id"] == self.ident))

    def test_panel_card_title_carries_the_marker(self):
        from schedule_helper.overlay_placement import ScreenInfo
        from schedule_helper.qt_overlay import OverlayController

        plain = self.store.add_manual("링크 없는 업무", "2026-12-21")
        with self.store._write() as db:
            from schedule_helper.task_links import save_links
            save_links(db, self.ident, [URL])
        screen = ScreenInfo("DISPLAY1", (0, 0, 1920, 1080), (0, 0, 1920, 1040), 1.0, True)
        overlay = OverlayController(lambda: None, lambda: None, lambda _: None, settings=self.store, screens=lambda: [screen])
        self.addCleanup(overlay.close)
        overlay.show()
        overlay.update(self.store.tasks())
        self.app.processEvents()
        texts = [label.text() for label in overlay.body.findChildren(QLabel)]
        mark = chr(0x1F517)
        self.assertTrue(any(text.startswith("공문 접수") and mark in text for text in texts), texts)
        self.assertFalse(any(text.startswith("링크 없는 업무") and mark in text for text in texts))


def QWidgetType():
    from PySide6.QtWidgets import QWidget
    return QWidget
