#!/usr/bin/env python3
"""Dedicated, fail-closed KakaoTalk native-mention automation.

The normal bot sends plain text.  This helper is intentionally separate: it
first resolves a spoken name against the room roster, then prepares a native
KakaoTalk @mention operation. It never presses KakaoTalk's send control.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import subprocess
import sys

from kakao_ui_driver import KakaoUIDriver, KakaoUIError
from kakaobot import resolve_room_name, room_roster
from poll_roster import RosterError, resolve_member


def build_plan(chat_id: int, person: str, message: str) -> dict[str, object]:
    member = resolve_member(room_roster(chat_id), person)
    room_name = resolve_room_name(chat_id)
    if not room_name:
        raise RosterError("방 이름을 찾지 못했어")
    return {
        "chatId": chat_id,
        "room": room_name,
        "member": {"userId": member.user_id, "name": member.display_name,
                   "matchedBy": member.matched_by},
        "message": message,
    }


def type_native_mention(plan: dict[str, object]) -> None:
    """Compose a Unicode-correct @name and message, but never press Enter.

    KakaoTalk's custom editor corrupts Hangul injected through System Events.
    The companion native helper emits a Unicode keyboard event instead. The
    helper never presses Enter, so this function cannot send a chat message.
    """
    driver = KakaoUIDriver()
    driver.open_chat(str(plan["room"]))
    name = plan["member"]["name"]  # type: ignore[index]
    script = '''
tell application id "com.kakao.KakaoTalkMac" to activate
delay 0.5
tell application "System Events"
  tell process "KakaoTalk"
    set frontmost to true
    -- The second scroll area is KakaoTalk's compose area (_NS:37 in AX).
    -- Click it explicitly; otherwise Unicode input can land in chat history.
    click text area 1 of scroll area 2 of window %s
    keystroke "a" using {command down}
    key code 51
  end tell
end tell
''' % json.dumps(str(plan["room"]), ensure_ascii=False)
    result = subprocess.run(["osascript", "-e", script], capture_output=True,
                            text=True, timeout=20)
    if result.returncode:
        raise KakaoUIError(result.stderr.strip() or "멘션 입력 UI 접근 실패")
    helper = Path(__file__).with_name("kakao_unicode_input")
    if not helper.is_file():
        raise KakaoUIError("네이티브 한글 입력기가 아직 빌드되지 않았어")
    typed = subprocess.run([str(helper), "@" + str(name)], capture_output=True,
                           text=True, timeout=10)
    if typed.returncode:
        raise KakaoUIError(typed.stderr.strip() or "네이티브 한글 입력 실패")


def main() -> int:
    parser = argparse.ArgumentParser(description="KakaoTalk @mention compose helper")
    parser.add_argument("--chat-id", required=True, type=int)
    parser.add_argument("--person", required=True, help="예: 준엽이 형")
    parser.add_argument("--message", required=True)
    parser.add_argument("--compose", action="store_true", help="카톡 입력창에 멘션을 작성")
    parser.add_argument("--confirm", default="", help="해석된 정확한 표시 이름")
    args = parser.parse_args()
    try:
        plan = build_plan(args.chat_id, args.person, args.message)
        print(json.dumps(plan, ensure_ascii=False))
        if not args.compose:
            return 0
        member_name = plan["member"]["name"]  # type: ignore[index]
        if args.confirm != member_name:
            raise RosterError("실행하려면 --confirm 에 해석된 정확한 표시 이름을 넣어야 해")
        type_native_mention(plan)
        print("작성 완료: 카카오톡 입력창을 확인한 뒤 사람이 직접 전송하세요.")
        return 0
    except (RosterError, KakaoUIError, subprocess.TimeoutExpired) as exc:
        print(f"중단: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
