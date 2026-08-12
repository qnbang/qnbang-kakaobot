#!/usr/bin/env python3
"""
카카오톡 @멘션 트리거 AI 응답봇 (봇 계정 = 큐앤뱅, userId 444471743).

동작:
  공짜맨(및 지정 방들) 폴링 → 봇을 @멘션한 새 메시지 감지
  → OpenAI(GPT)로 답변 생성 → kakaocli send 로 봇이 답장.

동시성 안전장치:
  - 단일 프로세스 단일 루프 = 전송이 자연히 직렬화(동시 send 없음)
  - 전송 간 쿨다운(SEND_COOLDOWN)으로 도배/포커스충돌 방지
  - 봇 자신(BOT_UID) 메시지는 무시 → 무한루프 차단
  - high-water logId 파일 저장 → 재시작해도 같은 멘션 재응답 안 함
  - sentinel(INT64_MAX) 행 제외

읽기: ~/.kakaobot.env 의 KAKAO_DB / KAKAO_KEY 사용 (kakaocli query)
전송: kakaocli send "<방이름>" "<메시지>"  (UI 자동화 → 실행 시 카톡 앞으로 나옴)

실행:
  source ~/.kakaobot.env
  python3 ~/Desktop/코덱스/services/qnbang-kakaobot/app/kakaobot.py            # 라이브 (현재시점 이후 멘션부터 응답)
  python3 ~/Desktop/코덱스/services/qnbang-kakaobot/app/kakaobot.py --backfill # 시작 시 밀린 미응답 멘션도 처리
  python3 ~/Desktop/코덱스/services/qnbang-kakaobot/app/kakaobot.py --dry      # 답변 생성까지만, 실제 전송 안 함
"""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

from poll_roster import RosterError, member_ids, nonparticipants


def _load_env_file(path="~/.kakaobot.env"):
    """~/.kakaobot.env 의 export KEY="val" 을 읽어 os.environ 에 주입(기존값 우선).
    launchd/nohup 등 'source' 없이 실행돼도 KAKAO_DB/KEY 등을 확보."""
    try:
        with open(os.path.expanduser(path)) as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("export "):
                    line = line[7:]
                if "=" in line:
                    k, v = line.split("=", 1)
                    os.environ.setdefault(k.strip(), v.strip().strip('"').strip("'"))
    except OSError:
        pass


_load_env_file()

KAKAOCLI = "/opt/homebrew/bin/kakaocli"
EXACT_COMPOSE_HELPER = os.path.join(os.path.dirname(__file__), "kakao_ax_mention")
# 답변 생성 = OpenAI Codex CLI (ChatGPT 로그인, API키 불필요). env로 조절:
#   LLM_CMD       : 기본 실행 커맨드 (다른 CLI로 교체 가능; 예 "claude -p")
#   LLM_MODEL     : 모델명 (codex -m; 비면 codex 기본)
#   LLM_REASONING : 추론강도 minimal/low/medium/high (낮을수록 빠름; 비면 기본)
#   LLM_OUTFILE   : "1"=codex -o <파일>로 최종답변만 수신(권장), ""=stdout에서 읽기
LLM_CMD = os.environ.get("LLM_CMD", "codex exec --skip-git-repo-check")
LLM_MODEL = os.environ.get("LLM_MODEL", "gpt-5.6-luna")
LLM_REASONING = os.environ.get("LLM_REASONING", "")
LLM_OUTFILE = os.environ.get("LLM_OUTFILE", "1")
BOT_UID = 444471743
SENTINEL = 9223372036854775807          # sync 버그 유발 sentinel 행 제외용
DB = os.environ.get("KAKAO_DB", "")
KEY = os.environ.get("KAKAO_KEY", "")

# 감시할 방. None = 봇이 들어있는 모든 방에서 호출에 응답.
# 특정 방만 원하면 chatId 집합으로: MONITOR_CHATS = {464990371297073}
MONITOR_CHATS = None

POLL_INTERVAL = 1.0      # 폴링 주기(초)
HEARTBEAT_SEC = 300      # 생존 로그 주기(초). 0=끄기
WATCH_SEC = 30           # 카톡 앱 생존 체크 주기(초). 0=끄기 (꺼지면 자동 재실행)
COMMAND_PREFIX = "!"     # 명령어 접두사 (!검색, !요약 …)
OPS_CHAT = 476118632025692   # "큐앤뱅" 운영/관제 방 chatId (알림·관리기능 대상)
# 일반 잡담·질문·답장에는 절대 끼어들지 않는다. 실제 @멘션 또는 아래
# 호칭으로 직접 부른 경우에만 답한다.
GLOBAL_CALL_TERMS = ("앤뱅", "꼬붕", "막내")
MAVERICKS_CHAT = 424910504299769
MAVERICKS_STYLE_CHATS = {MAVERICKS_CHAT, 476600429573998}
SCHEDULE_DATE_RE = re.compile(
    r"(?:\d{2,4}년\s*)?\d{1,2}월\s*\d{1,2}일|\b\d{1,2}/\d{1,2}\b|(?:오늘|내일|모레)"
)
SCHEDULE_WORDS = ("미팅", "회의")

# ── 큐앤뱅 업무서버 릴레이 (카톡연동-규격 v1) ──────────────────────────────
# 서버가 해석·기록을 다 하므로 봇은 원문 그대로 POST하고 답장을 그대로 출력만.
QNB_SERVER_URL = os.environ.get("QNB_SERVER_URL", "")  # Tailscale 사설주소 (예: http://100.x.x.x:8080)
QNB_SHARE_KEY = os.environ.get("QNB_SHARE_KEY", "")    # 공유키 (별도 전달, 틀리면 401)
QNB_TIMEOUT = 90                                        # 견적서 등 수십초 걸림
BANG_PREFIXES = ("지출", "과업", "일정", "견적서")       # §3 방 값
# 릴레이 대상 방 지정:
#   전용방 : chatId -> 고정 방값   (그 방 모든 글이 해당 방값으로 전송)
#   접두어방: chatId -> "*"        (글 앞 '지출)'/'과업)'… 접두어로 방 결정)
# 규격 §7: 처음엔 '지출' 전용방 하나만 연결해 며칠 써보고 확장.
RELAY_ROOMS = {}   # 예: {지출방chatId: "지출"}  또는  {476118632025692: "*"}
SEND_COOLDOWN = 3.0      # 전송 사이 최소 간격(초)
LLM_TIMEOUT = 120        # LLM 응답 타임아웃(초)
MAX_REPLY_LEN = 1500     # 답변 길이 상한(카톡 도배/과다전송 방지)
CONTEXT_MSGS = 60        # 답변 시 참고할 방 최근 메시지 수
CONTEXT_CHARS = 8000     # 대화 맥락 총 길이 상한(Codex 입력 과다 방지)
MSG_TRUNC = 500          # 메시지 1건당 표시 길이 상한
HW_FILE = os.path.expanduser("~/.kakaobot_hw")
LEARNING_ROOT = os.path.expanduser("~/Library/Application Support/qnbang-kakaobot/learning")
LEARNING_STATE_FILE = os.path.join(LEARNING_ROOT, "rooms.json")
LEARNING_MAX_MEMORY_CHARS = 4000
INVITE_STATE_FILE = os.path.expanduser(
    "~/Library/Application Support/qnbang-kakaobot/invited-rooms.json"
)
INVITE_GREETING = "안녕하세요, 막내봇입니다.\n필요한 게 있으시면 말씀주세요.\n잘 부탁드립니다!"

DRY = "--dry" in sys.argv
BACKFILL = "--backfill" in sys.argv

# 봇 페르소나(원하는 대로 수정)
PERSONA = (
    "너는 카카오톡 단톡방에서 활동하는 AI 어시스턴트 '꼬붕1호'야. "
    "누군가 너를 @멘션하며 말을 걸었어. 필요하면 아래 제공된 '방 최근 대화'를 "
    "참고해서(예: 요약, 결론 정리, 지난 내용 질문) 답하고, 대화와 무관한 질문이면 "
    "그냥 답하면 돼. 한국어로 자연스럽고 간결하게(길면 안 좋아, 핵심 위주로) 답해줘. "
    "카톡 채팅이니 과한 마크다운은 피하고 말투는 친근하게."
)


def log(*a):
    print(f"[{time.strftime('%H:%M:%S')}]", *a, flush=True)


def _learning_state():
    """방별 학습의 옵트인 상태. 없거나 깨진 파일은 안전하게 빈 상태로 취급."""
    try:
        with open(LEARNING_STATE_FILE, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_learning_state(state):
    os.makedirs(LEARNING_ROOT, mode=0o700, exist_ok=True)
    fd, temp_path = tempfile.mkstemp(prefix="rooms-", suffix=".tmp", dir=LEARNING_ROOT)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2)
        os.replace(temp_path, LEARNING_STATE_FILE)
    finally:
        if os.path.exists(temp_path):
            os.unlink(temp_path)


def _room_learning_dir(chat_id):
    return os.path.join(LEARNING_ROOT, "rooms", str(int(chat_id)))


def learning_enabled(chat_id):
    return bool(_learning_state().get(str(int(chat_id)), {}).get("enabled"))


def room_memory(chat_id):
    try:
        with open(os.path.join(_room_learning_dir(chat_id), "memory.md"), encoding="utf-8") as f:
            text = f.read().strip()
    except OSError:
        return ""
    return text[-LEARNING_MAX_MEMORY_CHARS:]


def capture_learning(chat_id, author_id, text, log_id):
    """동의한 방만 원문을 방별 JSONL에 추가한다. 봇의 답변은 저장하지 않는다."""
    if not learning_enabled(chat_id) or int(author_id) == BOT_UID or not text:
        return
    room_dir = _room_learning_dir(chat_id)
    os.makedirs(room_dir, mode=0o700, exist_ok=True)
    record = {"logId": int(log_id), "authorId": int(author_id), "text": text[:2000], "at": int(time.time())}
    with open(os.path.join(room_dir, "messages.jsonl"), "a", encoding="utf-8") as f:
        f.write(json.dumps(record, ensure_ascii=False) + "\n")


def set_learning(chat_id, enabled):
    state = _learning_state()
    key = str(int(chat_id))
    item = state.setdefault(key, {})
    item["enabled"] = enabled
    item["updatedAt"] = int(time.time())
    _save_learning_state(state)


def append_memory(chat_id, text):
    room_dir = _room_learning_dir(chat_id)
    os.makedirs(room_dir, mode=0o700, exist_ok=True)
    path = os.path.join(room_dir, "memory.md")
    with open(path, "a", encoding="utf-8") as f:
        f.write("- " + " ".join(text.split())[:1000] + "\n")


def kquery(sql):
    """kakaocli query 실행 → 파싱된 [[...]] 리스트 반환."""
    out = subprocess.run(
        [KAKAOCLI, "query", "--db", DB, "--key", KEY, sql],
        capture_output=True, text=True, timeout=60,
    )
    if out.returncode != 0:
        log("query 오류:", out.stderr.strip()[:200])
        return []
    try:
        return json.loads(out.stdout)
    except json.JSONDecodeError:
        return []


def kakao_ui_windows():
    """macOS 접근성으로 현재 보이는 카카오톡 창 이름을 읽는다(전송 없음)."""
    script = ('tell application "System Events" to tell process "KakaoTalk" '
              'to get name of every window')
    out = subprocess.run(["osascript", "-e", script], capture_output=True,
                         text=True, timeout=20)
    if out.returncode:
        return []
    return [name.strip() for name in out.stdout.split(",") if name.strip()]


def resolve_room_name(chat_id):
    """chatId → 방 표시이름 (send 대상). 그룹/1:1/오픈챗 모두 대응."""
    rows = kquery(
        "SELECT COALESCE(NULLIF(r.chatName,''), NULLIF(o.linkName,''), "
        "NULLIF(m.content,''), NULLIF(u.friendNickName,''), "
        "NULLIF(u.displayName,''), NULLIF(u.nickName,'')) "
        "FROM NTChatRoom r "
        "LEFT JOIN NTOpenLink o ON r.linkId=o.linkId "
        "LEFT JOIN NTChatMeta m ON m.chatId=r.chatId AND m.type=3 "
        "LEFT JOIN NTUser u ON u.userId=r.directChatMemberUserId AND u.linkId=0 "
        f"WHERE r.chatId={chat_id} LIMIT 1"
    )
    if rows and rows[0] and rows[0][0]:
        return rows[0][0]
    return None


def _load_invite_state():
    try:
        with open(INVITE_STATE_FILE, encoding="utf-8") as f:
            value = json.load(f)
        return value if isinstance(value, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save_invite_state(state):
    os.makedirs(os.path.dirname(INVITE_STATE_FILE), mode=0o700, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix="invited-rooms-", suffix=".tmp",
                                     dir=os.path.dirname(INVITE_STATE_FILE))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False)
        os.replace(temporary, INVITE_STATE_FILE)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def check_new_group_invites():
    """Detect rooms added after this feature was enabled and greet once.

    The first probe only creates a baseline: existing rooms must never receive
    a retroactive greeting.  A name is sent only when it is the sole active
    group-room name containing that text, since kakaocli itself searches by
    substring and must not be allowed to choose a similarly named room.
    """
    rows = kquery(
        "SELECT r.chatId, COALESCE(NULLIF(r.chatName,''), NULLIF(m.content,'')) "
        "FROM NTChatRoom r "
        "LEFT JOIN NTChatMeta m ON m.chatId=r.chatId AND m.type=3 "
        "WHERE r.hidden=0 AND r.activeMembersCount>=3"
    )
    rooms = {str(int(chat_id)): str(name).strip() for chat_id, name in rows if name}
    state = _load_invite_state()
    known = set(state.get("known", []))
    if not known:
        state["known"] = sorted(rooms)
        _save_invite_state(state)
        log(f"새 방 인사 기준선 저장: {len(rooms)}개 방")
        return

    new_ids = sorted(set(rooms) - known)
    if not new_ids:
        return
    known.update(new_ids)             # 서비스 재시작에도 중복 인사 방지
    state["known"] = sorted(known)
    _save_invite_state(state)

    for chat_id in new_ids:
        room_name = rooms[chat_id]
        quoted = room_name.replace("'", "''")
        matches = kquery(
            "SELECT COUNT(*) FROM NTChatRoom r "
            "LEFT JOIN NTChatMeta m ON m.chatId=r.chatId AND m.type=3 "
            "WHERE r.hidden=0 AND r.activeMembersCount>=3 AND "
            f"COALESCE(NULLIF(r.chatName,''), NULLIF(m.content,'')) LIKE '%{quoted}%'"
        )
        if not matches or int(matches[0][0]) != 1:
            log(f"새 방 인사 보류(chatId={chat_id}): 이름 충돌 '{room_name}'")
            continue
        ok = send(int(chat_id), room_name, INVITE_GREETING)
        log(f"새 방 인사(chatId={chat_id}, room={room_name}): "
            + ("성공" if ok else "실패"))


def room_roster(chat_id):
    """DB의 멤버 plist를 이름 목록으로 복원한다. 검증 실패 시 안전하게 중단."""
    rows = kquery(
        "SELECT activeMembersCount, hex(displayMemberIds) FROM NTChatRoom "
        f"WHERE chatId={int(chat_id)} LIMIT 1"
    )
    if not rows:
        raise RosterError("방 멤버 정보를 찾지 못했어")
    active_count, hex_blob = rows[0]
    try:
        ids = member_ids(bytes.fromhex(hex_blob or ""))
    except ValueError as exc:
        raise RosterError("방 멤버 데이터가 손상됐어") from exc
    if BOT_UID not in ids:
        ids.append(BOT_UID)
    if len(set(ids)) != int(active_count):
        raise RosterError("방 멤버 수가 현재 상태와 달라서 알림을 보류했어")
    if not ids:
        return {}
    csv = ",".join(str(member_id) for member_id in ids)
    names = kquery(
        "SELECT userId, COALESCE(NULLIF(friendNickName,''), NULLIF(displayName,''), "
        "NULLIF(nickName,''), CAST(userId AS TEXT)) FROM NTUser "
        f"WHERE linkId=0 AND userId IN ({csv})"
    )
    roster = {int(user_id): name for user_id, name in names if name}
    if len(roster) != len(set(ids)):
        raise RosterError("일부 방 멤버 이름을 해석하지 못했어")
    return roster


def reply_to_bot(attachment):
    """봇 메시지에 대한 '답장(reply)'이면 원본 attachment dict 반환, 아니면 None."""
    if not attachment:
        return None
    try:
        data = json.loads(attachment)
    except json.JSONDecodeError:
        return None
    if "src_logId" in data and int(data.get("src_userId", 0)) == BOT_UID:
        return data
    return None


def strip_mentions(message, mentions):
    """message 에서 '@이름' 멘션 토큰 제거 후 본문만 반환."""
    spans = []
    for m in mentions:
        L = int(m.get("len", 0))
        for pos in m.get("at", []):
            start = max(0, int(pos) - 1)   # '@' 포함
            spans.append((start, int(pos) + L))
    for s, e in sorted(spans, reverse=True):
        message = message[:s] + message[e:]
    return " ".join(message.split()).strip()


def mentions_bot(attachment):
    """attachment JSON 에 봇 멘션이 있으면 mentions 리스트 반환, 없으면 None."""
    if not attachment:
        return None
    try:
        data = json.loads(attachment)
    except json.JSONDecodeError:
        return None
    ms = data.get("mentions")
    if not ms:
        return None
    if any(int(x.get("user_id", 0)) == BOT_UID for x in ms):
        return ms
    return None


def _fmt_time(unix_s):
    try:
        return time.strftime("%m/%d %H:%M", time.localtime(int(unix_s)))
    except (ValueError, OSError):
        return "?"


def looks_like_directed_request(text):
    """공짜맨 방에서 질문·요청·호칭 호출에만 멘션 없이 반응한다."""
    normalized = " ".join((text or "").split()).lower()
    if not normalized:
        return False
    if "?" in normalized or "？" in normalized:
        return True
    if any(name in normalized for name in ("막내야", "앤뱅아", "엔뱅아", "꼬붕아", "꼬붕1호")):
        return True
    endings = ("뭐야", "뭐임", "뭔데", "왜", "어떻게", "언제", "어디", "누구",
               "가능해", "알려줘", "있어", "없어", "맞아", "맞나요", "인가요",
               "해줘", "해라", "해봐", "해봐라", "해주라", "해주시게", "해", "줘",
               "찾아줘", "보내줘", "정리해줘", "만들어줘", "확인해줘")
    return normalized.endswith(endings)


def fetch_transcript(chat_id, limit=None, since_ts=None):
    """방 대화를 '이름: 메시지' 트랜스크립트(시간순)로. since_ts 이후만/최대 limit개."""
    limit = limit or CONTEXT_MSGS
    tw = f"AND m.sentAt >= {int(since_ts)}" if since_ts else ""
    rows = kquery(
        "SELECT COALESCE(NULLIF(u.friendNickName,''), NULLIF(u.displayName,''), "
        "NULLIF(u.nickName,''), CAST(m.authorId AS TEXT)) AS name, m.message "
        "FROM NTChatMessage m "
        "LEFT JOIN NTUser u ON u.userId=m.authorId AND u.linkId=0 "
        f"WHERE m.chatId={chat_id} AND m.type IN (1,26) AND m.logId < {SENTINEL} {tw} "
        f"ORDER BY m.logId DESC LIMIT {limit}"
    )
    lines = []
    for name, message in reversed(rows):          # 오래된 → 최신 순
        text = " ".join((message or "").split())
        if len(text) > MSG_TRUNC:
            text = text[:MSG_TRUNC] + "…"
        if text:
            lines.append(f"{name}: {text}")
    transcript = "\n".join(lines)
    if len(transcript) > CONTEXT_CHARS:           # 뒤쪽(최신) 우선 보존
        transcript = "…\n" + transcript[-CONTEXT_CHARS:]
    return transcript


def build_context(chat_id):
    """멘션/답장 응답용 방 최근 대화 맥락."""
    recent = fetch_transcript(chat_id)
    style = ""
    if chat_id in MAVERICKS_STYLE_CHATS:
        style = ("[매버릭스 말투 규칙] 이 방 사람은 모두 '형님들'로 부르고, "
                 "반말·'너' 호칭은 쓰지 마. 막내답게 짧고 공손하게 답해.\n\n")
    memory = room_memory(chat_id)
    if not memory:
        return style + recent
    return style + f"[이 방의 저장된 기억 — 사실로 재확인하지 말고 참고만 할 것]\n{memory}\n\n[방 최근 대화]\n{recent}"


def follows_bot_message(chat_id, log_id):
    """매버릭스방에서 최근 대화 흐름이 봇에게 이어진 경우를 잡는다."""
    rows = kquery(
        # NTChatMessage records the sender in authorId (not userId).
        # Querying userId silently made every follow-up check fail.
        "SELECT authorId FROM NTChatMessage "
        f"WHERE chatId={int(chat_id)} AND logId<{int(log_id)} "
        "ORDER BY logId DESC LIMIT 4"
    )
    return any(int(row[0]) == BOT_UID for row in rows)


def ask_llm(question, context=""):
    """LLM CLI로 답변 생성. 실패 시 None."""
    ctx = f"[방 최근 대화]\n{context}\n\n" if context else ""
    prompt = f"{PERSONA}\n\n{ctx}[사용자 질문]\n{question}"
    argv = shlex.split(LLM_CMD)
    if LLM_MODEL:
        argv += ["--model", LLM_MODEL]
    if LLM_REASONING:
        argv += ["-c", f"model_reasoning_effort={LLM_REASONING}"]
    outpath = None
    if LLM_OUTFILE:
        fd, outpath = tempfile.mkstemp(prefix="kbot_", suffix=".txt")
        os.close(fd)
        argv += ["-o", outpath]
    argv += [prompt]
    try:
        out = subprocess.run(
            argv, capture_output=True, text=True, timeout=LLM_TIMEOUT,
            stdin=subprocess.DEVNULL,
        )
        if out.returncode != 0:
            log("LLM 오류:", (out.stderr.strip() or out.stdout.strip())[:200])
            return None
        if outpath:
            with open(outpath) as f:
                reply = f.read().strip()
        else:
            reply = out.stdout.strip()
        return reply[:MAX_REPLY_LEN] if reply else None
    except FileNotFoundError:
        log(f"LLM CLI 없음: '{argv[0]}' — 설치/경로 확인 필요")
        return None
    except subprocess.TimeoutExpired:
        log("LLM 타임아웃")
        return None
    finally:
        if outpath and os.path.exists(outpath):
            try:
                os.remove(outpath)
            except OSError:
                pass


def _strict_room_match(chat_id, room_name):
    """Return True only when the target is the sole matching Kakao room.

    kakaocli's send command performs substring matching, so it is deliberately
    not used for outbound messages.  A similarly named room makes this check
    fail closed rather than risking a mis-send.
    """
    safe = room_name.replace("'", "''")
    rows = kquery(
        "SELECT r.chatId, COALESCE(NULLIF(r.chatName,''), NULLIF(o.linkName,''), "
        "NULLIF(m.content,''), NULLIF(u.friendNickName,''), "
        "NULLIF(u.displayName,''), NULLIF(u.nickName,'')) "
        "FROM NTChatRoom r "
        "LEFT JOIN NTOpenLink o ON r.linkId=o.linkId "
        "LEFT JOIN NTChatMeta m ON m.chatId=r.chatId AND m.type=3 "
        "LEFT JOIN NTUser u ON u.userId=r.directChatMemberUserId AND u.linkId=0 "
        "WHERE r.hidden=0 AND COALESCE(NULLIF(r.chatName,''), NULLIF(o.linkName,''), "
        "NULLIF(m.content,''), NULLIF(u.friendNickName,''), NULLIF(u.displayName,''), "
        f"NULLIF(u.nickName,'')) LIKE '%{safe}%'"
    )
    matches = [(int(found_id), str(found_name)) for found_id, found_name in rows
               if found_name]
    # The chatId must resolve to this exact display name.  Unlike the old
    # sender, a similarly named room is permitted here: the UI step below
    # searches the full name and then verifies the opened window title.
    return any(match == (int(chat_id), room_name) for match in matches)


def _open_exact_room(room_name):
    """Open through Kakao's chat-list search, then prove the exact title.

    We intentionally do not call ``kakaocli send``: it picks a substring
    result.  Search is allowed to fail; a non-exact title always aborts before
    any text is composed.
    """
    if room_name in kakao_ui_windows():
        return True
    room_literal = json.dumps(room_name, ensure_ascii=False)
    script = (
        'tell application id "com.kakao.KakaoTalkMac" to activate\n'
        'delay 0.3\n'
        'tell application "System Events" to tell process "KakaoTalk"\n'
        'set frontmost to true\n'
        '-- ⌘2 returns to the chat-list window before searching.\n'
        'key code 19 using {command down}\n'
        'delay 0.4\n'
        'if not (exists text field 1 of window 1) then error "CHAT_SEARCH_NOT_FOUND"\n'
        f'set value of text field 1 of window 1 to {room_literal}\n'
        'delay 0.5\n'
        '-- Move focus from the search field to the first filtered row.\n'
        'key code 125\n'
        'delay 0.2\n'
        'key code 36\n'
        'end tell'
    )
    result = subprocess.run(["osascript", "-e", script], capture_output=True,
                            text=True, timeout=20)
    if result.returncode:
        log("정확방 검색 실패:", result.stderr.strip()[:150])
        return False
    for _ in range(8):
        if room_name in kakao_ui_windows():
            return True
        time.sleep(0.5)
    return False


def send(chat_id, room_name, text):
    """Fail-closed, chatId-bound KakaoTalk UI sender.

    It first proves that no similarly named room exists, opens the only
    candidate without sending, verifies the exact window title, then composes
    and submits inside that exact window.  Any uncertain state sends nothing.
    """
    if not _strict_room_match(chat_id, room_name):
        log(f"전송 보류(chatId={chat_id}): 방 이름이 고유하지 않음 '{room_name}'")
        return False
    try:
        if not _open_exact_room(room_name):
            log(f"전송 보류(chatId={chat_id}): 정확한 창 제목 확인 실패 '{room_name}'")
            return False
        if not os.path.isfile(EXACT_COMPOSE_HELPER):
            log("전송 보류: 정확 전송 입력기가 없음")
            return False
        composed = subprocess.run([EXACT_COMPOSE_HELPER, room_name, text],
                                  capture_output=True, text=True, timeout=20)
        if composed.returncode != 0 or room_name not in kakao_ui_windows():
            log("전송 보류: 정확 창 입력 실패", composed.stderr.strip()[:150])
            return False
        room_literal = json.dumps(room_name, ensure_ascii=False)
        script = (
            'tell application id "com.kakao.KakaoTalkMac" to activate\n'
            'tell application "System Events" to tell process "KakaoTalk"\n'
            f'if not (exists window {room_literal}) then error "EXACT_ROOM_NOT_OPEN"\n'
            'set frontmost to true\nkey code 36\nend tell'
        )
        submitted = subprocess.run(["osascript", "-e", script], capture_output=True,
                                   text=True, timeout=20)
        if submitted.returncode:
            log("전송 보류: 정확 창 제출 실패", submitted.stderr.strip()[:150])
            return False
        return True
    except subprocess.TimeoutExpired:
        log("전송 보류: 정확 전송 타임아웃")
        return False


def classify_relay(chat_id, text):
    """서버 릴레이 대상이면 (방, 글) 반환. 아니면 None. 원문 그대로(접두어 유지)."""
    mode = RELAY_ROOMS.get(chat_id)
    if not mode or not text:
        return None
    if mode == "*":                       # 접두어 방
        for b in BANG_PREFIXES:
            if text.startswith(b + ")"):
                return (b, text)          # 접두어 포함 원문 그대로
        return None                       # 접두어 없음 → 스킵(잡담 등)
    return (mode, text)                   # 전용 방: 방값 고정, 원문 그대로


def relay_to_server(bang, text, log_id):
    """규격대로 /kakao POST. 답장 문자열 반환. 재시도 최대 1회(HTTP오류/타임아웃만)."""
    if DRY:
        log(f"[DRY] 서버 릴레이 스킵: 방={bang} 글ID=kakao-{log_id}")
        return f"[DRY] {bang} 서버로 전달될 메시지야."
    if not QNB_SERVER_URL or not QNB_SHARE_KEY:
        log("서버 URL/키 미설정 → 릴레이 스킵")
        return None
    payload = {"키": QNB_SHARE_KEY, "방": bang, "글": text, "글ID": f"kakao-{log_id}"}
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    url = QNB_SERVER_URL.rstrip("/") + "/kakao"
    for attempt in range(2):              # 최초 + 재시도 1회 (같은 글ID)
        try:
            req = urllib.request.Request(
                url, data=data,
                headers={"Content-Type": "application/json; charset=utf-8"})
            with urllib.request.urlopen(req, timeout=QNB_TIMEOUT) as r:
                resp = json.loads(r.read())
            return resp.get("답장") or "(서버 빈 응답)"   # ok:false도 그대로 출력
        except urllib.error.HTTPError as e:
            if e.code == 401:
                log("서버 401 (공유키 오류)")
                return "⚠️ 서버 인증 실패 (관리자 문의)"
            log(f"서버 HTTP {e.code} (시도 {attempt+1}/2)")   # 5xx 등 → 재시도
        except Exception as e:                                # noqa: BLE001 (타임아웃/네트워크)
            log(f"서버 연결 오류 (시도 {attempt+1}/2):", repr(e)[:120])
        if attempt == 0:
            time.sleep(2)
    return "⚠️ 서버 응답 없음, 나중에 다시 쳐주세요."


def notify_ops(text):
    """운영 방(OPS_CHAT)으로 알림 전송. 사이트알림·지출·버그 등 관리기능이 사용."""
    if not OPS_CHAT:
        return False
    name = resolve_room_name(OPS_CHAT)
    if not name:
        log("OPS_CHAT 방이름 못찾음 → 알림 스킵")
        return False
    if DRY:
        log(f"[DRY] 운영방('{name}') 알림: {text[:60]}")
        return True
    return send(OPS_CHAT, name, text)


def ensure_kakaotalk():
    """카톡 앱이 꺼져 있으면 재실행. 자동로그인이 켜져 있으면 세션 자동 복귀."""
    try:
        r = subprocess.run(["pgrep", "-x", "KakaoTalk"],
                           capture_output=True, text=True)
        if r.returncode != 0:                 # 미실행
            log("KakaoTalk 꺼짐 감지 → 재실행")
            subprocess.run(["open", "-a", "KakaoTalk"], timeout=20)
    except Exception as e:                        # noqa: BLE001
        log("KakaoTalk 체크 오류:", repr(e)[:120])


def load_hw():
    try:
        with open(HW_FILE) as f:
            return int(f.read().strip())
    except (OSError, ValueError):
        return None


def save_hw(v):
    with open(HW_FILE, "w") as f:
        f.write(str(v))


def current_max_logid():
    rows = kquery(
        f"SELECT MAX(logId) FROM NTChatMessage WHERE logId < {SENTINEL}"
    )
    if rows and rows[0] and rows[0][0]:
        return int(rows[0][0])
    return 0


def fetch_new(hw):
    room_filter = ""
    if MONITOR_CHATS:
        ids = ",".join(str(c) for c in MONITOR_CHATS)
        room_filter = f"AND chatId IN ({ids})"
    return kquery(
        "SELECT logId, chatId, authorId, message, attachment "
        "FROM NTChatMessage "
        f"WHERE logId > {hw} AND logId < {SENTINEL} AND type IN (1,26) {room_filter} "
        "ORDER BY logId ASC LIMIT 100"
    )


def cmd_search(args, chat_id):
    kw = (args or "").strip()
    if not kw:
        return "사용법: !검색 <키워드>"
    safe = kw.replace("'", "''")
    rows = kquery(
        "SELECT m.sentAt, COALESCE(NULLIF(u.friendNickName,''), "
        "NULLIF(u.displayName,''), NULLIF(u.nickName,''), CAST(m.authorId AS TEXT)) "
        "AS name, m.message FROM NTChatMessage m "
        "LEFT JOIN NTUser u ON u.userId=m.authorId AND u.linkId=0 "
        f"WHERE m.chatId={chat_id} AND m.type IN (1,26) AND m.logId < {SENTINEL} "
        f"AND m.message LIKE '%{safe}%' ORDER BY m.logId DESC LIMIT 8"
    )
    if not rows:
        return f"🔎 '{kw}' 검색 결과 없음."
    out = [f"🔎 '{kw}' 검색 ({len(rows)}건):"]
    for sent_at, name, message in rows:
        text = " ".join((message or "").split())[:80]
        out.append(f"· [{_fmt_time(sent_at)}] {name}: {text}")
    return "\n".join(out)


def cmd_summary(args, chat_id):
    a = (args or "").strip().lower()
    since = None
    limit = CONTEXT_MSGS
    label = "최근 대화"
    if a in ("오늘", "today"):
        lt = time.localtime()
        since = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
        limit = 400
        label = "오늘 대화"
    elif a.endswith("h") and a[:-1].isdigit():
        since = time.time() - int(a[:-1]) * 3600
        limit = 400
        label = f"최근 {a[:-1]}시간"
    elif a.isdigit():
        limit = min(int(a), 400)
        label = f"최근 {limit}개"
    transcript = fetch_transcript(chat_id, limit=limit, since_ts=since)
    if not transcript:
        return "요약할 대화가 없어."
    return ask_llm(
        f"아래 카톡방 대화({label})를 간결히 요약해줘. "
        "핵심 논의·결정사항·미해결/할일 위주로 불릿으로.", transcript)


def cmd_schedule(args, chat_id, log_id):
    """운영방에서만 명시적으로 일정 등록을 서버에 맡긴다."""
    if chat_id != OPS_CHAT:
        return "일정 등록은 '큐앤뱅' 운영방에서만 가능해. 그 방에서 !일정 <날짜·시간·내용> 형식으로 보내줘."
    if not (args or "").strip():
        return "사용법: !일정 <날짜·시간·내용>  예) !일정 내일 오후 3시 팀 미팅"
    return relay_to_server("일정", "!일정 " + args.strip(), log_id)


def looks_like_schedule_registration(text):
    """Only treat a direct, dated meeting statement as schedule registration."""
    compact = " ".join((text or "").split())
    return (
        "?" not in compact
        and bool(SCHEDULE_DATE_RE.search(compact))
        and any(word in compact for word in SCHEDULE_WORDS)
    )


def _parse_poll_attachment(attachment):
    """카카오 투표 첨부 JSON에서 제목과 선택지별 득표 수를 꺼낸다.

    카카오톡 클라이언트 버전에 따라 선택지는 ``os[].its`` 또는
    ``options/items/choices`` 아래에 저장될 수 있다. 알려진 필드만 읽고
    참여자 식별 정보는 다루지 않는다.
    """
    try:
        data = json.loads(attachment or "{}")
        # 일부 백업/동기화 데이터는 JSON 문자열을 한 번 더 감싼다.
        if isinstance(data, str):
            data = json.loads(data)
    except (TypeError, json.JSONDecodeError):
        return "", []
    if not isinstance(data, dict):
        return "", []

    title = next((str(data[key]).strip() for key in
                  ("title", "pollTitle", "poll_title")
                  if data.get(key) is not None and str(data[key]).strip()), "")
    option_lists = []
    for section in data.get("os", []):
        if isinstance(section, dict) and isinstance(section.get("its"), list):
            option_lists.append(section["its"])
    for key in ("options", "items", "choices"):
        if isinstance(data.get(key), list):
            option_lists.append(data[key])

    options = []
    seen = set()
    count_keys = ("voteCount", "vote_count", "votedCount", "votes", "vc", "count", "cnt")
    text_keys = ("tt", "title", "text", "name", "content")
    for option_list in option_lists:
        for item in option_list:
            if isinstance(item, str):
                text, votes = item.strip(), None
            elif isinstance(item, dict):
                text = next((str(item[key]).strip() for key in text_keys
                             if item.get(key) is not None and str(item[key]).strip()), "")
                votes = next((item[key] for key in count_keys if key in item), None)
                try:
                    votes = int(votes) if votes is not None else None
                except (TypeError, ValueError):
                    votes = None
            else:
                continue
            if text and text not in seen:
                options.append((text, votes))
                seen.add(text)
    return title, options


def cmd_poll(chat_id):
    """이 방의 최신 카카오 투표(type=14) 제목·선택지·득표 수를 읽는다."""
    rows = kquery(
        "SELECT message, attachment FROM NTChatMessage "
        f"WHERE chatId={int(chat_id)} AND type=14 AND logId < {SENTINEL} "
        "ORDER BY logId DESC LIMIT 1"
    )
    if not rows:
        return "이 방에서 읽을 수 있는 투표를 아직 못 찾았어."
    message, attachment = rows[0]
    title, options = _parse_poll_attachment(attachment)
    title = title or message or "투표"
    if not options:
        return f"📊 최근 투표: {title}\n(선택지 정보를 읽지 못했어.)"
    lines = [f"📊 최근 투표: {title}"]
    lines.extend(
        f"{i}. {text}" + (f" — {votes}표" if votes is not None else "")
        for i, (text, votes) in enumerate(options, 1)
    )
    if not any(votes is not None for _, votes in options):
        lines.append("※ 이 투표 데이터에는 현재 득표 수가 없어서 제목·선택지만 표시했어.")
    return "\n".join(lines)


def cmd_learning_start(chat_id):
    if learning_enabled(chat_id):
        return "이 방은 이미 학습이 켜져 있어. !학습상태로 확인하거나 !학습중지로 끌 수 있어."
    set_learning(chat_id, True)
    return "🧠 이 방 학습을 켰어. 지금부터 이 방 메시지만 별도 저장해. !기억 <내용>으로 중요한 사실을 바로 남길 수 있어."


def cmd_learning_stop(chat_id):
    if not learning_enabled(chat_id):
        return "이 방 학습은 현재 꺼져 있어."
    set_learning(chat_id, False)
    return "🧠 이 방 학습을 껐어. 기존 기억 파일은 지우지 않고 유지해."


def cmd_remember(args, chat_id):
    text = (args or "").strip()
    if not learning_enabled(chat_id):
        return "먼저 !학습시작으로 이 방 학습을 켜줘."
    if not text:
        return "사용법: !기억 <계속 참고할 사실·규칙·결정>"
    append_memory(chat_id, text)
    return "🧠 이 방 기억에 저장했어."


def cmd_learning_status(chat_id):
    state = "켜짐" if learning_enabled(chat_id) else "꺼짐"
    memory = room_memory(chat_id)
    return f"🧠 이 방 학습: {state} / 저장된 기억 {len(memory)}자"


def cmd_learning_summary(chat_id):
    if not learning_enabled(chat_id):
        return "먼저 !학습시작으로 이 방 학습을 켜줘."
    path = os.path.join(_room_learning_dir(chat_id), "messages.jsonl")
    try:
        with open(path, encoding="utf-8") as f:
            rows = [json.loads(line) for line in f if line.strip()][-120:]
    except (OSError, json.JSONDecodeError):
        rows = []
    if not rows:
        return "아직 정리할 학습 대화가 없어."
    transcript = "\n".join(str(r.get("text", ""))[:500] for r in rows)
    summary = ask_llm(
        "아래는 한 카카오톡방의 학습 허용 대화야. 장기적으로 유용한 사실·결정·용어·선호만 "
        "최대 8개 불릿으로 정리해. 추측·개인정보·일회성 잡담은 제외해.", transcript)
    if not summary:
        return "학습 정리에 실패했어. 잠시 후 다시 해줘."
    room_dir = _room_learning_dir(chat_id)
    os.makedirs(room_dir, mode=0o700, exist_ok=True)
    with open(os.path.join(room_dir, "memory.md"), "w", encoding="utf-8") as f:
        f.write(summary.strip()[:LEARNING_MAX_MEMORY_CHARS] + "\n")
    return "🧠 이 방 대화를 정리해 기억에 반영했어."


def cmd_help():
    return ("🤖 꼬붕1호 명령어\n"
            "· @꼬붕1호 <질문> — AI 답변 (방 대화 참고)\n"
            "· !요약 [오늘|N|Nh] — 방 대화 요약 (예: !요약 오늘, !요약 50)\n"
            "· !검색 <키워드> — 이 방 대화 검색\n"
            "· !일정 <날짜·시간·내용> — 큐앤뱅 운영방에서 일정 등록\n"
            "· !투표 — 이 방의 최근 투표 제목·선택지·득표 수 읽기\n"
            "· !학습시작 / !학습중지 / !학습상태 — 이 방만 학습 관리\n"
            "· !기억 <내용> / !학습정리 — 방별 기억 저장·정리\n"
            "· !핑 — 상태 확인\n"
            "· !help — 도움말")


def handle_command(body, chat_id, author_id, log_id):
    """'!명령 …' 처리. 아는 명령이면 답변 문자열, 모르면 None(무시)."""
    parts = body[len(COMMAND_PREFIX):].strip().split(None, 1)
    if not parts:
        return None
    cmd = parts[0].lower()
    args = parts[1] if len(parts) > 1 else ""
    if cmd in ("검색", "search", "find"):
        return cmd_search(args, chat_id)
    if cmd in ("요약", "summary", "summarize"):
        return cmd_summary(args, chat_id)
    if cmd in ("일정", "schedule"):
        return cmd_schedule(args, chat_id, log_id)
    if cmd in ("투표", "poll", "vote"):
        return cmd_poll(chat_id)
    if cmd in ("학습시작", "learn-on"):
        return cmd_learning_start(chat_id)
    if cmd in ("학습중지", "learn-off"):
        return cmd_learning_stop(chat_id)
    if cmd in ("학습상태", "learn-status"):
        return cmd_learning_status(chat_id)
    if cmd in ("기억", "remember"):
        return cmd_remember(args, chat_id)
    if cmd in ("학습정리", "learn-summary"):
        return cmd_learning_summary(chat_id)
    if cmd in ("help", "도움", "도움말", "명령", "명령어", "commands"):
        return cmd_help()
    if cmd in ("핑", "ping"):
        return "퐁"
    return None


def main():
    if not DB or not KEY:
        log("환경변수 없음. 먼저 'source ~/.kakaobot.env' 하고 실행해.")
        sys.exit(1)

    if BACKFILL:
        hw = 0                      # 과거 전체 재처리(테스트용)
    else:
        hw = load_hw()
        if hw is None:
            hw = current_max_logid()   # 첫 실행: 지금 이후부터
    save_hw(hw)
    log(f"봇 시작. BOT_UID={BOT_UID}  high-water logId={hw}  "
        f"{'[DRY]' if DRY else ''}{'[BACKFILL]' if BACKFILL else ''}")
    log(f"감시 방: {'전체' if not MONITOR_CHATS else MONITOR_CHATS}")
    llm_argv = shlex.split(LLM_CMD)
    if not llm_argv or shutil.which(llm_argv[0]) is None:
        log(f"[경고] LLM CLI '{LLM_CMD}' 못 찾음 → 답변 생성 불가. 설치/로그인 후 재실행.")
    else:
        log(f"LLM: {LLM_CMD}"
            + (f" -m {LLM_MODEL}" if LLM_MODEL else "")
            + (f" reasoning={LLM_REASONING}" if LLM_REASONING else "")
            + (" [답변=출력파일]" if LLM_OUTFILE else ""))

    if WATCH_SEC:
        ensure_kakaotalk()

    name_cache = {}
    idle = 0
    tick = 0
    last_invite_probe = 0.0
    while True:
        try:
            if time.time() - last_invite_probe >= 10:
                check_new_group_invites()
                last_invite_probe = time.time()
            rows = fetch_new(hw)
            if rows:
                idle = 0
            for logId, chatId, authorId, message, attachment in rows:
                hw = max(hw, int(logId))
                if int(authorId) == BOT_UID:      # 자기 메시지 무시(루프방지)
                    continue
                ms = mentions_bot(attachment)
                rep = None if ms else reply_to_bot(attachment)
                raw = (message or "").strip()
                body = strip_mentions(message or "", ms) if ms else raw
                capture_learning(chatId, authorId, raw, logId)

                called = bool(ms) or any(call in raw for call in GLOBAL_CALL_TERMS)

                # 일반 대화·질문형·답장에는 반응하지 않는다. 릴레이는 별도
                # 시스템 연동이므로 이 대화 규칙의 예외다.
                if not called and not classify_relay(chatId, raw):
                    continue

                if body.startswith(COMMAND_PREFIX):
                    trigger = "명령"
                    reply = handle_command(body, chatId, authorId, logId)
                elif classify_relay(chatId, raw):        # 서버 릴레이 방
                    bang, gul = classify_relay(chatId, raw)
                    trigger = f"릴레이:{bang}"
                    reply = relay_to_server(bang, gul, logId)
                elif (chatId == OPS_CHAT and called
                      and looks_like_schedule_registration(body)):
                    trigger = "자연어 일정 등록"
                    reply = cmd_schedule(body, chatId, logId)
                elif "투표" in raw and any(term in raw for term in ("현황", "상태", "결과", "참여")):
                    trigger = "자연어 투표 조회"
                    reply = cmd_poll(chatId)
                elif called:
                    trigger = "직접 호출"
                    reply = ask_llm(raw, build_context(chatId))
                else:
                    continue

                if not reply:                       # 모르는 명령/생성실패 → 조용히 스킵
                    save_hw(hw)
                    continue
                log(f"{trigger} room={chatId} from={authorId}: "
                    f"{body[:40]} → {reply[:40]}")

                if chatId not in name_cache:
                    name_cache[chatId] = resolve_room_name(chatId)
                room_name = name_cache[chatId]
                if not room_name:
                    log(f"  방이름 못찾음(chatId={chatId}) → 전송 스킵")
                    save_hw(hw)
                    continue

                if DRY:
                    log(f"  [DRY] '{room_name}' 로: {reply[:60]}")
                else:
                    ok = send(chatId, room_name, reply)
                    log("  전송 " + ("성공" if ok else "실패"))
                    time.sleep(SEND_COOLDOWN)   # 전송 직렬화 + 쿨다운

                save_hw(hw)
            save_hw(hw)
            idle += 1
            if HEARTBEAT_SEC and idle % max(1, int(HEARTBEAT_SEC / POLL_INTERVAL)) == 0:
                log(f"폴링중… hw={hw}")
            tick += 1
            if WATCH_SEC and tick % max(1, int(WATCH_SEC / POLL_INTERVAL)) == 0:
                ensure_kakaotalk()
        except KeyboardInterrupt:
            log("종료.")
            break
        except Exception as e:                    # noqa: BLE001
            log("루프 예외:", repr(e)[:200])
        time.sleep(POLL_INTERVAL)


if __name__ == "__main__":
    main()
