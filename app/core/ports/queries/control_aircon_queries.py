"""제어 에어컨 조회 포트(질의 계약) — 매장 에어컨별 최신 센서 온도 투영."""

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
