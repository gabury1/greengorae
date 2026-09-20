"""존별 최근 측정값 조회 포트(질의 계약) — 매장의 존 전부가 "방금 무엇을 쟀나"(S4).

규칙 판정(`RuleJudgementService`)의 재료다. 발사기가 매장을 돌며 그 안에서 존을 루프하므로
(`DispatchZoneScheduleUsecase.execute`), 존마다 물으면 N+1 이고 그 N 은 그 매장의 존 수
그대로다. 형제 조회 포트 `ZoneScheduleQueries` 가 같은 이유로 매장 단위다.

**기존 포트에 얹지 않는다.**
- `ReadingSeriesQueries` 는 창을 눈금으로 접는 그래프용이다 — *"방금 최신값 하나"* 와
  다른 질문이라 같은 슬롯으로 못 답한다.
- `StoreQueries` 는 이미 매장 축의 여러 조회(존재 판정·설정·현황·요약·에어컨 스냅샷)를
  진 큰 포트다. 축을 더 얹으면 독립성 계약의 노드 하나가 여러 관심사를 함께 뜻하게
  된다 — 형제 포트들(`ZoneModeQueries`·`ZoneScheduleQueries`)이 이미 같은 이유로
  `ZoneQueries`·`StoreQueries` 에서 갈라져 있다.

반환 read model은 `StoreAirconSnapshotView`(`ports.contracts.store`)를 그대로 쓴다 —
"에어컨별 최신 리딩 + 배정 구역"이라는 같은 개념이라 새 타입을 만들지 않는다. 재료·모양이
`StoreQueries.list_store_aircon_snapshots` 와 같고, 갈리는 것은 주어 축뿐이다 — 이 포트는
**배정 구역이 있는 에어컨만** 낸다(규칙 판정은 미배정 에어컨을 모른다).

- 구현체는 `PostgresZoneReadingQueries`(outbound 어댑터).
"""

from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.store import StoreAirconSnapshotView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneReadingQueries(Protocol):
    def find_latest_readings_by_store(self, store_id: UUID) -> list[StoreAirconSnapshotView]:
        """그 매장의 존 배정 에어컨별 최신 센서 리딩 — 규칙 판정의 재료.

        구역이 배정된 ACTIVE 에어컨만 낸다 — 미배정 에어컨은 규칙 판정과 무관하다
        (`ZoneTemperatureService.temperatures_by_zone` 가 어차피 걸러내지만, 이 포트가
        먼저 좁혀 두면 발사기가 매 틱 나르는 행 수가 그만큼 준다).

        `measured_at` 을 반드시 싣는다 — 신선도 판정의 정본은 도메인
        (`SensorReading.STALE_AFTER`)이고 이 조회가 그 재료를 지면 안 된다.

        Args:
            store_id: 매장 경계.
        Returns:
            에어컨별 최신 리딩 목록. 리딩이 없는 에어컨도 포함된다(`latest_*` 가
            `None`). 매장이 없거나 대상 에어컨이 없으면 빈 목록이다.
        """
        ...
