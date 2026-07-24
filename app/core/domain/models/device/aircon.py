"""냉방 제어 대상 물리 자산의 도메인 모델 — Aircon.

핵심 책임:
  - Aircon: 매장에 설치된 에어컨 유닛(브랜드/프로토콜/정격출력 등 제어에 필요한 식별·사양 정보).

협력자: 순수 데이터 값객체와 그에 붙은 도메인 규칙. Application 유스케이스·Outbound 어댑터(리포지토리)와
        인바운드 어댑터(MQTT 수신)가 이 타입을 생성·조회·전달하는 공용 계약으로 소비한다. 방향은 항상 바깥→안.
"""

from pydantic import BaseModel
from datetime import datetime
from decimal import Decimal
from typing import ClassVar, Optional
from uuid import UUID

from app.core.domain.models.device.enums.aircon_status import AirconStatus


class Aircon(BaseModel):
    # ── 대시보드 PATCH 가변필드 정책 (단일 진실원) ──────────────────────────
    # 부분수정으로 바꿀 수 있는 필드 화이트리스트. DTO(요청 스키마 검증)와
    # repo.update_aircon(SET 컬럼)이 각자 리터럴로 갖던 목록을 도메인 한 곳으로 모은다.
    MUTABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand", "model", "install_location")
    # 그중 값 비우기(null)를 금지하는 필드 — 나머지(model/install_location)만 clear 허용.
    NON_CLEARABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "brand")

    id: UUID
    store_id: UUID
    name: str
    brand: str
    protocol: str
    model: Optional[str] = None
    rated_kw: Optional[Decimal] = (
        None  # 정격 냉방출력(kW). 금전 정밀도가 아니라도 반올림 오차 회피 위해 Decimal
    )
    install_location: Optional[str] = None
    # 신규 에어컨 초기 상태의 단일 진실원 — insert_aircon(어댑터)이 이 default를 참조한다.
    status: AirconStatus = AirconStatus.ACTIVE  # 신규 에어컨은 바로 가동 대상 — 기본 ACTIVE
    created_at: datetime
    updated_at: datetime
