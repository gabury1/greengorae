#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Domain · Model   [폴더: domain/models]
# 왜 이 레이어인가: 매장 영업/온도 스케줄과 제어 오버라이드를 표현하는 순수
#   값객체·엔티티 묶음이다. DB·MQTT·HTTP 같은 I/O를 전혀 하지 않고, 각 모델의
#   validator는 "역전 금지·구간 겹침 금지·타임존 필수" 같은 자기 자신에 대한
#   불변식(invariant)만 강제한다. 프레임워크를 갈아끼워도 안 변하는 사업 개념의 핵.
# 의존 규칙: domain은 아무 안쪽/바깥쪽 레이어도 import하지 않는다(가장 안쪽).
#   ports·application·adapters를 절대 참조하면 안 됨.
# 경계 점검: ✅ import는 stdlib(collections·datetime·re·typing)와 pydantic뿐 —
#   포트/어댑터/애플리케이션 참조 0, I/O 코드 0. (⚠ 경미한 유의: pydantic은
#   엄밀히는 외부 프레임워크라 "프레임워크 의존 0" 원칙엔 살짝 걸치지만, 순수
#   검증/직렬화 용도이며 인프라가 아니라 의존 방향은 위배하지 않음.)
#═══════════════════════════════════════════════════════
"""매장 스케줄·온도·제어 오버라이드 도메인 모델.

목적: 그린고래 매장 에어컨 제어가 참조하는 "언제·몇 도로 운영하나"를 표현하는
값객체/엔티티 정의. 영업시간(OperatingSchedule), 온도 스케줄(TemperatureSchedule),
특정일(SpecialDay), 피크 구간(PeakPeriod), 사람이 건 제어 오버라이드(ControlOverride),
그리고 특정 시점의 판정 결과(ScheduleState)를 담는다.

핵심 책임: 각 모델이 스스로의 불변식을 pydantic model_validator로 강제한다 —
시각 포맷/범위, open<close 역전 금지, 구간 겹침 금지, 온도 허용범위, 타임존 필수.
잘못된 값이 도메인 안으로 들어오지 못하게 하는 1차 방어선.

주요 협력자: 이 모델들을 조합해 "지금 시점의 목표온도"를 계산하는 도메인 서비스나
이를 로드/저장하는 아웃바운드 어댑터가 바깥에서 이 파일을 import한다(역방향 아님).
이 파일 자신은 아무 포트/어댑터도 알지 못한다.
"""

from collections import Counter, defaultdict
from datetime import datetime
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


class OperatingHourGroup(BaseModel):
    days: list[int]  # 1=월~7=일 (ISO isoweekday)
    open: str  # "HH:MM"
    close: str  # "HH:MM" or "24:00"

    @model_validator(mode="after")
    def validate_times(self) -> "OperatingHourGroup":
        for d in self.days:
            # ISO isoweekday 규약(1~7) 밖 요일은 스케줄 매칭을 조용히 깨뜨리므로 거부.
            if not (1 <= d <= 7):
                raise ValueError(
                    f"days 원소는 1~7(ISO isoweekday) 범위여야 합니다: {d}"
                )
        open_minutes = _parse_hhmm_minutes(self.open)
        close_minutes = _parse_hhmm_minutes(self.close)
        # 동일(>=)도 금지: 길이 0 구간은 영업시간으로 의미 없음 + 겹침 판정을 오염.
        if open_minutes >= close_minutes:
            raise ValueError(
                f"open({self.open}) >= close({self.close}): 역전·동일 금지"
            )
        return self


class SpecialDay(BaseModel):
    date: str  # "YYYY-MM-DD"
    kind: Literal["closed", "custom"]
    open: str | None = None
    close: str | None = None
    label: str | None = None

    @model_validator(mode="after")
    def validate_custom_requires_times(self) -> "SpecialDay":
        # kind='custom'은 그날만의 별도 영업시간을 뜻하므로 open/close가 반드시 있어야
        # 의미가 성립. 'closed'는 휴무라 시각이 없어도 됨(그래서 조건에서 제외).
        if self.kind == "custom" and (self.open is None or self.close is None):
            raise ValueError("kind='custom'이면 open과 close가 모두 필요합니다")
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
            raise ValueError(
                f"start({self.start}) >= end({self.end}): 역전·동일 금지"
            )
        return self


class TemperatureSchedule(BaseModel):
    default_c: float = 24.0
    peaks: list[PeakPeriod] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_temperature_range(self) -> "TemperatureSchedule":
        # 10~40℃: 물리적으로 말이 되는 setpoint 안전 범위. 밖이면 오타/버그로 간주해 차단.
        if not (10.0 <= self.default_c <= 40.0):
            raise ValueError(
                f"default_c 범위 오류: {self.default_c} (허용: 10~40℃)"
            )
        for peak in self.peaks:
            if not (10.0 <= peak.target_c <= 40.0):
                raise ValueError(
                    f"peak.target_c 범위 오류: {peak.target_c} (허용: 10~40℃)"
                )
        return self

    @model_validator(mode="after")
    def validate_no_peak_overlap(self) -> "TemperatureSchedule":
        # 시작분 기준 정렬 후 인접 구간만 비교하면 O(n log n)으로 겹침 전수 검출 가능.
        # 겹치는 피크가 있으면 "지금 어느 target_c냐"가 모호해지므로 원천 차단.
        intervals = sorted(
            (_parse_hhmm_minutes(p.start), _parse_hhmm_minutes(p.end))
            for p in self.peaks
        )
        for i in range(len(intervals) - 1):
            if intervals[i][1] > intervals[i + 1][0]:
                raise ValueError(
                    f"피크 구간 겹침: {intervals[i]} vs {intervals[i + 1]}"
                )
        return self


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
            raise ValueError(
                f"special_days에 중복된 날짜가 있습니다: {sorted(dupes)}"
            )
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
                    raise ValueError(
                        f"요일 {day}의 영업시간 구간 겹침: "
                        f"{intervals[i]} vs {intervals[i + 1]}"
                    )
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
                raise ValueError(
                    "setpoint override는 payload.target_temp_c가 필수입니다"
                )
        return self


class ScheduleState(BaseModel):
    occupied: bool
    setpoint: float | None  # occupied=False면 None도 허용(호출처가 무시)
