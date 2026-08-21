"""제어 에어컨 조회 포트(질의 계약) — 매장 에어컨별 최신 센서 온도 투영.

에어컨 온도는 `aircons`(이름)와 `sensor_readings`(온도·시각)를 조인해 에어컨당
최신 한 행만 고른 투영이다 — 두 엔티티에서 한 필드씩 뽑아 붙이므로 어느 한쪽 엔티티
리스트로도 답할 수 없다.

- 구현체는 `PostgresControlAirconQueries`(outbound 어댑터).
- 소비자는 `GetControlStatusUsecase` 하나다.

NOTE 같은 모양을 내는 투영이 하나 더 있다 — `store_queries.list_store_aircon_snapshots`
(모바일 홈용, 습도와 에어컨 id 를 더 싣고 리딩 없는 에어컨도 남긴다). 소비자가 달라 따로
두지만 **`ACTIVE` 에어컨만 본다는 규칙은 양쪽에 있다** — 한쪽만 고치면 두 화면이 서로 다른
에어컨 목록을 말하게 된다.
"""

from typing import Protocol, runtime_checkable

from app.core.ports.contracts.control import AirconTemperatureView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ControlAirconQueries(Protocol):
    """매장 에어컨별 최신 온도 조회 계약."""

    def get_store_aircon_temperatures(self, store_id: str) -> list[AirconTemperatureView]:
        """매장 `ACTIVE` 에어컨별 최신 온도.

        Args:
            store_id: 매장 식별자. **uuid 가 아니면 빈 목록이다** — 없는 매장과 같이 다룬다
                (형식 판정은 저장소가 아니라 부르는 쪽 몫이다).
        Returns:
            에어컨당 한 건. 센서 리딩이 없는 에어컨은 목록에서 빠진다.
            **묵은 값도 들어 있다** — 신선도 판정은 응용층 몫이라 여기서 안 거른다.
        """
        ...
