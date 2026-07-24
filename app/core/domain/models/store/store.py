"""domain/models — store 도메인의 엔티티: Store.

매장. 식별자로 추적되고 생애주기 상태가 전이하므로 엔티티다.
값 제약은 품고 있는 값객체가 소유하고, 이 타입은 상태 전이만 진다.
"""

from datetime import datetime
from decimal import Decimal
from typing import Any, ClassVar, Optional
from uuid import UUID

from pydantic import BaseModel

from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.values.schedule import StoreSchedule


class Store(BaseModel):
    # 대시보드 부분수정으로 바꿀 수 있는 필드 화이트리스트(단일 진실원).
    MUTABLE_FIELDS: ClassVar[tuple[str, ...]] = (
        "name",
        "address",
        "region",
        "store_type",
        "floor_area_m2",
    )
    # 그중 값 비우기를 금지하는 필드 — 매장을 식별하는 최소 정보라 비면 안 된다.
    NON_CLEARABLE_FIELDS: ClassVar[tuple[str, ...]] = ("name", "address", "region")

    id: UUID
    name: str
    address: str
    region: str
    store_type: str

    # 신규 매장 초기 상태의 단일 진실원 — 저장소의 컬럼 기본값과 같은 값을 여기서 선언한다.
    status: StoreStatus = StoreStatus.ONBOARDING

    floor_area_m2: Optional[Decimal] = None  # 면적. 반올림 오차를 피하려 Decimal
    aircon_count: int = 0

    # ⚠️ 영업시간이 두 벌로 존재한다 — 이 필드와 아래 schedule.operating.
    #    쓰는 쪽이 갈려 있고(모바일 설정 ↔ 제어) 둘을 잇는 코드가 없다.
    #    통합 전까지는 두 벌인 사실을 숨기지 않고 그대로 둔다.
    business_hours: Optional[dict[str, Any]] = None

    schedule: StoreSchedule = StoreSchedule()

    last_occupied: Optional[bool] = None  # 마지막 재실 판정 결과. 아직 판정 전이면 None
    created_at: datetime
    updated_at: datetime

    # ── 상태 전이 — "이 상태로 갈 수 있나"는 엔티티가 진다 ──────────────────

    def is_controllable(self) -> bool:
        """제어 대상인가. 운영 중인 매장만 제어한다."""
        return self.status is StoreStatus.ACTIVE

    def can_activate(self) -> bool:
        """운영 시작으로 갈 수 있나. 보관 종료된 매장은 되살리지 않는다."""
        return self.status in (StoreStatus.ONBOARDING, StoreStatus.INACTIVE)

    def can_archive(self) -> bool:
        """보관 종료로 갈 수 있나. 이미 종료된 것을 다시 종료하지 않는다."""
        return self.status is not StoreStatus.ARCHIVED
