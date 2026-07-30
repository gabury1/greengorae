"""제어 존 조회 포트(질의 계약) — 엔티티 하나로 답할 수 없는 투영만 진다.

존(에어컨 단위) 온도는 aircon(이름)과 sensor_reading(온도)을 조인해 에어컨당 최신
한 행만 고른 화면·제어용 투영이다 — 두 엔티티에서 한 필드씩 뽑아 붙이므로 Aircon
엔티티 리스트로도, SensorReading 엔티티 리스트로도 답할 수 없다.

- 구현체는 PostgresControlZoneRepository (outbound 어댑터).
- GetControlStatusUsecase — 제어 상태 응답의 zones 항목을 이 계약으로 채운다.

주의: 반환 타입이 `list[dict[str, Any]]`라 **계약이 사실상 없다**(키 이름·타입이 타입
시스템에 없고 docstring에만 적혀 있다). read model 도입은 이번 판 범위 밖이라 그대로 옮긴다.
"""

from typing import Any, Protocol, runtime_checkable


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ControlZoneQueries(Protocol):
    """매장 존별 최신 온도 조회 계약."""

    def get_store_zone_temperatures(
        self,
        store_id: str,
    ) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 온도 반환. 항목: {"name": str, "temp": float}.
        센서 리딩이 없는 에어컨은 목록에서 제외.
        """
        ...
