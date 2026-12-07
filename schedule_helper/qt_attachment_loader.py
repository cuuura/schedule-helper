"""Read selected intake files in order without holding the GUI thread."""
from threading import Thread

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .desktop_store import MAX_IMAGE_BYTES
from .documents import read_document
from .longpath import OPEN_FAILED, extended

IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg")


def read_image(path):
    """The media type follows the file's own bytes, not its extension."""
    with open(extended(path), "rb") as stream:
        data = stream.read(MAX_IMAGE_BYTES + 1)
    if not data:
        raise ValueError("빈 파일입니다.")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError("파일당 5 MiB까지 추가할 수 있습니다.")
    if QImage.fromData(data).isNull():
        raise ValueError("그림 파일을 읽을 수 없습니다.")
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png", data
    if data.startswith(b"\xff\xd8\xff") and b"\xff\xd9" in data:
        return "image/jpeg", data
    raise ValueError("그림 파일은 PNG 또는 JPEG만 추가할 수 있습니다.")


class AttachmentIntake(QObject):
    loaded = Signal(object, str, object, str)

    def __init__(self, parent, paths):
        super().__init__(parent)
        self.paths = paths
        self.index = 0
        self.total = len(paths)
        self.saved = 0
        self.notices = []

    def read_next(self):
        path = self.paths[self.index]

        def work():
            kind, payload, problem = "", None, ""
            try:
                if path.suffix.lower() not in IMAGE_SUFFIXES:
                    kind, payload = "document", read_document(path)
                else:
                    kind, payload = "image", read_image(path)
            except OSError:
                problem = OPEN_FAILED
            except (ValueError, RuntimeError) as error:
                problem = str(error)
            try:
                self.loaded.emit(path, kind, payload, problem)
            except RuntimeError:
                pass

        Thread(target=work, name="ScheduleHelper attachment intake", daemon=True).start()
