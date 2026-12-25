"""서버 관리 명령: ``python -m server.admin invite|users|reset-password``. 데이터 폴더는 ``SH_DATA_DIR``(기본 /data)."""
from __future__ import annotations

import argparse
import getpass
import os
from pathlib import Path
import sys
import time

from .store import INVITE_DAYS, AccountError, ServerStore


def _parser():
    parser = argparse.ArgumentParser(prog="python -m server.admin", description="ScheduleHelper 동기화 서버 관리")
    commands = parser.add_subparsers(dest="command", required=True)
    invite = commands.add_parser("invite", help="1회용 초대 코드를 만듭니다")
    invite.add_argument("--days", type=int, default=INVITE_DAYS, help=f"유효 기간(일, 기본 {INVITE_DAYS})")
    invite.add_argument("--note", help="누구에게 주는 코드인지 메모")
    commands.add_parser("users", help="아이디 목록을 봅니다")
    reset = commands.add_parser("reset-password", help="비밀번호를 새로 정합니다")
    reset.add_argument("username")
    return parser


def main(argv=None, *, data_dir=None, prompt=getpass.getpass, out=None, err=None) -> int:
    out, err = out or sys.stdout, err or sys.stderr
    args = _parser().parse_args(argv)
    root = Path(data_dir or os.environ.get("SH_DATA_DIR") or "/data")
    if not (root / "server.sqlite3").is_file():  # 엉뚱한 폴더에 새 DB를 만들지 않는다
        print(f"서버 데이터가 없습니다: {root} (SH_DATA_DIR를 확인하세요)", file=err)
        return 1
    store = ServerStore(root)
    if args.command == "invite":
        if not 1 <= args.days <= 365:
            print("--days는 1~365 사이여야 합니다.", file=err)
            return 2
        code, expires = store.create_invite(args.days, args.note)
        print(f"초대 코드: {code}", file=out)
        print(f"만료(UTC): {time.strftime('%Y-%m-%d %H:%M', time.gmtime(expires))}", file=out)
    elif args.command == "users":
        users = store.users()
        for user in users:
            print(f"{user['username']}\t{user['created_utc']}", file=out)
        if not users:
            print("아이디가 없습니다.", file=out)
    else:
        if not store.account_username_exists(args.username):
            print("그런 아이디가 없습니다.", file=err)
            return 1
        password = prompt("새 비밀번호: ")
        if password != prompt("새 비밀번호 확인: "):
            print("두 비밀번호가 다릅니다.", file=err)
            return 1
        try:
            store.reset_password(args.username, password)
        except AccountError as error:
            print(str(error), file=err)
            return 1
        print("비밀번호를 바꿨습니다. 이미 연결된 기기는 그대로 연결되어 있습니다.", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
