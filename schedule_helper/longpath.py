"""Open files the user picked: long Windows paths and plain Korean reasons."""
import os

OPEN_FAILED = "파일을 열 수 없습니다. 경로와 권한을 확인하세요."


def extended(path):
    text = os.path.abspath(os.fspath(path))
    if os.name != "nt" or len(text) < 240 or text.startswith("\\\\?\\"):
        return text
    return "\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text
