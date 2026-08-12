#!/usr/bin/env python3
"""
큐앤뱅 업무서버 모의(mock) — 카톡연동-규격 v1의 /kakao 를 흉내.
진짜 서버(맥미니) 준비 전, 봇 릴레이 파이프라인을 실제로 테스트하기 위한 용도.

- POST /kakao : {키, 방, 글, 글ID} 수신 → {"ok":true,"답장":"..."} 반환
- 공유키 검증(틀리면 401)
- 글ID 중복 시 같은 답장 재반환(중복 기록 방지 흉내)
- 받은 내용을 콘솔에 찍어 확인

실행(맥미니 또는 아무 맥):
    python3 mock_qnb_server.py            # 포트 8080, 키 'test-key'
    PORT=9000 KEY=abc python3 mock_qnb_server.py
"""
import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer

PORT = int(os.environ.get("PORT", "8080"))
KEY = os.environ.get("KEY", "test-key")

_seen = {}   # 글ID -> 답장 (중복 방지 흉내)


def make_reply(bang, gul, gul_id):
    """방 종류별로 그럴듯한 답장 생성(진짜 해석 아님, 데모용)."""
    g = " ".join(gul.split())
    if bang == "일정":
        return f"🗓️ 일정 등록됨: {g}"
    if bang == "지출":
        return f"✅ 지출 기록됨: {g}"
    if bang == "과업":
        return f"📌 과업 접수됨: {g}"
    if bang == "견적서":
        return f"🧾 견적서 생성 대기: {g}"
    return f"접수됨: {g}"


class Handler(BaseHTTPRequestHandler):
    def _send(self, code, obj):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        if self.path.rstrip("/") != "/kakao":
            self._send(404, {"ok": False, "답장": "not found"})
            return
        n = int(self.headers.get("Content-Length", 0))
        try:
            data = json.loads(self.rfile.read(n))
        except json.JSONDecodeError:
            self._send(400, {"ok": False, "답장": "bad json"})
            return

        key = data.get("키")
        bang = data.get("방")
        gul = data.get("글", "")
        gul_id = data.get("글ID", "")
        print(f"[받음] 방={bang} 글ID={gul_id} 글={gul!r}", flush=True)

        if key != KEY:
            print("  → 401 (공유키 불일치)", flush=True)
            self._send(401, {"ok": False, "답장": "인증 실패"})
            return

        if gul_id in _seen:                    # 중복 → 원래 답장 재반환
            print("  → 중복 글ID, 기존 답장 반환", flush=True)
            self._send(200, {"ok": True, "답장": _seen[gul_id]})
            return

        reply = make_reply(bang, gul, gul_id)
        _seen[gul_id] = reply
        print(f"  → 답장: {reply}", flush=True)
        self._send(200, {"ok": True, "답장": reply})

    def log_message(self, *a):
        pass


if __name__ == "__main__":
    print(f"[mock-qnb] http://0.0.0.0:{PORT}/kakao  (키='{KEY}')  대기중…", flush=True)
    HTTPServer(("0.0.0.0", PORT), Handler).serve_forever()
