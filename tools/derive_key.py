#!/usr/bin/env python3
"""
카톡 새 계정(userId 444471743) SQLCipher 키 파생 + ~/.kakaobot.env 갱신.

kakaocli KeyDerivation.swift 를 파이썬으로 그대로 포팅:
 - hashedDeviceUUID = base64( SHA1(uuid) + SHA256(uuid) )
 - PBKDF2-HMAC-SHA256, 100k iters, 128바이트
 - databaseName / secureKey 파생식 동일 재현

databaseName 을 실제 DB 파일명과 대조해서 userId·UUID·키가 맞는지 자체검증한 뒤
env 를 씀. 순수 계산만(네트워크/외부바이너리 없음).
"""
import hashlib
import base64
import os
import glob

USERID = 444471743
# 이 맥의 device UUID. CrashReporter plist 파일명에서 자동탐지, 실패 시 하드코딩값.
UUID_FALLBACK = "FB06EC71-393B-5326-B145-9E2A8887B465"

DATA_DIR = os.path.expanduser(
    "~/Library/Containers/com.kakao.KakaoTalkMac/Data/Library/"
    "Application Support/com.kakao.KakaoTalkMac"
)
CRASH_GLOB = os.path.expanduser(
    "~/Library/Containers/com.kakao.KakaoTalkMac/Data/Library/"
    "Application Support/CrashReporter/KakaoTalk_*.plist"
)
ENV_PATH = os.path.expanduser("~/.kakaobot.env")


def detect_uuid():
    for p in glob.glob(CRASH_GLOB):
        base = os.path.basename(p)              # KakaoTalk_<UUID>.plist
        u = base[len("KakaoTalk_"):-len(".plist")]
        if len(u) == 36 and u.count("-") == 4:
            return u
    return UUID_FALLBACK


def hashed_device_uuid(uuid: str) -> str:
    data = uuid.encode()
    return base64.b64encode(hashlib.sha1(data).digest() +
                            hashlib.sha256(data).digest()).decode()


def pbkdf2(password: bytes, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", password, salt, 100_000, dklen=128)


def database_name(user_id: int, uuid: str) -> str:
    hawawa = ".".join([".", "F", str(user_id), "A", "F",
                       uuid[::-1], ".", "|"])
    salt = hashed_device_uuid(uuid)[::-1]
    hexs = pbkdf2(hawawa.encode(), salt.encode()).hex()
    return hexs[28:28 + 78]


def secure_key(user_id: int, uuid: str) -> str:
    hashed = hashed_device_uuid(uuid)
    parts = ["A", hashed, "|", "F", uuid[:5], "H", str(user_id), "|", uuid[7:]]
    hawawa = "F".join(parts)
    salt = uuid[int(len(uuid) * 0.3):]
    return pbkdf2(hawawa[::-1].encode(), salt.encode()).hex()


def main():
    uuid = detect_uuid()
    print(f"[derive] userId={USERID}  uuid={uuid}")

    dbname = database_name(USERID, uuid)
    print(f"[derive] 계산된 DB명: {dbname}")

    # 실제 파일과 대조 (자체검증)
    matched = None
    if os.path.isdir(DATA_DIR):
        for f in os.listdir(DATA_DIR):
            if f == dbname or f.startswith(dbname):
                matched = os.path.join(DATA_DIR, f)
                break
    if matched:
        print(f"[검증 OK] 실제 DB 파일 일치 -> {matched}")
    else:
        print("[경고] 계산된 DB명과 일치하는 파일을 못 찾음.")
        print("       (userId 또는 UUID 불일치 가능. 그래도 키는 아래에 출력함)")
        # 참고용으로 데이터 폴더 최상위 대용량 파일 표시
        if os.path.isdir(DATA_DIR):
            files = [(os.path.getsize(os.path.join(DATA_DIR, f)), f)
                     for f in os.listdir(DATA_DIR)
                     if os.path.isfile(os.path.join(DATA_DIR, f))]
            for sz, f in sorted(files, reverse=True)[:5]:
                print(f"         {sz:>12,}  {f}")

    key = secure_key(USERID, uuid)
    print(f"[derive] SQLCipher 키({len(key)} hex): {key[:16]}...{key[-16:]}")

    # env 기록
    with open(ENV_PATH, "w") as fh:
        fh.write(f'export KAKAO_UID="{USERID}"\n')
        fh.write(f'export KAKAO_KEY="{key}"\n')
        if matched:
            fh.write(f'export KAKAO_DB="{matched}"\n')
    os.chmod(ENV_PATH, 0o600)
    print(f"[derive] {ENV_PATH} 갱신 완료 (chmod 600)")

    print("\n=== 다음: 대화 읽기 검증 ===")
    if matched:
        print(f'  /opt/homebrew/bin/kakaocli chats --db "{matched}" --key "{key}" --limit 10')
    else:
        print(f'  /opt/homebrew/bin/kakaocli chats --key "{key}" --limit 10')


if __name__ == "__main__":
    main()
