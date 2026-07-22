"""ControlZoneRepository 포트 — 제어가 읽는 존(에어컨 단위) 온도 계약.

목적: 존별 최신 온도 읽기를 God 저장소(SensorRepository)에서 떼어내, control이
      자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresControlZoneRepository (outbound 어댑터).
  · GetControlStatusUsecase — 제어 상태 응답의 zones 항목을 이 계약으로 채운다.
"""

from typing import Any, Protocol


class ControlZoneRepository(Protocol):
    """매장 존별 최신 온도 조회 계약."""

    def get_store_zone_temperatures(
        self,
        store_id: str,
    ) -> list[dict[str, Any]]:
        """매장 에어컨별 최신 온도 반환. 항목: {"name": str, "temp": float}.
        센서 리딩이 없는 에어컨은 목록에서 제외.
        """
        ...
