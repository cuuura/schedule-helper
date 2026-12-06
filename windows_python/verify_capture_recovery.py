"""Check the database left by Windows EXE interaction using the original PNGs."""

import argparse
from pathlib import Path

from PySide6.QtGui import QImage

from schedule_helper.desktop_store import DesktopStore


def pixels(image):
    if image.isNull():
        raise ValueError("Cannot decode the notice page")
    rgb = image.convertToFormat(QImage.Format.Format_RGBA8888)
    return rgb.width(), rgb.height(), bytes(rgb.constBits())


def verify(database, originals):
    with DesktopStore(database, read_only=True) as store:
        pending = store.sources()
        if len(pending) != 1 or pending[0]["state"] != "pending":
            raise ValueError("Expected one pending notice after the connection failure")
        source = store.source(pending[0]["id"])
        if source["memo"] != "두 페이지를 한 공문으로 등록" or len(source["images"]) != 2:
            raise ValueError("The memo or notice pages changed after the settings round trip")
        if source["input"].strip() != "교육자료 배부 대상은 2학년입니다":
            raise ValueError("Mixed-input source text changed after restart")
        if source["has_receipt"] or source["proposals"]:
            raise ValueError("Registration produced a response without a working connection")
        tasks = store.tasks()
        if [task["title"] for task in tasks] != ["합성 시설점검"] or store.linked_sources(tasks[0]["id"]):
            raise ValueError("Expected only the separately registered manual task, without a notice link")
        for page, (_, data) in enumerate(source["images"], 1):
            expected = QImage(str(originals / f"notice-page-{page}.png"))
            if pixels(QImage.fromData(data)) != pixels(expected):
                raise ValueError(f"Stored page {page} does not match the original pixels")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("database", type=Path)
    args = parser.parse_args()
    verify(args.database, Path(__file__).resolve().parents[1] / "examples" / "registration")
    print("Reopened EXE database: one pending notice, two ordered original images, memo retained, no receipt or proposals.")
