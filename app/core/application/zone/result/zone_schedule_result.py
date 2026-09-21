"""application · Result — 존 시간표가 응용을 떠나 채널로 나가는 모양.

두 타입이 한 파일에 있다. `ZoneScheduleEntryResult` 는 전환점 하나, `ZoneScheduleResult` 는
한 존의 전환점 전부를 담은 봉투다. 변경 이유가 같아서 함께 둔다 — 전환점에 필드가 하나
늘면 봉투를 조립하는 자리도 함께 움직인다(`zone_detail_result.py` 와 같은 양식).

**조회와 저장이 같은 모양을 쓴다.** 저장 응답이 저장된 것을 그대로 되비추므로, 화면이 저장
직후와 새로고침 후에 다른 계약을 배우지 않는다(`StoreScheduleResult` 가 같은 자리).

엔티티를 그대로 흘리지 않는 이유는 존 갈래와 같다 — 흘리면 도메인 필드가 곧 API 계약이
된다. 여기서 갈리는 것 하나: 엔티티는 좌표에 `zone_id` 를 들지만 전환점 결과는 안 든다.
존 축은 봉투가 한 번 들고, 목록의 행마다 같은 값을 되풀이할 이유가 없다.
"""

from datetime import time
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.values.rule import ZoneScheduleRule


class ZoneScheduleEntryResult(BaseModel):
    """전환점 하나 — *"이 요일 이 시각부터 몇 도"*.

    필드 이름이 외부 계약이다 — 대시보드가 이 모양을 그대로 읽고 wire 스냅샷이 바이트로
    박제한다. `setpoint_c` 가 `null` 이면 **끄기이거나 규칙**이고, 그 둘을 가르는 것은
    `kind` 다 — `setpoint_c` 의 널 여부만으로는 화면이 역추론할 수 없다(S3).

    **`kind` 는 늘 실린다**(S2) — 전환점의 종류를 `setpoint_c` 의 널 여부로 화면이 역추론하지
    않게 한다. 값은 엔티티의 독립 필드(`ZoneSchedule.kind`, S3 부터 계산 속성이 아니다)를
    그대로 옮긴 것이다.

    **`rule` 은 `kind=RULE` 일 때만 실린다**(S3) — 나머지는 `null` 이다. 조건 목록의 모양은
    도메인 `ZoneScheduleRule` 이 정본이라(정본 문서 §3), 여기서 다시 정의하지 않고 그
    타입을 그대로 재사용한다.

    **`memo` 는 두 화면에 함께 나간다.** 점주 앱의 온도 바꾸기 시트가 적는 칸이지만 시간표를
    내는 유즈케이스가 하나라, 대시보드 갈래에도 같은 칸이 실린다 — 운영자가 사장님이 왜 그
    값을 골랐는지 보게 되는 것이 잃는 것 없는 쪽이다. `null` 은 **안 적었다**이고 빈
    문자열과 갈린다(저장 모델 그대로).
    """

    model_config = ConfigDict(frozen=True)

    iso_weekday: int  # 1=월 … 7=일. Postgres 의 `dow`(0=일)와 한 칸 어긋난다
    at: time  # 전환 시각. `06:50` 도 `07:09` 도 그대로다
    kind: ScheduleKind  # 전환점 종류. 늘 실린다(S2)
    setpoint_c: int | None  # 설정 온도. None 이면 끄기이거나 규칙(kind 로 가른다)
    rule: ZoneScheduleRule | None = None  # 규칙 조건 목록. kind=RULE 일 때만(S3)
    memo: str | None  # 이 전환점에 적은 까닭. None 이면 안 적었다

    @classmethod
    def of(cls, schedule: ZoneSchedule) -> "ZoneScheduleEntryResult":
        """엔티티에서 화면 모양으로 옮긴다 — 필요한 것만 골라서."""
        return cls(
            iso_weekday=schedule.iso_weekday,
            at=schedule.at,
            kind=schedule.kind,
            setpoint_c=schedule.setpoint_c,
            rule=schedule.rule,
            memo=schedule.memo,
        )


class ZoneScheduleResult(BaseModel):
    """한 존의 전환점 전부.

    **빈 목록이 정상 상태다** — 아직 시간표를 안 짠 존이고, 그것은 "존이 없다" 와 다르다(C3).
    둘을 가르는 것은 창구이고 여기까지 온 빈 목록은 *"설정을 안 했다"* 하나만 뜻한다.

    순서는 저장소가 정한 `(iso_weekday, at)` 오름차순 그대로다 — 화면이 그 순서로 그리고,
    호출자마다 다시 정렬하면 저장 직후와 새로고침 후의 차례가 갈린다.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 이 시간표의 주인. 목록 행마다 되풀이하지 않고 봉투가 한 번 든다
    # 전환점 0개인 존도 유효 → 가변 기본값이지만 pydantic 이 인스턴스마다 새 리스트를
    # 만들어 공유 위험이 없다(`ZoneDetailResult.aircons` 와 같은 자리).
    entries: list[ZoneScheduleEntryResult] = []

    @classmethod
    def of(cls, zone_id: UUID, schedules: list[ZoneSchedule]) -> "ZoneScheduleResult":
        """엔티티 목록을 봉투에 담는다.

        존 축을 **인자로 받는다** — 목록이 비면 엔티티에서 뽑을 `zone_id` 가 없고, 그때
        봉투의 주인이 사라지면 빈 시간표 응답이 어느 존 것인지 말하지 못한다.
        """
        return cls(zone_id=zone_id, entries=[ZoneScheduleEntryResult.of(s) for s in schedules])
