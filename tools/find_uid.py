#!/usr/bin/env python3
"""
카톡 새 계정 owner userId 역추적기.

원리: 카톡 plist의 DESIGNATEDFRIENDSREVISION:<hash> / PROFILELISTREVISION:<hash>
      키에 박힌 <hash> == SHA-512(str(userId)).  (kakaocli 세팅에서 검증된 관계)
      후보(AlertKakaoIDsList)엔 owner가 없어서, 정수 userId를 브루트포스로 맞춘다.

사용법:
    python3 find_uid.py                 # 기본 범위 1 .. 2_000_000_000
    python3 find_uid.py 0 10000000000   # 범위 직접 지정 (10자리까지)

CPU 전 코어 사용. 찾으면 즉시 출력하고 종료.
"""
import hashlib
import sys
import os
from multiprocessing import Pool, cpu_count

TARGET = "982ff4e44e054517f86cfcdc1277a38da8545828b6c11a9af0d8ac58e3bcbc26cd440f8a46634eff027184daf1393df64dbb6451590173f993250345d460f29f"

CHUNK = 2_000_000  # uid per task


def scan(args):
    lo, hi = args
    sha512 = hashlib.sha512
    for n in range(lo, hi):
        if sha512(str(n).encode()).hexdigest() == TARGET:
            return n
    return None


def main():
    start = int(sys.argv[1]) if len(sys.argv) > 1 else 1
    end = int(sys.argv[2]) if len(sys.argv) > 2 else 2_000_000_000
    ncpu = cpu_count()
    print(f"[find_uid] target={TARGET[:16]}...  range={start:,}..{end:,}  cpus={ncpu}", flush=True)

    tasks = [(lo, min(lo + CHUNK, end)) for lo in range(start, end, CHUNK)]
    done = 0
    with Pool(ncpu) as pool:
        for res in pool.imap_unordered(scan, tasks):
            done += 1
            if res is not None:
                print(f"\n>>> FOUND userId = {res}", flush=True)
                # 검증
                h = hashlib.sha512(str(res).encode()).hexdigest()
                print(f">>> SHA-512 확인: {'OK' if h == TARGET else 'MISMATCH'}", flush=True)
                pool.terminate()
                # env 갱신 힌트
                print(f"\n다음: 이 userId로 키 파생 필요. -> derive_key.py {res}", flush=True)
                return
            if done % 50 == 0:
                scanned = done * CHUNK
                print(f"  ... {scanned:,} scanned", flush=True)
    print("\n[find_uid] 범위 내에서 못 찾음. 범위를 넓혀서 재실행:", flush=True)
    print(f"    python3 {os.path.basename(__file__)} {end} {end*5}", flush=True)


if __name__ == "__main__":
    main()
