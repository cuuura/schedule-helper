"""Show Qt's own standard buttons (OK, Cancel, Save, ...) in Korean.

The packaged app has no system Qt translation, so the standard dialog buttons stay English. Qt's Korean
translation is loaded when it can be found; otherwise the buttons are renamed when a dialog shows them.
"""

import sys
from pathlib import Path

from PySide6.QtCore import QEvent, QLibraryInfo, QObject, QTranslator
from PySide6.QtWidgets import QAbstractButton, QApplication, QDialogButtonBox

# Qt's default English texts (without mnemonics) and the Korean wording of qtbase_ko.
BUTTONS = {
    "OK": "확인", "Cancel": "취소", "Save": "저장", "Yes": "예", "No": "아니요", "Close": "닫기",
    "Apply": "적용", "Open": "열기", "Discard": "저장 안 함", "Don't Save": "저장 안 함", "Abort": "중단",
    "Retry": "다시 시도", "Ignore": "무시", "Help": "도움말", "Reset": "초기화", "Restore Defaults": "기본값 복원",
    "Yes to All": "모두 예", "No to All": "모두 아니요", "Save All": "모두 저장",
}


def _translation_dirs():
    yield Path(QLibraryInfo.path(QLibraryInfo.LibraryPath.TranslationsPath))
    bundle = getattr(sys, "_MEIPASS", None)
    if bundle:
        yield Path(bundle) / "PySide6" / "translations"
    yield Path(sys.executable).parent / "PySide6" / "translations"
    yield Path(sys.executable).parent / "_internal" / "PySide6" / "translations"


class _ButtonNames(QObject):
    """Fallback for a missing translation: rename Qt's English standard buttons when they appear."""

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.Show and isinstance(watched, QDialogButtonBox):
            for button in watched.buttons():
                if isinstance(button, QAbstractButton):
                    plain = button.text().replace("&", "")
                    if plain in BUTTONS:
                        button.setText(BUTTONS[plain])
        return False


def install_korean_ui(app) -> str:
    """Return "translation", "fallback" or "unchanged" (not a QApplication)."""
    if not isinstance(app, QApplication):
        return "unchanged"
    if getattr(app, "_korean_ui", None):
        return app._korean_ui
    for folder in _translation_dirs():
        translator = QTranslator(app)
        if translator.load("qtbase_ko", str(folder)):
            app.installTranslator(translator)
            app._korean_translator = translator
            app._korean_ui = "translation"
            return app._korean_ui
    filter_ = _ButtonNames(app)
    app.installEventFilter(filter_)
    app._korean_filter = filter_
    app._korean_ui = "fallback"
    return app._korean_ui
