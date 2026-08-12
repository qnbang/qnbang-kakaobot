#!/usr/bin/env python3
"""GUI-session poll automation agent (never sends ordinary chat replies)."""
from __future__ import annotations

import fcntl
import json
import os
import time

STATE_DIR = os.path.expanduser("~/Library/Application Support/qnbang-kakaobot")
LOCK_PATH = os.path.join(STATE_DIR, "kakao-ui.lock")
STATE_PATH = os.path.join(STATE_DIR, "poll-state.json")


class PollAgentError(RuntimeError):
    pass


def ui_lock():
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    handle = open(LOCK_PATH, "a+")
    fcntl.flock(handle.fileno(), fcntl.LOCK_EX)
    return handle


def load_state() -> dict:
    try:
        with open(STATE_PATH, encoding="utf-8") as fh:
            value = json.load(fh)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def save_state(state: dict) -> None:
    os.makedirs(STATE_DIR, mode=0o700, exist_ok=True)
    temp = STATE_PATH + ".tmp"
    with open(temp, "w", encoding="utf-8") as fh:
        json.dump(state, fh, ensure_ascii=False, indent=2)
    os.replace(temp, STATE_PATH)


def run_once() -> None:
    """Reserved for the poll UI state machine; fail closed until it is wired."""
    with ui_lock():
        state = load_state()
        state["lastProbeAt"] = int(time.time())
        state["lastError"] = "poll UI state machine not deployed"
        save_state(state)
        raise PollAgentError(state["lastError"])


if __name__ == "__main__":
    run_once()
