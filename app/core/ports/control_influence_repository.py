"""ControlInfluenceRepository 포트 — aircon_zone_influence 테이블 조회 계약.

열모델 W(prediction_gain)의 구조 seed prior를 매장 단위로 로드한다.
build_initial_state(control_mapping.py)가 이 결과를 [zone, aircon] 행렬로 materialize.
"""
from abc import ABC, abstractmethod

from app.core.domain.models.control import AirconZoneInfluence


class ControlInfluenceRepository(ABC):
    """매장별 활성 커플링 계수(w_ij) 조회 계약.

    구현체: PostgresControlInfluenceRepository.
    """

    @abstractmethod
    def load_active_influences_by_store(self, store_id: str) -> list[AirconZoneInfluence]:
        """store_id의 is_active=true 영향행 전체를 반환. 없으면 빈 리스트."""
        ...
