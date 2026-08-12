#!/usr/bin/env python3
"""Daily, anonymised content-research digest for the 방구석모각코 room."""

import json
import os
import shlex
import subprocess
import sys
import tempfile
import time
from datetime import datetime
from zoneinfo import ZoneInfo

KAKAOCLI = "/opt/homebrew/bin/kakaocli"
BOT_UID = 444471743
ROOM_ID = 18484167895367455
OPS_ROOM = "큐앤뱅"
OPS_CHAT_ID = 476118632025692
SEOUL = ZoneInfo("Asia/Seoul")
REPORT_ROOT = os.path.expanduser("~/Library/Application Support/qnbang-kakaobot/research/방구석모각코")
MAX_INPUT_CHARS = 24_000
MAX_REPORT_CHARS = 1_450


def load_env(path="~/.kakaobot.env"):
    try:
        with open(os.path.expanduser(path), encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:]
                if "=" in line:
                    key, value = line.split("=", 1)
                    os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    except OSError:
        pass


def query(sql):
    result = subprocess.run(
        [KAKAOCLI, "query", "--db", os.environ["KAKAO_DB"], "--key", os.environ["KAKAO_KEY"], sql],
        capture_output=True, text=True, timeout=60,
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "kakaocli query failed")
    return json.loads(result.stdout)


def recent_messages():
    since = int(time.time()) - 24 * 60 * 60
    rows = query(
        "SELECT authorId, message, sentAt FROM NTChatMessage "
        f"WHERE chatId={ROOM_ID} AND authorId!={BOT_UID} "
        f"AND sentAt>={since} AND type IN (1,26) AND logId<9223372036854775807 "
        "ORDER BY logId ASC LIMIT 1000"
    )
    messages, total, labels = [], 0, {}
    for row in rows:
        author_id, raw_text, sent_at = row
        text = " ".join((raw_text or "").split())[:500]
        if not text:
            continue
        if total + len(text) + 1 > MAX_INPUT_CHARS:
            break
        if author_id not in labels:
            labels[author_id] = f"참여자{len(labels) + 1}"
        messages.append({
            "participant": labels[author_id],
            "time": datetime.fromtimestamp(int(sent_at), SEOUL).strftime("%H:%M"),
            "text": text,
        })
        total += len(text) + 1
    return messages


def generate_report(messages):
    source = "\n".join(f"[{m['time']} {m['participant']}] {m['text']}" for m in messages)
    prompt = """너는 '자동화청년' 콘텐츠 기획 리서처다.
아래는 한 커뮤니티의 최근 24시간 대화 원문이다. 자동화청년 스레드에 바로 발행할
'콘텐츠 후보'를 한국어로 간결하게 정리해.
개인 이름, 닉네임, 연락처, 구체적인 개인 사례, 원문 인용은 절대 쓰지 마.
한 사람의 질문이어도 다른 자동화청년 독자가 궁금해할 법한 실전 FAQ·비교·튜토리얼 소재면 후보로 인정해.
단, 같은 대화에서 나온 자잘한 후속 질문·기능명·제품명은 하나의 큰 콘텐츠 주제로 묶어. 열 개로 쪼개지 마.
앞뒤 맥락을 보고 실제로 설명할 거리(비교 기준, 실행 방법, 대안, 비용 절감, 품질 차이)가 있는 경우만 골라.
맥락 없는 단답, 인사, 개인 일정, 단순 잡담은 제외해. 특정 대화가 '많은 사람이 겪는 문제'라고 과장하지 마.

최대 5개의 후보만 아래 형식으로 써:
- 콘텐츠 제목\n  대화 맥락: 이 주제가 나온 흐름을 익명으로 한 문장\n  발행안: 스레드에서 다룰 핵심 포인트 2~3개

마지막에는 '오늘 바로 발행할 1순위'를 하나만 적어. 후보가 없으면 '오늘은 발행 후보 없음'이라고 답해.
참여자·메시지 수는 제공된 [참여자N] 표기만 세서 써. 추측하지 마. 총 1,300자 이내.

[익명 원문]
""" + source
    command = shlex.split(os.environ.get("LLM_CMD", "codex exec --skip-git-repo-check"))
    model = os.environ.get("LLM_MODEL", "gpt-5.6-luna")
    fd, output_path = tempfile.mkstemp(prefix="qnbang-research-", suffix=".txt")
    os.close(fd)
    try:
        result = subprocess.run(
            command + ["--ephemeral", "-m", model, "--output-last-message", output_path, prompt],
            capture_output=True, text=True, timeout=150,
        )
        if result.returncode:
            raise RuntimeError(result.stderr.strip() or "Codex report generation failed")
        with open(output_path, encoding="utf-8") as f:
            return f.read().strip()[:MAX_REPORT_CHARS]
    finally:
        try:
            os.unlink(output_path)
        except OSError:
            pass


def save_report(date_label, report, count):
    os.makedirs(REPORT_ROOT, mode=0o700, exist_ok=True)
    path = os.path.join(REPORT_ROOT, f"{date_label}.md")
    with open(path, "w", encoding="utf-8") as f:
        f.write(f"# 자동화청년 콘텐츠 신호 리포트 — {date_label}\n\n")
        f.write(f"- 대상: 방구석모각코\n- 분석 범위: 최근 24시간 익명 대화 {count}건\n")
        f.write("- 제외: 이름·닉네임·원문 인용·개인 식별 정보\n\n")
        f.write(report + "\n")
    os.chmod(path, 0o600)
    return path


def send_report(report):
    """Fail closed until the report sender has an exact chatId UI route."""
    message = "📊 자동화청년 콘텐츠 신호 리포트 (방구석모각코, 최근 24시간)\n" + report
    # kakaocli send performs a substring room search.  Do not use it for this
    # scheduled outbound report: a similarly named room already received one.
    raise RuntimeError(
        f"exact chatId sender required; report not sent to chatId={OPS_CHAT_ID} "
        f"({OPS_ROOM}), chars={len(message[:MAX_REPORT_CHARS])}"
    )


def main():
    dry = "--dry" in sys.argv
    load_env()
    date_label = datetime.now(SEOUL).date().isoformat()
    output_path = os.path.join(REPORT_ROOT, f"{date_label}.md")
    if os.path.exists(output_path) and not dry:
        print(f"already reported: {output_path}")
        return
    messages = recent_messages()
    if len(messages) < 3:
        print(f"not enough conversation (messages={len(messages)}); skipped")
        return
    report = generate_report(messages)
    if not report:
        raise RuntimeError("empty report")
    if dry:
        print(report)
        return
    path = save_report(date_label, report, len(messages))
    send_report(report)
    print(f"sent and saved: {path}")


if __name__ == "__main__":
    main()
