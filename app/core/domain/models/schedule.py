"""매장 스케줄·온도·제어 오버라이드 도메인 모델.

목적: 그린고래 매장 에어컨 제어가 참조하는 "언제·몇 도로 운영하나"를 표현하는
값객체/엔티티 정의. 영업시간(OperatingSchedule), 온도 스케줄(TemperatureSchedule),
특정일(SpecialDay), 피크 구간(PeakPeriod), 사람이 건 제어 오버라이드(ControlOverride),
그리고 특정 시점의 판정 결과(ScheduleState)를 담는다.

핵심 책임: 각 모델이 스스로의 불변식을 pydantic model_validator로 강제한다 —
날짜 표기(YYYY-MM-DD), 시각 포맷/범위, open<close 역전 금지, 요일 코드 범위,
구간 겹침 금지, 특정일 날짜 중복 금지, 온도 허용범위, 타임존 필수.
잘못된 값이 도메인 안으로 들어오지 못하게 하는 1차 방어선인데, **방벽 겹 수는
모델마다 다르다** — 저장처가 다르기 때문이다:
  - 스케줄 계열(위 `타임존 필수`를 뺀 나머지)은 `stores.schedule` JSONB에 통째로
    들어간다. JSONB 내부는 CHECK로 못 거는 데다 stores의 CHECK는
    status·floor_area_m2·aircon_count 셋뿐이라(2026-07-22 `pg_constraint` 실조회),
    **여기가 유일한 겹이다.**
  - `ControlOverride`는 별도 `control_overrides` 테이블이고 `kind`·`status`에
    CHECK가 실재한다(`ck_control_overrides_kind`·`_status`). 그쪽은 2겹이다.
    ⚠️ 단 `starts_at`/`ends_at`의 **타임존 필수는 DB가 안 막는다** — 그 규칙만은
    여기가 유일한 겹이다.

주요 협력자: 이 모델들을 조합해 "지금 시점의 목표온도"를 계산하는 도메인 서비스나
이를 로드/저장하는 아웃바운드 어댑터가 바깥에서 이 파일을 import한다(역방향 아님).
이 파일 자신은 아무 포트/어댑터도 알지 못한다.
"""

from collections import Counter, defaultdict
from datetime import date as date_type, datetime
import re
from typing import Any, Literal

from pydantic import BaseModel, Field, model_validator


def _parse_hhmm_minutes(s: str) -> int:
    """'HH:MM' 또는 '24:00' 를 분(0~1440)으로 파싱. 포맷·범위 오류 시 ValueError."""
    # "24:00"은 자정 마감(=1440분)을 표현하는 특례. 정규식 HH 범위(00~23)로는
    # 못 잡으므로 별도 분기로 먼저 처리한다.
    if s == "24:00":
        return 1440
    if not re.match(r"^\d{2}:\d{2}$", s):
        raise ValueError(f"시각 포맷 오류: {s!r} (HH:MM 또는 24:00 이어야 함)")
    hour, minute = int(s[:2]), int(s[3:])
    if not (0 <= hour <= 23 and 0 <= minute <= 59):
        raise ValueError(f"시각 범위 오류: {s!r} (00:00~23:59 또는 24:00)")
    return hour * 60 + minute


def _parse_iso_date(s: str) -> date_type:
    """'YYYY-MM-DD'(0채움 확장표기)를 date로 파싱. 포맷·달력 오류 시 ValueError."""
    try:
        parsed = date_type.fromisoformat(s)
    except (ValueError, TypeError) as exc:
        raise ValueError(f"날짜 포맷 오류: {s!r} (YYYY-MM-DD 이어야 함)") from exc
    # fromisoformat은 구분자 없는 기본표기('20260705')도 받는다. 소비처는 이 문자열을
    # date.isoformat() 결과와 == 로 맞추거나 >= 로 렉시컬 정렬하므로 확장표기만
    # 허용해야 비교가 성립한다. 소비처 전수(2026-07-22 grep):
    #   store_schedule_service — _occupied_from_schedule(==) · compute_setpoint_until(==)
    #                            · strip_past_special_days(>=)
    #   control_phase_service  — _today_intervals(==)
    # ⚠️ compute_setpoint_until이 렌즈 J 「증상 A」의 도달 가능한 500을 만든 함수다.
    #    목록에서 빠뜨리면 "소비처 사라졌으니 이 검증 완화해도 된다"는 오판을 부른다.
    if parsed.isoformat() != s:
        raise ValueError(f"날짜 포맷 오류: {s!r} (YYYY-MM-DD 이어야 함)")
    return parsed


class OperatingHourGroup(BaseModel):
    days: list[int]  # 1=월~7=일 (ISO isoweekday)
    open: str  # "HH:MM"
    close: str  # "HH:MM" or "24:00"

    @model_validator(mode="after")
    def validate_times(self) -> "OperatingHourGroup":
        for d in self.days:
            # ISO isoweekday 규약(1~7) 밖 요일은 스케줄 매칭을 조용히 깨뜨리므로 거부.
            if not (1 <= d <= 7):
                raise ValueError(f"days 원소는 1~7(ISO isoweekday) 범위여야 합니다: {d}")
        open_minutes = _parse_hhmm_minutes(self.open)
        close_minutes = _parse_hhmm_minutes(self.close)
        # 동일(>=)도 금지: 길이 0 구간은 영업시간으로 의미 없음 + 겹침 판정을 오염.
        if open_minutes >= close_minutes:
            raise ValueError(f"open({self.open}) >= close({self.close}): 역전·동일 금지")
        return self


class SpecialDay(BaseModel):
    date: str  # "YYYY-MM-DD"
    kind: Literal["closed", "custom"]
    open: str | None = None
    close: str | None = None
    label: str | None = None

    @model_validator(mode="after")
    def validate_date(self) -> "SpecialDay":
        _parse_iso_date(self.date)
        return self

    @model_validator(mode="after")
    def validate_custom_requires_times(self) -> "SpecialDay":
        # kind='custom'은 그날만의 별도 영업시간을 뜻하므로 open/close가 반드시 있어야
        # 의미가 성립. 'closed'는 휴무라 시각이 없어도 됨(그래서 조건에서 제외).
        if self.kind == "custom" and (self.open is None or self.close is None):
            raise ValueError("kind='custom'이면 open과 close가 모두 필요합니다")
        return self

    @model_validator(mode="after")
    def validate_times(self) -> "SpecialDay":
        # 형제 모델(OperatingHourGroup·PeakPeriod)과 같은 겹: 포맷 + 역전 금지.
        # open/close는 None 허용 필드라 있는 값만 검사한다.
        open_minutes = _parse_hhmm_minutes(self.open) if self.open is not None else None
        close_minutes = _parse_hhmm_minutes(self.close) if self.close is not None else None
        if open_minutes is not None and close_minutes is not None:
            # 동일(>=)도 금지: 길이 0 구간은 그날 영업시간으로 의미가 없음.
            if open_minutes >= close_minutes:
                raise ValueError(f"open({self.open}) >= close({self.close}): 역전·동일 금지")
        return self


class PeakPeriod(BaseModel):
    start: str
    end: str
    target_c: float

    @model_validator(mode="after")
    def validate_times(self) -> "PeakPeriod":
        start_minutes = _parse_hhmm_minutes(self.start)
        end_minutes = _parse_hhmm_minutes(self.end)
        if start_minutes >= end_minutes:
            raise ValueError(f"start({self.start}) >= end({self.end}): 역전·동일 금지")
        return self


class TemperatureSchedule(BaseModel):
    default_c: float = 24.0
    peaks: list[PeakPeriod] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_temperature_range(self) -> "TemperatureSchedule":
        # 10~40℃: 물리적으로 말이 되는 setpoint 안전 범위. 밖이면 오타/버그로 간주해 차단.
        if not (10.0 <= self.default_c <= 40.0):
            raise ValueError(f"default_c 범위 오류: {self.default_c} (허용: 10~40℃)")
        for peak in self.peaks:
            if not (10.0 <= peak.target_c <= 40.0):
                raise ValueError(f"peak.target_c 범위 오류: {peak.target_c} (허용: 10~40℃)")
        return self

    @model_validator(mode="after")
    def validate_no_peak_overlap(self) -> "TemperatureSchedule":
        # 시작분 기준 정렬 후 인접 구간만 비교하면 O(n log n)으로 겹침 전수 검출 가능.
        # 겹치는 피크가 있으면 "지금 어느 target_c냐"가 모호해지므로 원천 차단.
        intervals = sorted((_parse_hhmm_minutes(p.start), _parse_hhmm_minutes(p.end)) for p in self.peaks)
        for i in range(len(intervals) - 1):
            if intervals[i][1] > intervals[i + 1][0]:
                raise ValueError(f"피크 구간 겹침: {intervals[i]} vs {intervals[i + 1]}")
        return self


# FIXME(정본 통일): 이 모델이 담는 게 곧 "매장 영업시간"인데, 같은 개념이 앱에 두 벌 있다.
#   ① OperatingSchedule (stores.schedule.operating) — 제어가 읽는 쪽. 여기 정의된
#      hours/special_days/closed_on_holidays 구조에 요일은 ISO 정수 1~7, 불변식은 이 파일이 강제.
#   ② stores.business_hours (스키마 없는 JSONB) — 모바일이 쓰는 쪽. weekly{mon..sun} +
#      overrides[] 구조에 요일은 문자열 키, 검증은 UpdateStoreBusinessHoursUsecase가 손으로 한다.
#   표현이 다르고(요일 정수 vs 문자열 키, special_days vs overrides) 둘을 변환·동기화하는
#   코드는 0건이라, 같은 매장의 영업시간이 두 값으로 갈린 채 서로를 모른다.
#   통합 시 이 모델이 정본이 되고 ②는 표현 계층(모바일 DTO)으로 내려가야 한다.
#   지금 발현되지 않는 이유는 자동제어 루프가 코드에서 삭제된 상태라는 것뿐이다(TG-222,
#   app/main.py) — 루프가 되살아나면 ②로 들어온 변경을 못 본 채 ①로 판정하게 된다.
#   상세: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md (§14 비범위 — 별도 PR)
class OperatingSchedule(BaseModel):
    hours: list[OperatingHourGroup] = Field(default_factory=list)
    special_days: list[SpecialDay] = Field(default_factory=list)
    closed_on_holidays: bool = False

    @model_validator(mode="after")
    def validate_no_special_day_duplicate(self) -> "OperatingSchedule":
        # 같은 날짜에 특정일이 두 개면 어느 규칙이 이기는지 불명확 → 중복 자체를 금지.
        dates = [sd.date for sd in self.special_days]
        dupes = [d for d, cnt in Counter(dates).items() if cnt > 1]
        if dupes:
            raise ValueError(f"special_days에 중복된 날짜가 있습니다: {sorted(dupes)}")
        return self

    @model_validator(mode="after")
    def validate_no_day_overlap(self) -> "OperatingSchedule":
        # 요일별로 구간을 모은 뒤(한 그룹이 여러 요일에 걸치므로 day 단위로 재분해)
        # 각 요일 안에서만 정렬·인접비교로 겹침 검사. 서로 다른 요일끼리는 겹칠 수 없음.
        day_intervals: dict[int, list[tuple[int, int]]] = defaultdict(list)
        for group in self.hours:
            open_m = _parse_hhmm_minutes(group.open)
            close_m = _parse_hhmm_minutes(group.close)
            for day in group.days:
                # 여기서 1~7 재확인: 그룹 validator를 통과했어도 방어적으로 범위 밖은 무시.
                if 1 <= day <= 7:
                    day_intervals[day].append((open_m, close_m))
        for day, intervals in day_intervals.items():
            intervals.sort()
            for i in range(len(intervals) - 1):
                if intervals[i][1] > intervals[i + 1][0]:
                    raise ValueError(f"요일 {day}의 영업시간 구간 겹침: {intervals[i]} vs {intervals[i + 1]}")
        return self


class StoreSchedule(BaseModel):
    operating: OperatingSchedule = Field(default_factory=OperatingSchedule)
    temperature: TemperatureSchedule = Field(default_factory=TemperatureSchedule)


class ControlOverride(BaseModel):
    id: str
    store_id: str
    kind: Literal["off", "on", "setpoint"]
    payload: dict[str, Any] | None = None
    effective_from: datetime
    effective_until: datetime | None = None
    status: Literal["scheduled", "active", "done", "cancelled"]

    @model_validator(mode="after")
    def validate_override(self) -> "ControlOverride":
        # 타임존 필수: naive datetime을 허용하면 "언제부터 유효한가"가 서버 로컬시간
        # 가정에 따라 흔들려 제어 오발동으로 이어짐. aware만 도메인에 들인다.
        if self.effective_from.tzinfo is None:
            raise ValueError("effective_from must be timezone-aware (naive datetime 금지)")
        if self.effective_until is not None and self.effective_until.tzinfo is None:
            raise ValueError("effective_until must be timezone-aware (naive datetime 금지)")
        # setpoint 오버라이드는 목표온도가 있어야 실행 가능 → payload.target_temp_c 필수.
        # off/on은 목표온도가 필요 없으므로 이 조건에서 제외.
        if self.kind == "setpoint":
            if self.payload is None or self.payload.get("target_temp_c") is None:
                raise ValueError("setpoint override는 payload.target_temp_c가 필수입니다")
        return self


class ScheduleState(BaseModel):
    occupied: bool
    setpoint: float | None  # occupied=False면 None도 허용(호출처가 무시)
