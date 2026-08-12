"""Resilient, read-first KakaoTalk macOS UI driver.

The driver centralizes UI discovery, retries and diagnostics. Poll creation and
voter extraction are intentionally exposed as separate operations so the bot
can dry-run each action before it changes a chat.
"""
from __future__ import annotations

import subprocess
import time


class KakaoUIError(RuntimeError):
    pass


class KakaoUIDriver:
    bundle_id = "com.kakao.KakaoTalkMac"

    def _osascript(self, script: str, timeout: int = 20) -> str:
        result = subprocess.run(["osascript", "-e", script], capture_output=True,
                                text=True, timeout=timeout)
        if result.returncode:
            raise KakaoUIError(result.stderr.strip() or "KakaoTalk UI 접근 실패")
        return result.stdout.strip()

    def activate(self) -> None:
        self._osascript(f'tell application id "{self.bundle_id}" to activate')

    def windows(self) -> list[str]:
        output = self._osascript(
            'tell application "System Events" to tell process "KakaoTalk" '
            'to get name of every window'
        )
        return [item.strip() for item in output.split(",") if item.strip()]

    def wait_for_window(self, name: str, attempts: int = 8) -> bool:
        for _ in range(attempts):
            if name in self.windows():
                return True
            time.sleep(0.5)
        return False

    def status(self) -> dict[str, object]:
        self.activate()
        return {"windows": self.windows()}

    def open_chat(self, room_name: str, attempts: int = 3) -> None:
        """Open a chat through the existing, proven kakaocli UI navigator.

        `inspect --open-chat` performs no message entry or send.  We verify the
        resulting window ourselves because KakaoTalk sometimes drops an AX call.
        """
        self.activate()
        for _ in range(attempts):
            if room_name in self.windows():
                return
            subprocess.run(
                ["/opt/homebrew/bin/kakaocli", "inspect", "--open-chat", room_name, "--depth", "0"],
                capture_output=True,
                text=True,
                timeout=20,
            )
            if self.wait_for_window(room_name, attempts=4):
                return
        raise KakaoUIError(f"채팅방을 열지 못했어: {room_name}")
