# calendar-agent

텍스트(이메일/카톡/문자 복사·붙여넣기)를 Google Calendar 이벤트로 변환하는 최소 토큰 에이전트.

## 특징

- **규칙 기반 파싱**(정규식 + `dateparser`): LLM 호출 없음, 토큰 비용 0
- **기본 모드는 dry-run**: OAuth 인증 없이 생성될 이벤트 내용만 콘솔에 출력
- 카테고리별 색상 규칙(`COLOR_RULES`)은 코드 상단에서 바로 수정 가능

## 빠른 시작 (OAuth 불필요)

```bash
pip install -r requirements.txt   # dateparser만 있으면 dry-run 가능
python calendar_agent.py
```

인자 없이 실행하면 예시 문장 3개로 데모 실행. 직접 텍스트를 넣을 때:

```bash
python calendar_agent.py "다음주 금요일 3시에 치과 예약"
```

출력 예시 (2026-12-30 실행 기준):

```
============================================================
[DRY-RUN] 아래 내용으로 이벤트가 생성될 예정입니다 (실제 등록 안 됨)
============================================================
제목        : 다음주 금요일 3시에 치과 예약
카테고리    : 미분류
색상        : Graphite (회색) (colorId=8)
시작        : 2027-01-08T15:00:00
종료        : 2027-01-08T16:00:00
장소        : (없음)
...
```

## 실제 캘린더에 등록하려면 (--live, OAuth 필요)

dry-run으로 결과를 먼저 확인하고, 실제 캘린더에 등록할 때만 아래 순서대로 진행.

1. [Google Cloud Console](https://console.cloud.google.com/)에서 프로젝트 생성
2. "API 및 서비스 > 라이브러리"에서 **Google Calendar API** 활성화
3. "API 및 서비스 > 사용자 인증 정보"에서 **OAuth 클라이언트 ID** 생성 (애플리케이션 유형: 데스크톱 앱)
4. 다운로드한 JSON을 이 폴더에 `credentials.json`으로 저장
5. 추가 패키지 설치:
   ```bash
   pip install -r requirements.txt
   ```
6. 실행:
   ```bash
   python calendar_agent.py "다음주 금요일 3시에 치과 예약" --live
   ```
   첫 실행 때 브라우저에서 구글 로그인 승인. 승인하면 `token.json`이 저장되고, 다음 실행부터는 로그인 없이 바로 등록.

`credentials.json`, `token.json`은 개인 인증 정보라 **커밋 금지** (`.gitignore`에 등록됨).

## 색상 규칙 커스터마이징

`calendar_agent.py` 상단의 `COLOR_RULES`에서 수정.

```python
COLOR_RULES = [
    ("취미", "10", ["독서", "전시", "음악", ...]),
    ("금전", "11", ["적금", "대출", ...]),
    ("취업/공부/프로젝트", "3", ["면접", "코딩테스트", ...]),
]
```

## 다음 단계 (선택)

- 이메일 자동 폴링: Gmail API로 새 메일을 주기적으로 확인해 자동 파싱하는 스케줄러 추가 가능
- Notion 연동: 같은 파싱 결과를 Notion 페이지로도 생성하는 기능 추가 가능
