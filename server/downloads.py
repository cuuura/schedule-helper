"""앱 내려받기 페이지(/, /download). PC 설치 파일은 GitHub 최신 릴리즈로, 안드로이드 APK는 서버 데이터 폴더의 downloads/에서 준다."""
from __future__ import annotations

from datetime import datetime, timezone
import html
from pathlib import Path

from fastapi import HTTPException
from fastapi.responses import FileResponse, HTMLResponse

from server.version import SERVER_VERSION

RELEASES = "https://github.com/cuuura/schedule-helper/releases"
# (설명, 파일 이름, 암호 필요). 이름은 .github/workflows/python-desktop.yml이 올리는 릴리즈 파일과 같아야 한다.
PC_FILES = (
    ("업무 비서 설치 파일", "ScheduleHelper-Python-Setup.exe", False),
    ("업무 비서 포터블(zip, 설치 없이 실행)", "ScheduleHelper-Python-Portable.zip", False),
    ("업무 비서 초롱 설치 파일", "ScheduleHelper-Python-Setup-Chorong.exe", True),
    ("업무 비서 초롱 포터블(zip)", "ScheduleHelper-Python-Portable-Chorong.zip", True),
)
LOCKED = "<span class=\"tag\">암호 필요</span>"
APK_TYPE = "application/vnd.android.package-archive"
_HEADERS = {"Cache-Control": "no-store", "X-Frame-Options": "DENY", "X-Content-Type-Options": "nosniff",
            "Referrer-Policy": "no-referrer", "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'"}
_STYLE = """body{margin:0;background:#f4f5f7;color:#1c2330;font:16px/1.6 system-ui,'Malgun Gothic',sans-serif;word-break:keep-all;overflow-wrap:anywhere}
main{max-width:40rem;margin:2rem auto;padding:1.5rem 2rem;background:#fff;border:1px solid #d9dde3;border-radius:12px}
h1{font-size:1.4rem;margin:0 0 .3rem}h2{font-size:1.1rem;margin:1.6rem 0 .6rem}ul{list-style:none;padding:0;margin:0}
li{display:flex;justify-content:space-between;align-items:center;gap:1rem;padding:.7rem 0;border-top:1px solid #e6e9ee}
a.btn{flex:none;padding:.4rem 1rem;border-radius:8px;background:#2563a6;color:#fff;text-decoration:none}
.note{color:#5b6675;font-size:.9rem}.tag{font-size:.8rem;color:#8a4b00;margin-left:.4rem}
@media (prefers-color-scheme: dark){:root{color-scheme:dark}body{background:#121a24;color:#e3eaf3}
main{background:#1a2533;border-color:#2c3a4c}li{border-color:#2c3a4c}a{color:#8cbcf0}a.btn{background:#336fb0;color:#fff}
.note{color:#9aabbf}.tag{color:#ffcd7a}}"""


def apk_files(folder):
    """downloads 폴더의 .apk 파일(이름순). 폴더가 없으면 빈 목록."""
    try:
        return sorted((p for p in Path(folder).iterdir() if p.is_file() and p.suffix.lower() == ".apk"), key=lambda p: ("chorong" in p.name.lower(), p.name))
    except OSError:
        return []


def _size(path):
    return f"{path.stat().st_size / 1024 / 1024:.1f}MB"


def _date(path):
    return datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).astimezone().strftime("%Y-%m-%d")


def _label(name):
    return "업무 비서 초롱" if "chorong" in name.lower() else "업무 비서"


def page(folder):
    pcs = "".join(
        f"<li><span>{html.escape(label)}{LOCKED if locked else ''}</span>"
        f"<a class=\"btn\" href=\"{RELEASES}/latest/download/{name}\">내려받기</a></li>"
        for label, name, locked in PC_FILES)
    apks = apk_files(folder)
    if apks:
        android = "<ul>" + "".join(
            f"<li><span>{_label(p.name)} <span class=\"note\">{html.escape(p.name)} · {_size(p)} · {_date(p)}</span></span>"
            f"<a class=\"btn\" href=\"/download/{html.escape(p.name)}\">내려받기</a></li>" for p in apks) + "</ul>"
    else:
        android = "<p class=\"note\">아직 올려 둔 안드로이드 설치 파일이 없습니다. 관리자에게 문의해 주세요.</p>"
    body = (
        "<h1>업무 비서 내려받기</h1>"
        f"<p class=\"note\">PC에서 일정을 관리하고 휴대폰으로 확인하는 업무 비서입니다. 서버 버전 {html.escape(SERVER_VERSION)}</p>"
        "<h2>PC (Windows 10·11)</h2>"
        f"<ul>{pcs}</ul>"
        f"<p class=\"note\">GitHub의 최신 릴리즈에서 받습니다. 이전 버전과 변경 내역은 <a href=\"{RELEASES}\">릴리즈 목록</a>에 있습니다. "
        "코드 서명이 없어 Windows가 경고하면 [추가 정보] › [실행]을 누르세요. 초롱 판은 관리자에게 받은 암호가 있어야 설치·압축 해제됩니다.</p>"
        "<h2>안드로이드 (Android 10 이상)</h2>"
        f"{android}"
        "<p class=\"note\">Play 스토어 밖에서 받은 앱이라 설치할 때 '출처를 알 수 없는 앱 설치'를 허용해야 합니다. "
        "설치한 뒤 PC 앱의 설정 › 서버·휴대폰 연결에서 QR 코드로 연결하세요.</p>")
    return HTMLResponse(
        "<!doctype html><html lang=\"ko\"><head><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>업무 비서 내려받기</title><style>{_STYLE}</style></head><body><main>{body}</main></body></html>",
        headers=_HEADERS)


def install(app, data_dir):
    folder = Path(data_dir) / "downloads"

    def download_page():
        return page(folder)

    def download_file(name: str):
        match = next((p for p in apk_files(folder) if p.name == name), None)
        if match is None:
            raise HTTPException(404, "파일이 없습니다.")
        return FileResponse(match, media_type=APK_TYPE, filename=match.name, headers={"Cache-Control": "no-cache"})

    for path in ("/", "/download"):
        app.add_api_route(path, download_page, methods=["GET"], response_model=None, include_in_schema=False)
    app.add_api_route("/download/{name}", download_file, methods=["GET", "HEAD"], response_model=None, include_in_schema=False)
