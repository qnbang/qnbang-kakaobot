# 큐앤뱅 카카오봇

카카오톡에서 큐앤뱅 계정을 멘션하면 답변하고, 지정된 업무방 메시지를 업무서버에 전달하는 로컬 서비스입니다.

## 구성

- `app/kakaobot.py`: 실제 봇 프로세스
- `tools/`: 키·사용자 ID 설정 도구 및 모의 서버
- `assets/`: 로고
- `launchd/`: 자동 시작 설정 원본

## 점검

```bash
cd /Users/charlie/Desktop/코덱스/services/qnbang-kakaobot
source ~/.kakaobot.env
python3 app/kakaobot.py --dry
```

자동 시작의 설치·재시작은 별도 승인 후 진행합니다.
