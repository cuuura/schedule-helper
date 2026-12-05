"""Read selected intake files in order without holding the GUI thread."""
from threading import Thread

from PySide6.QtCore import QObject, Signal
from PySide6.QtGui import QImage

from .desktop_store import MAX_IMAGE_BYTES
from .documents import read_document


class AttachmentIntake(QObject):
    loaded = Signal(object, str, object, str)

    def __init__(self, parent, paths):
        super().__init__(parent)
        self.paths = paths
        self.saved = 0
        self.notices = []

    def read_next(self):
        path = self.paths[self.saved]

        def work():
            kind, payload, problem = "", None, ""
            try:
                if path.suffix.lower() not in (".png", ".jpg", ".jpeg"):
                    kind, payload = "document", read_document(path)
                else:
                    if not path.is_file():
                        raise ValueError("이미지는 일반 파일을 선택하세요.")
                    with path.open("rb") as stream:
                        data = stream.read(MAX_IMAGE_BYTES + 1)
                    if len(data) > MAX_IMAGE_BYTES:
                        raise ValueError("파일당 5 MiB까지 추가할 수 있습니다.")
                    if QImage.fromData(data).isNull():
                        raise ValueError("이미지를 읽을 수 없습니다.")
                    kind, payload = "image", ("image/png" if path.suffix.lower() == ".png" else "image/jpeg", data)
            except (ValueError, OSError, RuntimeError) as error:
                problem = str(error)
            try:
                self.loaded.emit(path, kind, payload, problem)
            except RuntimeError:
                pass

        Thread(target=work, name="ScheduleHelper attachment intake", daemon=True).start()
