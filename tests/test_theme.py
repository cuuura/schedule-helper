"""Shared theme tests: no color literals in screens, contrast of every theme table, theme API behavior."""
import os
import re
import unittest
from pathlib import Path
from unittest import mock

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QWidget

from schedule_helper import edition, theme

ROOT = Path(__file__).resolve().parents[1]
PACKAGE = ROOT / "schedule_helper"

# path (relative to schedule_helper/) -> why a color literal may stay. Keep this tiny: user data palettes and print-only output.
ALLOWLIST = {
    "academic_events.py": "KIND_COLORS: default palette of user-editable academic event kinds (stored user data)",
    "qt_workspace_metadata.py": "default value of the user-chosen category color field (stored user data)",
    "workspace_metadata.py": "default category palette and SQL default color (stored user data, never drawn here)",
    "role_presets.py": "category palettes the first-run role presets store as the user's own category colors (stored user data)",
}

LITERALS = [
    ("hex", re.compile(r"#(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{6}|[0-9a-fA-F]{3})\b")),
    ("rgb()", re.compile(r"\brgba?\s*\(")),
    ("QColor(int)", re.compile(r"\bQColor\(\s*\d")),
    ("Qt color", re.compile(r"\bQt\.(?:GlobalColor\.(?!transparent)\w+|(?:white|black|red|green|blue|yellow|gray|grey|cyan|magenta|darkGray|lightGray|darkRed|darkGreen|darkBlue)\b)")),
    ("named color", re.compile(r"""(?<![\w.])(?:color|background|border[\w-]*)\s*:\s*(?:white|black|red|green|blue|yellow|gray|grey|orange|purple|pink|brown)\b""")),
    ("named color string", re.compile(r"""QColor\(\s*["'](?!#|transparent)[A-Za-z]+["']""")),
    ("color attribute", re.compile(r"""<font\b[^>]*\bcolor\s*=|\bstyle\s*=\s*['"][^'"]*\bcolor\s*:\s*[a-zA-Z#]""")),
]


def code_lines(path):
    in_doc = False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        yield number, re.sub(r"\s+#\s.*$", "", line)  # trailing comment


def luminance(value):
    value = value.lstrip("#")
    channels = []
    for i in (0, 2, 4):
        c = int(value[i:i + 2], 16) / 255
        channels.append(c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4)
    return 0.2126 * channels[0] + 0.7152 * channels[1] + 0.0722 * channels[2]


def contrast(a, b):
    la, lb = sorted((luminance(a), luminance(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


TEXT_PAIRS = [
    ("ink", "bg"), ("ink", "surface"), ("ink_muted", "surface"), ("ink_muted", "bg"), ("ink_strong", "bg"),
    ("primary_ink", "primary"), ("primary_ink", "primary_hover"), ("primary_ink", "primary_pressed"),
    ("selection_ink", "selection_bg"), ("chip_ink", "chip_bg"), ("rail_ink", "rail"), ("rail_ink", "rail_end"),
    ("rail_sub", "rail_end"), ("danger_ink", "danger_bg"), ("warning_ink", "warning_bg"), ("success_ink", "success_bg"),
    ("info_ink", "info_bg"), ("holiday_ink", "holiday_bg"), ("link", "surface"), ("nav_active", "surface"),
    ("ink", "surface_header"), ("ink", "today_bg"), ("primary_ink", "today_pill"), ("ink", "tooltip_bg"),
]


class ColorLiteralTests(unittest.TestCase):
    def test_allowlist_is_tiny_and_explained(self):
        self.assertLessEqual(len(ALLOWLIST), 6)
        for path, reason in ALLOWLIST.items():
            self.assertTrue((PACKAGE / path).exists(), path)
            self.assertTrue(reason.strip(), path)

    def test_no_hard_coded_colors_in_screens(self):
        offenders = []
        for path in sorted(PACKAGE.glob("*.py")):
            if path.name == "theme.py" or path.name in ALLOWLIST:
                continue
            for number, line in code_lines(path):
                for label, pattern in LITERALS:
                    if pattern.search(line):
                        offenders.append(f"{path.relative_to(ROOT)}:{number} [{label}] {line.strip()[:110]}")
                        break
        self.assertFalse(offenders, "color literals outside theme.py:\n" + "\n".join(offenders))


class ContrastTests(unittest.TestCase):
    def test_text_pairs_in_every_table(self):
        failures = []
        for key, modes in theme.TABLES.items():
            for mode, table in modes.items():
                for ink, background in TEXT_PAIRS:
                    ratio = contrast(table[ink], table[background])
                    if ratio < 4.5:
                        failures.append(f"{key}:{mode} {ink} {table[ink]} on {background} {table[background]} = {ratio:.2f}")
                ratio = contrast(table["ink_disabled"], table["disabled_bg"])
                if ratio < 3.0:
                    failures.append(f"{key}:{mode} ink_disabled on disabled_bg = {ratio:.2f} (<3.0)")
        self.assertFalse(failures, "\n".join(failures))

    def test_every_table_has_every_token(self):
        for key, modes in theme.TABLES.items():
            for mode, table in modes.items():
                self.assertEqual(tuple(sorted(table)), theme.TOKENS, (key, mode))
                for name, value in table.items():
                    self.assertRegex(value, r"^#[0-9a-f]{6}$", (key, mode, name))


class ThemeApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(["theme", "-platform", "offscreen"])

    def setUp(self):
        saved = dict(theme._state)
        self.addCleanup(lambda: (theme._state.clear(), theme._state.update(saved)))
        styled = list(theme._styled)
        self.addCleanup(lambda: theme._styled.__setitem__(slice(None), styled))
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        for name in ("SCHEDULEHELPER_EDITION", "SCHEDULEHELPER_THEME"):
            os.environ.pop(name, None)
        theme._state.update(theme=None, mode="light", pref_mode="light", sparkle=True)

    def test_available_usable_default_per_edition(self):
        self.assertEqual(theme.available(edition.STANDARD), ("standard", "forest", "sunset"))
        self.assertEqual(theme.available(edition.CHORONG), ("standard", "forest", "sunset", "chorong"))
        self.assertNotIn("chorong", theme.available(edition.STANDARD))
        self.assertEqual(theme.default_theme(edition.STANDARD), "standard")
        self.assertEqual(theme.default_theme(edition.CHORONG), "chorong")
        self.assertEqual(theme.usable("chorong", edition.STANDARD), "standard")
        self.assertEqual(theme.usable("chorong", edition.CHORONG), "chorong")
        self.assertEqual(theme.usable("forest", edition.STANDARD), "forest")
        self.assertEqual(theme.usable("nonsense", edition.CHORONG), "standard")

    def test_current_edition_is_used_when_not_given(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "standard"
        self.assertNotIn("chorong", theme.available())
        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        self.assertIn("chorong", theme.available())
        self.assertEqual(theme.default_theme(), "chorong")

    def test_stored_chorong_falls_back_in_standard_without_erasing(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "standard"
        store = FakeStore({theme.SETTING_THEME: "chorong", theme.SETTING_MODE: "dark", theme.SETTING_SPARKLE: "1"})
        with mock.patch.object(theme, "_QSETTINGS", ("ScheduleHelperThemeTest", "t")):
            key, mode, sparkle = theme.read_preferences(store)
        self.assertEqual((key, mode, sparkle), ("standard", "dark", True))
        self.assertEqual(store.data[theme.SETTING_THEME], "chorong")
        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        self.assertEqual(theme.read_preferences(store)[0], "chorong")

    def test_css_placeholders(self):
        theme.select("standard", "light")
        table = theme.TABLES["standard"]["light"]
        self.assertEqual(theme.css("a{color:@ink@;background:@surface@}"), f"a{{color:{table['ink']};background:{table['surface']}}}")
        self.assertEqual(theme.css("@surface~primary~12@"), theme._mix(table["surface"], table["primary"], 0.12))
        self.assertEqual(theme.css("@surface~primary~0@"), table["surface"])
        self.assertEqual(theme.css("@surface~primary~100@"), table["primary"])
        self.assertEqual(theme.css("@shadow%30@"), "rgba(0,0,0,76)")
        self.assertEqual(theme.css("no placeholders {color: red}"), "no placeholders {color: red}")
        self.assertEqual(theme.mix("surface", "primary", 0.5), theme._mix(table["surface"], table["primary"], 0.5))
        self.assertEqual(theme.mix("#000000", "#ffffff", 0.5), "#808080")
        with self.assertRaises(KeyError):
            theme.css("color:@no_such_token@")
        with self.assertRaises(KeyError):
            theme.css("@surface~no_such_token~10@")

    def test_css_follows_mode_and_theme(self):
        theme.select("forest", "dark")
        self.assertEqual(theme.css("@bg@"), theme.TABLES["forest"]["dark"]["bg"])
        self.assertEqual(theme.hex_("bg"), theme.TABLES["forest"]["dark"]["bg"])
        self.assertEqual(theme.color("bg").name(), theme.TABLES["forest"]["dark"]["bg"])
        self.assertEqual(theme.color("bg", 40).alpha(), 40)

    def test_styled_reapplies_on_select(self):
        theme.select("standard", "light")
        widget = QWidget()
        theme.styled(widget, "QWidget{background:@bg@;}")
        self.assertIn(theme.TABLES["standard"]["light"]["bg"], widget.styleSheet())
        theme.select("forest", "dark")
        self.assertIn(theme.TABLES["forest"]["dark"]["bg"], widget.styleSheet())
        theme.styled(widget, "QWidget{color:@ink@;}")  # restyling the same widget replaces, not stacks
        theme.select("sunset", "light")
        self.assertEqual(widget.styleSheet(), f"QWidget{{color:{theme.TABLES['sunset']['light']['ink']};}}")
        self.assertEqual(sum(1 for ref, _ in theme._styled if ref() is widget), 1)

    def test_styled_forgets_deleted_widgets(self):
        widget = QWidget()
        theme.styled(widget, "QWidget{background:@bg@;}")
        del widget
        theme.select("forest", "light")
        self.assertTrue(all(ref() is not None for ref, _ in theme._styled))

    def test_bus_changed_once_per_real_change(self):
        theme.select("standard", "light")
        seen = []
        theme.bus().changed.connect(lambda: seen.append(1))
        self.addCleanup(lambda: theme.bus().changed.disconnect())
        self.assertTrue(theme.select("forest", "light"))
        self.assertEqual(len(seen), 1)
        self.assertFalse(theme.select("forest", "light"))
        self.assertEqual(len(seen), 1)
        self.assertTrue(theme.select(mode="dark"))
        self.assertEqual(len(seen), 2)
        self.assertEqual((theme.current_key(), theme.current_mode()), ("forest", "dark"))
        self.assertFalse(theme.select())
        self.assertEqual(len(seen), 2)

    def test_chorong_cannot_be_selected_in_standard(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "standard"
        theme.select("chorong", "light")
        self.assertEqual(theme.current_key(), "standard")
        self.assertFalse(theme.sparkle_enabled())

    def test_sparkle_only_for_chorong(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        theme.select("chorong", "light", sparkle=True)
        self.assertTrue(theme.sparkle_enabled())
        theme.select(sparkle=False)
        self.assertFalse(theme.sparkle_enabled())
        theme.select("forest", sparkle=True)
        self.assertFalse(theme.sparkle_enabled())

    def test_preferences_round_trip_with_fake_store(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        store = FakeStore()
        with mock.patch.object(theme, "_QSETTINGS", ("ScheduleHelperThemeTest", "t")):
            self.addCleanup(self._clear_qsettings)
            theme.save_preferences(store, "sunset", "system", False)
            self.assertEqual(store.data, {theme.SETTING_THEME: "sunset", theme.SETTING_MODE: "system", theme.SETTING_SPARKLE: "0"})
            self.assertEqual(theme.read_preferences(store), ("sunset", "system", False))
            self.assertEqual(theme.read_preferences(None), ("sunset", "system", False))  # the mirror for the loading window
            theme.save_preferences(store, "chorong", "dark", True)
            self.assertEqual(theme.read_preferences(store), ("chorong", "dark", True))

    def test_preferences_defaults_and_bad_values(self):
        with mock.patch.object(theme, "_QSETTINGS", ("ScheduleHelperThemeTest", "empty")):
            self._clear_qsettings("empty")
            os.environ["SCHEDULEHELPER_EDITION"] = "standard"
            self.assertEqual(theme.read_preferences(None), ("standard", "light", True))
            os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
            self.assertEqual(theme.read_preferences(None), ("chorong", "light", True))
            bad = FakeStore({theme.SETTING_THEME: "neon", theme.SETTING_MODE: "purple", theme.SETTING_SPARKLE: "0"})
            self.assertEqual(theme.read_preferences(bad), ("chorong", "light", False))

    def test_env_override(self):
        os.environ["SCHEDULEHELPER_EDITION"] = "chorong"
        store = FakeStore({theme.SETTING_THEME: "sunset", theme.SETTING_MODE: "light"})
        with mock.patch.object(theme, "_QSETTINGS", ("ScheduleHelperThemeTest", "t")):
            os.environ["SCHEDULEHELPER_THEME"] = "forest:dark"
            self.assertEqual(theme.read_preferences(store)[:2], ("forest", "dark"))
            os.environ["SCHEDULEHELPER_THEME"] = "chorong"
            self.assertEqual(theme.read_preferences(store)[:2], ("chorong", "light"))
            os.environ["SCHEDULEHELPER_EDITION"] = "standard"
            os.environ["SCHEDULEHELPER_THEME"] = "chorong:dark"
            self.assertEqual(theme.read_preferences(store)[:2], ("standard", "dark"))

    @staticmethod
    def _clear_qsettings(name="t"):
        from PySide6.QtCore import QSettings

        QSettings("ScheduleHelperThemeTest", name).clear()


class FakeStore:
    def __init__(self, data=None):
        self.data = dict(data or {})

    def get_setting(self, key, default=None):
        return self.data.get(key, default)

    def set_setting(self, key, value):
        self.data[key] = value


if __name__ == "__main__":
    unittest.main()
