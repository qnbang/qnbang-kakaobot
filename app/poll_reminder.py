#!/usr/bin/env python3
"""Name-free KakaoTalk poll reminder calculation.

This intentionally needs only the aggregate voter count shown in KakaoTalk's
result card. It never guesses names and never sends by itself.
"""
from __future__ import annotations

import argparse

from kakaobot import BOT_UID, room_roster
from poll_roster import RosterError


def missing_count(members: dict[int, str], voter_count: int) -> int:
    if voter_count < 0:
        raise RosterError("참여 인원은 0 이상이어야 해")
    humans = [uid for uid in members if uid != BOT_UID]
    if voter_count > len(humans):
        raise RosterError("투표 참여 인원이 방 사람 수보다 많아")
    return len(humans) - voter_count


def reminder_text(missing: int) -> str | None:
    if missing == 0:
        return None
    return f"아직 투표 안 하신 형님들 투표 부탁드립니다!!!!\n{missing}명 안 했습니다"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--chat-id", type=int, required=True)
    parser.add_argument("--voters", type=int, required=True)
    args = parser.parse_args()
    missing = missing_count(room_roster(args.chat_id), args.voters)
    print(reminder_text(missing) or "모두 투표에 참여했습니다.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
