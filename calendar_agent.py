#!/usr/bin/env python3
"""
calendar_agent.py

자연어/텍스트 일정 정보를 파싱해서 Google Calendar 이벤트로 변환하는 에이전트.

기본 동작: DRY-RUN 모드
- Google Calendar API를 실제로 호출하지 않고, 어떤 이벤트가 생성될지
  콘솔에 출력만 합니다. OAuth 인증이 전혀 필요 없습니다.

실제 등록 모드로 전환하려면:
1. Google Cloud Console에서 OAuth 클라이언트(Desktop app) 생성 후
   credentials.json 을 이 파일과 같은 폴더에 저장
2. pip install -r requirements.txt
3. python calendar_agent.py --live  실행 (최초 1회 브라우저 로그인 필요)

색상 규칙(예시 기본값, 필요에 맞게 COLOR_RULES 수정):
- 취미(책/미술/음악/콘서트/글쓰기/페스티벌/운동/팝업 체험 등) -> 초록색 (10)
- 금전 관련 -> 빨간색 (11)
- 취업/공부/프로젝트 관련 -> 진보라색 (3)
"""

from __future__ import annotations

import argparse
import re
import sys
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Optional

try:
    import dateparser  # pip install dateparser
    import dateparser.search
except ImportError:
    dateparser = None


# ---------------------------------------------------------------------------
# 1. 색상 규칙 (Google Calendar colorId 매핑)
# ---------------------------------------------------------------------------

GOOGLE_CALENDAR_COLORS = {
    "1": "Lavender (연보라)",
    "2": "Sage (연두)",
    "3": "Grape (진보라)",
    "4": "Flamingo (연분홍)",
    "5": "Banana (노랑)",
    "6": "Tangerine (주황)",
    "7": "Peacock (청록)",
    "8": "Graphite (회색)",
    "9": "Blueberry (파랑)",
    "10": "Basil (초록)",
    "11": "Tomato (빨강)",
}

# 카테고리 -> (colorId, 매칭 키워드 목록)
COLOR_RULES: list[tuple[str, str, list[str]]] = [
    (
        "취미",
        "10",
        [
            "독서", "책", "전시", "미술", "음악", "콘서트", "공연", "글쓰기",
            "페스티벌", "운동", "헬스", "요가", "팝업", "체험", "전시회",
        ],
    ),
    (
        "금전",
        "11",
        ["적금", "저축", "대출", "이자", "납부", "결제", "세금", "환급", "보험료", "월세", "카드값"],
    ),
    (
        "병원/건강",
        "7",
        [
            "치과", "병원", "진료", "검진", "건강검진", "한의원", "피부과", "안과",
            "내과", "정형외과", "이비인후과", "약국", "예방접종", "물리치료",
        ],
    ),
    (
        "취업/공부/프로젝트",
        "3",
        [
            "면접", "코딩테스트", "채용", "취업", "이력서", "포트폴리오", "스터디",
            "강의", "웨비나", "컨설팅", "세미나", "프로젝트", "과제", "시험", "자격증",
        ],
    ),
]

DEFAULT_COLOR_ID = "8"  # 분류 안 될 때: Graphite(회색)


def classify_color(text: str) -> tuple[str, str]:
    """텍스트에서 카테고리/색상을 추론. (category, colorId) 반환."""
    for category, color_id, keywords in COLOR_RULES:
        if any(kw in text for kw in keywords):
            return category, color_id
    return "미분류", DEFAULT_COLOR_ID


# ---------------------------------------------------------------------------
# 2. 이벤트 데이터 모델
# ---------------------------------------------------------------------------

@dataclass
class ParsedEvent:
    summary: str
    start: Optional[datetime]
    end: Optional[datetime]
    location: Optional[str] = None
    description: str = ""
    category: str = "미분류"
    color_id: str = DEFAULT_COLOR_ID
    raw_text: str = field(default="", repr=False)
    date_found: bool = True  # False면 날짜 표현을 못 읽어 오늘(지난 시각이면 내일)로 잡은 것

    def as_calendar_payload(self) -> dict:
        """Google Calendar API events.insert 형식으로 변환."""
        payload = {
            "summary": self.summary,
            "description": self.description,
            "colorId": self.color_id,
        }
        if self.location:
            payload["location"] = self.location
        if self.start and self.end:
            payload["start"] = {
                "dateTime": self.start.isoformat(),
                "timeZone": "Asia/Seoul",
            }
            payload["end"] = {
                "dateTime": self.end.isoformat(),
                "timeZone": "Asia/Seoul",
            }
        return payload


# ---------------------------------------------------------------------------
# 3. 파싱 로직 (규칙 기반, LLM 미사용 - 토큰 비용 0)
# ---------------------------------------------------------------------------

MERIDIEM = r"(오전|오후|아침|새벽|낮|저녁|밤)?\s*"
CLOCK = r"(\d{1,2})(?::(\d{2})|시(?:\s*(\d{1,2})분|\s*(반))?)"
TIME_RANGE_RE = re.compile(MERIDIEM + CLOCK + r"\s*(?:~|-|부터)\s*" + MERIDIEM + CLOCK)
SINGLE_TIME_RE = re.compile(MERIDIEM + CLOCK)
TIME_ONLY_RE = re.compile(MERIDIEM + CLOCK + r"(?:\s*(?:~|-|부터)\s*" + MERIDIEM + CLOCK + r")?")
DEFAULT_DURATION_MINUTES = 60


def _to_24h(hour: int, meridiem: Optional[str], colon: bool) -> int:
    """오전/오후 표현을 24시간제로 변환.

    표시가 없는 1~6시는 README 예시(3시 -> 15:00)처럼 오후로 본다.
    14:00이나 03:00 같은 콜론 표기는 적힌 그대로 쓴다.
    """
    if meridiem in ("오후", "낮", "저녁", "밤"):
        if meridiem == "밤" and hour == 12:
            return 0
        if meridiem == "낮" and hour == 11:
            return 11
        return hour + 12 if hour < 12 else hour
    if meridiem in ("오전", "아침", "새벽"):
        return 0 if hour == 12 else hour
    if not colon and 1 <= hour <= 6:
        return hour + 12
    return hour


def _minute(colon_min: Optional[str], word_min: Optional[str], half: Optional[str]) -> int:
    return 30 if half else int(colon_min or word_min or 0)


def _extract_time_range(text: str, base_date: datetime) -> tuple[Optional[datetime], Optional[datetime]]:
    m = TIME_RANGE_RE.search(text)
    if m:
        m1, h1, c1, w1, f1, m2, h2, c2, w2, f2 = m.groups()
        sh = _to_24h(int(h1), m1, bool(c1))
        eh = _to_24h(int(h2), m2 or m1, bool(c2))
        if sh > 23 or eh > 23:
            return None, None
        start = base_date.replace(hour=sh, minute=_minute(c1, w1, f1), second=0, microsecond=0)
        end = base_date.replace(hour=eh, minute=_minute(c2, w2, f2), second=0, microsecond=0)
        if end <= start:
            if not m2 and sh >= 12:
                # 밤 11시~1시, 오후 11시~1시: 끝 시간은 다음 날 새벽으로 본다
                end = base_date.replace(
                    hour=_to_24h(int(h2), "새벽", bool(c2)),
                    minute=_minute(c2, w2, f2), second=0, microsecond=0,
                ) + timedelta(days=1)
            elif not m2 and not c2 and eh < 12:
                end += timedelta(hours=12)
            else:
                end += timedelta(days=1)
        return start, end

    m = SINGLE_TIME_RE.search(text)
    if m:
        mer, h, c, w, f = m.groups()
        hour = _to_24h(int(h), mer, bool(c))
        if hour > 23:
            return None, None
        start = base_date.replace(hour=hour, minute=_minute(c, w, f), second=0, microsecond=0)
        if mer == "밤" and int(h) == 12:
            # 밤 12시 = 그날 밤이 끝나는 자정, 즉 다음 날 00:00
            start += timedelta(days=1)
        end = start + timedelta(minutes=DEFAULT_DURATION_MINUTES)
        return start, end

    return None, None


# "9월 21일", "9/21", "09-21" 처럼 명시적인 월/일 표현. dateparser보다 먼저 시도해서
# "9월"만 잡고 "21일"을 날려버리는 오탐을 막는다.
EXPLICIT_MD_RE = re.compile(r"(\d{1,2})\s*[월/\-]\s*(\d{1,2})\s*일?")

# "오늘/내일/모레", "이번주/다음주/다다음주 금요일", "금요일" 같은 상대 날짜.
# dateparser는 한국어 "다음주", "모레"를 무시하거나 잘못 읽어서 규칙으로 먼저 처리한다.
RELATIVE_DAY_OFFSETS = {"오늘": 0, "내일": 1, "모레": 2, "내일모레": 2, "글피": 3}
RELATIVE_DAY_RE = re.compile(r"(내일모레|오늘|내일|모레|글피)")
WEEKDAYS = "월화수목금토일"
WEEKDAY_RE = re.compile(r"(?:(이번\s*주|금주|다음\s*주|담주|차주|다다음\s*주)\s*)?([월화수목금토일])요일")
WEEK_OFFSETS = {"이번주": 0, "금주": 0, "다음주": 1, "담주": 1, "차주": 1, "다다음주": 2}


AFTER_RE = re.compile(r"(\d{1,3})\s*(일|주)\s*(?:뒤|후)")
WEEKEND_RE = re.compile(r"(이번|다음|담|다다음)?\s*주말")
WEEKEND_OFFSETS = {"이번": 0, "다음": 1, "담": 1, "다다음": 2}
# 3일간, 7일 이내, 5일 동안처럼 기간이나 기한을 뜻하는 숫자+일은 날짜로 읽지 않는다
NOT_A_DATE = r"(?!\s*(?:뒤|후|전|간|동안|이내|안에|내|째|치|마다|씩))"
MONTH_DAY_RE = re.compile(r"(이번\s*달|이달|다음\s*달|담달|다다음\s*달)?\s*(?<!\d)(\d{1,2})\s*일" + NOT_A_DATE)
DATE_HINT_RE = re.compile(r"\d+\s*일" + NOT_A_DATE + r"|\d+\s*(?:월|년)|달|주")
MONTH_OFFSETS = {"이번달": 0, "이달": 0, "다음달": 1, "담달": 1, "다다음달": 2}


def _month_day(year: int, month: int, day: int, add_months: int) -> Optional[datetime]:
    total = month - 1 + add_months
    try:
        return datetime(year + total // 12, total % 12 + 1, day)
    except ValueError:  # 2월 30일 같은 없는 날짜
        return None


def _extract_relative_date(text: str, now: datetime) -> Optional[datetime]:
    today = datetime(now.year, now.month, now.day)

    # 3일 뒤, 2주 후
    m = AFTER_RE.search(text)
    if m:
        n, unit = int(m.group(1)), m.group(2)
        return today + (timedelta(weeks=n) if unit == "주" else timedelta(days=n))

    # 주말, 다음 주말 = 그 주 토요일 (일요일에 쓴 주말은 오늘)
    m = WEEKEND_RE.search(text)
    if m:
        monday = today - timedelta(days=today.weekday())
        saturday = monday + timedelta(weeks=WEEKEND_OFFSETS.get(m.group(1), 0), days=5)
        return max(saturday, today) if not m.group(1) else saturday

    # 다음달 3일처럼 달을 밝힌 날짜는 요일이나 내일보다 먼저 쓴다
    m = MONTH_DAY_RE.search(text)
    if m and m.group(1):
        return _month_day(today.year, today.month, int(m.group(2)),
                          MONTH_OFFSETS[re.sub(r"\s", "", m.group(1))])

    m = WEEKDAY_RE.search(text)
    if m:
        week_word, day_char = m.groups()
        target = WEEKDAYS.index(day_char)
        if week_word:
            # 주는 월요일에 시작: 다음주 금요일 = 다음 주 월요일 + 4일
            monday = today - timedelta(days=today.weekday())
            weeks = WEEK_OFFSETS[re.sub(r"\s", "", week_word)]
            return monday + timedelta(weeks=weeks, days=target)
        # 주 표시 없이 요일만 있으면 오늘을 포함해 가장 가까운 그 요일
        return today + timedelta(days=(target - today.weekday()) % 7)
    m = RELATIVE_DAY_RE.search(text)
    if m:
        return today + timedelta(days=RELATIVE_DAY_OFFSETS[m.group(1)])

    # 15일처럼 달 없이 일만 쓴 날짜는 요일, 내일이 없을 때만 (이미 지났으면 다음 달)
    m = MONTH_DAY_RE.search(text)
    if m:
        day = int(m.group(2))
        candidate = _month_day(today.year, today.month, day, 0)
        if candidate is None or candidate < today:
            candidate = _month_day(today.year, today.month, day, 1)
        return candidate
    return None


def _extract_date(text: str, now: datetime) -> Optional[datetime]:
    """날짜 표현을 추출. 1) 명시적 M/D 패턴 우선, 2) dateparser.search_dates fallback."""
    m = EXPLICIT_MD_RE.search(text)
    if m:
        month, day = int(m.group(1)), int(m.group(2))
        year = now.year
        try:
            candidate = datetime(year, month, day)
            # 이미 지난 날짜면 내년으로 간주 (PREFER_DATES_FROM=future와 동일한 취지)
            if candidate.date() < now.date():
                candidate = candidate.replace(year=year + 1)
        except ValueError:  # 2월 30일, 13월 같은 없는 날짜는 경고로 넘긴다
            return None
        return candidate

    relative = _extract_relative_date(text, now)
    if relative:
        return relative

    if dateparser is None:
        return None

    settings = {
        "PREFER_DATES_FROM": "future",
        "TIMEZONE": "Asia/Seoul",
        "RETURN_AS_TIMEZONE_AWARE": False,
        "RELATIVE_BASE": now,
    }
    results = dateparser.search.search_dates(text, languages=["ko"], settings=settings)
    # "3시", "오전 10시 반"처럼 시간만 있는 매칭은 버린다. dateparser는 오전/오후를
    # 무시하고 지난 시간을 내일로 넘겨서, 오전 10시에 "3시"를 내일로 잡는 오류가 난다.
    # 시간만 있으면 parse_event_text에서 오늘 기준으로 처리한다.
    dated = [(s, d) for s, d in (results or []) if not TIME_ONLY_RE.fullmatch(s.strip())]
    if not dated:
        return None
    # 여러 후보가 있으면 가장 먼저 매칭된 표현을 사용
    _, parsed = dated[0]
    return parsed


LOCATION_RE = re.compile(r"(?:장소[:\s]*|위치[:\s]*|@)([^\s,.\n]{2,30})")


def _extract_location(text: str) -> Optional[str]:
    m = LOCATION_RE.search(text)
    if m:
        return m.group(1)
    # "역삼역", "강남역" 처럼 '역'으로 끝나는 지명 + 뒤 단어(인근/근처)를 느슨하게 매칭
    m2 = re.search(r"([가-힣]{2,10}역)\s*(인근|근처|앞)?", text)
    if m2:
        return m2.group(0).strip()
    return None


def _extract_title(text: str) -> str:
    """가장 첫 줄 또는 첫 문장을 제목 후보로 사용 (단순 휴리스틱)."""
    first_line = text.strip().splitlines()[0]
    # 너무 길면 앞부분만 사용
    title = first_line.strip()
    if len(title) > 40:
        title = title[:40] + "…"
    return title or "(제목 미상)"


def parse_event_text(text: str, now: Optional[datetime] = None) -> ParsedEvent:
    """자연어/원문 텍스트 한 덩어리를 ParsedEvent로 변환."""
    now = now or datetime.now()

    date = _extract_date(text, now)
    start, end = _extract_time_range(text, date or now)
    if date is None and start and start < now:
        # 날짜 없이 이미 지난 시각만 적었으면 다음 날 일정으로 본다
        start += timedelta(days=1)
        end += timedelta(days=1)
    location = _extract_location(text)
    title = _extract_title(text)
    category, color_id = classify_color(text)

    return ParsedEvent(
        summary=title,
        start=start,
        end=end,
        location=location,
        description=text.strip(),
        category=category,
        color_id=color_id,
        raw_text=text,
        # 날짜처럼 보이는 표현이 있는데 못 읽은 경우만 경고 (시간만 쓴 문장은 정상)
        date_found=date is not None or not DATE_HINT_RE.search(text),
    )


# ---------------------------------------------------------------------------
# 4. Google Calendar 호출부 (live 모드에서만 import/실행됨)
# ---------------------------------------------------------------------------

def create_event_live(event: ParsedEvent, calendar_id: str = "primary") -> dict:
    """
    실제 Google Calendar API로 이벤트를 생성합니다.
    OAuth 인증이 필요합니다 (credentials.json + token.json).
    """
    from google.auth.transport.requests import Request
    from google.oauth2.credentials import Credentials
    from google_auth_oauthlib.flow import InstalledAppFlow
    from googleapiclient.discovery import build
    import os

    SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
    creds = None

    if os.path.exists("token.json"):
        creds = Credentials.from_authorized_user_file("token.json", SCOPES)

    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(Request())
        else:
            flow = InstalledAppFlow.from_client_secrets_file("credentials.json", SCOPES)
            creds = flow.run_local_server(port=0)
        with open("token.json", "w") as f:
            f.write(creds.to_json())

    service = build("calendar", "v3", credentials=creds)
    body = event.as_calendar_payload()
    created = service.events().insert(calendarId=calendar_id, body=body).execute()
    return created


# ---------------------------------------------------------------------------
# 5. CLI
# ---------------------------------------------------------------------------

def print_dry_run(event: ParsedEvent) -> None:
    print("=" * 60)
    print("[DRY-RUN] 아래 내용으로 이벤트가 생성될 예정입니다 (실제 등록 안 됨)")
    print("=" * 60)
    print(f"제목        : {event.summary}")
    print(f"카테고리    : {event.category}")
    print(f"색상        : {GOOGLE_CALENDAR_COLORS.get(event.color_id, '알수없음')} (colorId={event.color_id})")
    if event.start and event.end:
        print(f"시작        : {event.start.isoformat()}")
        print(f"종료        : {event.end.isoformat()}")
    else:
        print("시작/종료   : (파싱 실패 - 직접 확인 필요)")
    print(f"장소        : {event.location or '(없음)'}")
    if event.start and not event.date_found:
        print("주의        : 날짜 표현을 읽지 못해 오늘(지난 시각이면 내일)로 잡음. 날짜 확인 필요")
    print(f"설명(원문)  : {event.description[:80]}{'...' if len(event.description) > 80 else ''}")
    print()
    print("실제 Calendar API 요청 payload (live 모드에서 그대로 전송됨):")
    import json
    print(json.dumps(event.as_calendar_payload(), ensure_ascii=False, indent=2))
    print("=" * 60)


def main() -> None:
    parser = argparse.ArgumentParser(description="텍스트를 Google Calendar 이벤트로 변환")
    parser.add_argument(
        "text", nargs="?", help="일정 텍스트. 생략하면 예시 텍스트로 데모 실행"
    )
    parser.add_argument(
        "--live", action="store_true",
        help="실제 Google Calendar에 등록 (OAuth 인증 필요). 생략 시 dry-run만 수행",
    )
    parser.add_argument(
        "--calendar-id", default="primary", help="등록할 캘린더 ID (기본: primary)"
    )
    args = parser.parse_args()

    sample_texts = [
        "다음주 화요일 오후 2시에 강남역 스타벅스에서 면접 있어요. 1시간 정도 예상됩니다.",
        "9월 21일 16:00~18:00 원스톱 취업코칭 입문 웨비나 (온라인)",
        "이번달 말 적금 만기 - 은행 방문 필요",
    ]

    texts = [args.text] if args.text else sample_texts

    for t in texts:
        event = parse_event_text(t)
        print_dry_run(event)

        if args.live:
            print("[LIVE] Google Calendar에 실제로 등록합니다...")
            try:
                created = create_event_live(event, calendar_id=args.calendar_id)
                print(f"[LIVE] 등록 완료: {created.get('htmlLink')}")
            except ModuleNotFoundError as e:
                print(f"[LIVE] 필요한 패키지가 없습니다: {e}")
                print("       pip install -r requirements.txt 를 먼저 실행하세요.")
                sys.exit(1)
            except FileNotFoundError:
                print("[LIVE] credentials.json 파일이 없습니다.")
                print("       Google Cloud Console에서 OAuth 클라이언트를 만들고")
                print("       credentials.json으로 저장한 뒤 다시 실행하세요.")
                sys.exit(1)
        print()


if __name__ == "__main__":
    main()
