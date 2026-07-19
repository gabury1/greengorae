#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Service   [폴더: domain/services]
# 왜 이 레이어인가: 영업 스케줄(StoreSchedule)과 현재 시각을 받아 PRE_OPEN/OPEN/
#   PRE_CLOSE/CLOSED 어느 phase인지 '판정'만 하는 순수 규칙 함수 모음이다. I/O·DB·
#   HTTP·프레임워크 의존이 0이고, 시각은 인자(now)로 주입받아 부작용이 없다. 우선순위·
#   반개구간·예열 클램프 같은 사업 규칙이 여기 산다 — 규칙이 사는 곳이라 Domain Service.
# 의존 규칙: domain은 안쪽 최심부 — 바깥(ports/application/adapters)을 절대 import 안 함.
#   같은 domain(models)과 순수 표준라이브러리/순수계산 패키지만 허용.
# 경계 점검: ✅ import는 stdlib(datetime/zoneinfo/logging), domain.models(rule_control·
#   schedule), 그리고 holidays뿐. holidays는 외부 IO 없는 순수 룩업 계산이라 도메인 잔류가
#   정당(13행 주석과 일치). 인프라·포트·어댑터 참조 없음 → 의존 화살표 위반 없음.
#═══════════════════════════════════════════════════════
"""매장 phase 판정 — 영업 스케줄을 PRE_OPEN/OPEN/PRE_CLOSE/CLOSED로 변환하는 순수 함수.

목적: 제어 틱이 "지금 이 매장이 어떤 영업 단계인가"를 물을 때 답하는 도메인 규칙 계산기.
핵심책임: (1) 오늘의 영업 구간 산출(special_days>공휴일>요일별), (2) 구간 대비 현재 분(minute
of day)의 phase 판정, (3) 다음 종료 시각 계산(today_close_at).
주요 협력자: domain.models.schedule.StoreSchedule(입력 값객체), domain.models.rule_control.
StorePhase(출력 열거형), holidays(공휴일 순수 룩업). 포트·어댑터·유스케이스는 쓰지 않는다.

스펙 §3. 공통 규칙은 store_schedule.py와 동일:
- 첫 줄에서 KST 변환, 반개구간, 파싱 실패 시 안전 강하(CLOSED) + 에러 로그.
- 오늘의 영업 구간 우선순위: special_days > closed_on_holidays > operating.hours.
- 중첩 시 우선순위: OPEN > PRE_CLOSE > PRE_OPEN > CLOSED
  (이미 영업 중이면 다음 구간 예열이 필요 없다.)
"""
import logging
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import holidays  # 순수계산(외부 IO 없음) — store_schedule.py와 동일한 도메인 잔류 결정

from app.core.domain.models.rule_control import StorePhase
from app.core.domain.models.schedule import StoreSchedule

logger = logging.getLogger(__name__)

_KST = ZoneInfo("Asia/Seoul")

PRE_OPEN_MINUTES = 10
PRE_CLOSE_MINUTES = 30


def resolve_store_phase(
    schedule: StoreSchedule,
    now: datetime,
    *,
    pre_open_minutes: int = PRE_OPEN_MINUTES,
    pre_close_minutes: int = PRE_CLOSE_MINUTES,
) -> StorePhase:
    """now가 속한 매장 phase를 반환. 순수 함수 — 시각 고정 테스트 가능.

    파싱 실패 시 안전 강하(CLOSED) + 에러 로그. 크래시 금지.
    """
    # WHY naive 금지: KST 변환 기준이 모호해져 phase가 틀어짐 — 계약 위반은 조용히 넘기지 않고 즉시 raise.
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware (naive datetime 금지)")

    local = now.astimezone(_KST)
    try:
        return _do_resolve(schedule, local, pre_open_minutes, pre_close_minutes)
    # WHY 광범위 catch: 스케줄 파싱 오류가 제어 틱 전체를 죽이면 안 됨 → 안전 강하(CLOSED).
    except Exception:
        logger.error("resolve_store_phase 안전 강하: 예외 발생", exc_info=True)
        return StorePhase.CLOSED


def _do_resolve(
    schedule: StoreSchedule,
    local: datetime,
    pre_open_minutes: int,
    pre_close_minutes: int,
) -> StorePhase:
    intervals = _today_intervals(schedule, local)
    if not intervals:
        return StorePhase.CLOSED

    minute_of_day = local.hour * 60 + local.minute

    # WHY 우선순위 순차 스캔: 구간이 겹칠 때 OPEN>PRE_CLOSE>PRE_OPEN 순으로 먼저 맞는 걸 채택 —
    # 이미 영업 중이면 다음 구간 예열(PRE_OPEN)로 강등되지 않게 하려는 도메인 규칙.

    # 우선순위 1: OPEN — [open, max(open, close−30))
    for open_m, close_m in intervals:
        # max(): close−30이 open보다 앞서는 짧은 구간이면 OPEN 창을 0폭으로 눌러 PRE_CLOSE에 양보.
        open_end = max(open_m, close_m - pre_close_minutes)
        if open_m <= minute_of_day < open_end:
            return StorePhase.OPEN

    # 우선순위 2: PRE_CLOSE — [max(open, close−30), close)
    for open_m, close_m in intervals:
        pre_close_start = max(open_m, close_m - pre_close_minutes)
        if pre_close_start <= minute_of_day < close_m:
            return StorePhase.PRE_CLOSE

    # 우선순위 3: PRE_OPEN — [open−10, open). 자정 이전으로 넘어가는 예열은 그날 00:00로 clamp.
    for open_m, _close_m in intervals:
        # max(0, ...): open−10이 음수(00:10 이전 개점)면 전날로 새지 않게 당일 00:00에 고정.
        pre_open_start = max(0, open_m - pre_open_minutes)
        if pre_open_start <= minute_of_day < open_m:
            return StorePhase.PRE_OPEN

    return StorePhase.CLOSED


def _today_intervals(schedule: StoreSchedule, local: datetime) -> list[tuple[int, int]]:
    """오늘의 영업 구간을 (open분, close분) 리스트로 반환. close="24:00" → 1440.

    special_days > closed_on_holidays > operating.hours (store_schedule.py와 동일 우선순위).
    """
    today_str = local.date().isoformat()

    # 1순위: special_days — 특정 날짜 명시 규칙이 요일/공휴일 규칙을 덮어씀.
    for special in schedule.operating.special_days:
        if special.date == today_str:
            if special.kind == "closed":
                return []
            if special.kind == "custom":
                # custom인데 시각이 비면 판정 불가 → 크래시 대신 "영업 없음"으로 안전 강하.
                if special.open is None or special.close is None:
                    logger.error(
                        "special_day custom에 open/close 누락 (date=%s): 영업 없음 처리",
                        today_str,
                    )
                    return []
                return [(_parse_minutes(special.open), _parse_minutes(special.close))]

    # 2순위: closed_on_holidays — 한국 공휴일이면 휴무. holidays는 순수 룩업(외부 IO 없음).
    if schedule.operating.closed_on_holidays:
        kr_holidays = holidays.country_holidays("KR", years=local.year)
        if local.date() in kr_holidays:
            return []

    # 3순위: operating.hours (요일별, 다중 구간)
    iso_day = local.isoweekday()
    intervals: list[tuple[int, int]] = []
    for group in schedule.operating.hours:
        # 1~7 범위 밖 요일값은 방어적으로 무시 — 잘못된 스케줄 데이터로 인한 오판 차단.
        valid_days = [d for d in group.days if 1 <= d <= 7]
        if iso_day in valid_days:
            intervals.append((_parse_minutes(group.open), _parse_minutes(group.close)))
    intervals.sort()  # 다중 구간을 시간순 정렬 → today_close_at의 "가장 가까운 종료" 계산 전제.
    return intervals


def _parse_minutes(s: str) -> int:
    """'HH:MM' 또는 '24:00' → 분(0~1440)."""
    # WHY 특례: 24:00은 datetime엔 없는 값이지만 스케줄상 '자정 마감'을 뜻함 → 1440분으로 매핑.
    if s == "24:00":
        return 1440
    hour, minute = s.split(":")
    return int(hour) * 60 + int(minute)


def today_close_at(schedule: StoreSchedule, now: datetime) -> datetime | None:
    """now 이후 가장 가까운 오늘의 영업 종료 시각(KST). 없으면 None.

    CLOSED 진입 엣지 판정 보조용 (다중 구간 지원).
    """
    if now.tzinfo is None:
        raise ValueError("now must be timezone-aware")
    local = now.astimezone(_KST)
    minute_of_day = local.hour * 60 + local.minute
    # 이미 지난 종료는 제외하고 아직 남은 종료 후보만 수집.
    candidates = [
        close_m for _open_m, close_m in _today_intervals(schedule, local)
        if close_m > minute_of_day
    ]
    if not candidates:
        return None
    close_m = min(candidates)
    # 당일 00:00 기준 close_m분을 더해 절대시각 복원 — 1440(24:00)이면 익일 00:00이 됨.
    midnight = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return midnight + timedelta(minutes=close_m)
