"""`zone_operation_modes` declarative 모델 — 존 운영 모드 지시 한 행.

*"이 존을 언제부터 자동/수동으로 돌린다"* 하나를 담는다. 컬럼·인덱스·제약을 스키마와 1:1로
지고, 그 밖의 것은 아무것도 지지 않는다 — 취소 전이와 값 규칙은 도메인
(`ZoneOperationMode`)이, *"지금 어느 모드인가"* 판정은 `zone_mode_service.resolve_mode` 가,
조회 조립은 저장소 어댑터가 진다.

- 도메인 `ZoneOperationMode` 와 두 벌인 것이 정상이다. 저쪽은 업무가 바뀔 때, 이쪽은
  스키마가 바뀔 때 바뀐다 — `mode` 가 저쪽에서는 `OperationMode` 고 여기서는 `Text` 다.
- **채번 `id` 를 둔다.** 형제 표(`zone_schedules`)와 갈리는 자리다: 저쪽은 좌표 하나에 값
  하나뿐이라 자연키가 서지만, 이쪽은 같은 존에 같은 뜻의 행이 여러 번 쌓이고(수동 → 자동
  → 수동) 취소가 **그 행 하나**를 지목해야 한다. 지목할 이름이 없으면 취소가 시각 술어로
  행을 고르게 되고, 그 술어가 형제 행까지 접는다.
- **`effective_at` 과 `created_at` 은 다른 축이라 칸이 둘이다.** 앞은 *언제부터 효력인가*
  (판정이 읽는다), 뒤는 *언제 지시했나*(감사가 읽는다). `created_at` 은 늘 과거라 그 칸
  하나로는 복귀 예약을 담을 수 없다.
- **`cancelled_at IS NULL` 이 곧 "살아 있는 지시" 다** — 별도 상태 컬럼을 두지 않는다.
  이 레포는 *예정된 것의 취소*를 전부 소프트로 한다(`WorkOrder.canceled_at` ·
  `ControlOverride.status`).
- FK: `ZoneOperationModeRow.zone_id → zones.id`(orm/zone.py)는 대상 테이블이 같은
  Base.metadata 에 매핑된 뒤에야 붙는다 — 문자열 대상이라 import 순서는 무관하고,
  배럴(orm/__init__.py)이 전 엔티티 전량 등록을 보장한다.
- **NO ACTION 이다.** 형제 표(`zone_schedules`)의 CASCADE 와 갈리는 자리다: 시간표는 DB 에
  맡겨도 되지만 이 표는 존 삭제 슬롯(`PostgresZoneRepository.delete`)이 **자기 트랜잭션
  안에서 명시적으로** 정리해야 존 DELETE 가 나간다. 그 슬롯이 고른 정리 방식은 **행
  삭제**다 — `zone_id` 가 이 표의 유일한 귀속 축이라(`store_id` 칸이 없다) 비운 행은 어느
  매장 것인지도 말하지 못하고, 읽는 술어가 전부 `zone_id` 로 시작해 아무도 못 읽는다.
  *"그때 사장님이 수동으로 돌렸다"* 를 사람이 읽는 자리는 창구가 `store_id` 와 함께 남기는
  감사 이벤트(`zone_operation_mode_set`)다. 근거의 정본은 그 슬롯 docstring 이며,
  `comfort_feedback.zone_id` 가 **해제**로 갈리는 이유도 거기 적혀 있다.
- `actor_member_id` 에 FK 를 걸지 않는다. *누가 눌렀나* 를 남기는 스탬프 칸이고 이 칸으로
  회원을 조인하는 질의가 아직 없다 — 이력 표(`zone_schedule_changes`)가 `members(id)` 를
  가리키는 것과 갈리는 자리이며, 스키마 정본은 마이그레이션 `20260821_0002` 다.
- DB CHECK 제약·인덱스를 `__table_args__` 에 미러링한다(D25 — ORM 이 스키마 진실원).
- `relationship()` 없음 — 존+모드 조회는 명시 join 유지(레포 전역 0개).
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Text, func, text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.zone.enums.operation_mode import OperationMode

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum 의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum 에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/zone.py`·`orm/device.py`·`orm/member.py` 가 같은 이유로 같은
    helper 를 든다(어댑터가 도메인을 참조하는 방향이라 헥사고날 레이어 계약 `adapters →
    domain.models` 에 어긋나지 않는다). 실제 DB 반영은 마이그레이션이 별도로 진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class ZoneOperationModeRow(Base):
    """`zone_operation_modes` 테이블 — 존 운영 모드 지시 하나.

    - `mode` 어휘의 정본은 도메인 `OperationMode` 다. 아래 CHECK 가 그 enum 에서
      조립되므로 값을 더하면 저장 제약도 함께 움직인다(`OperationMode` docstring 의 짝).
    - **행이 하나도 없는 존이 정상이다.** 존이 태어나면 이 표에 행이 0개이고, 그때 모드는
      `AUTO` 다 — 그 판정은 스키마가 아니라 `zone_mode_service.resolve_mode` 가 진다.
      그래서 이 표에는 "기본 행" 을 넣는 자리가 없다.
    """

    __tablename__ = "zone_operation_modes"
    __table_args__ = (
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다. 표 이름을 줄이지
        # 않는다 — 이 레포의 제약 이름은 전부 `ck_<테이블>_<컬럼>` 이고 축약 선례가 0건이다.
        CheckConstraint(f"mode IN ({_sql_values(OperationMode)})", name="ck_zone_operation_modes_mode"),
        # 판정 질의가 `WHERE zone_id = ? AND effective_at <= now() AND cancelled_at IS NULL
        # ORDER BY effective_at DESC LIMIT 1` 이라 `(zone_id, effective_at desc)` 앞머리로
        # 닫힌다. **방향을 `desc` 로 박는 것이 요점이다** — 뒤집으면 별도 정렬이 붙고,
        # 그때 실패 모드는 빨간불이 아니라 느려짐이라 아무도 못 본다.
        # `cancelled_at` 은 인덱스에 안 넣는다: 살아 있는 행이 대부분이라 걸러 낼 것이 거의
        # 없고, 부분 인덱스로 만들면 취소된 행을 읽는 질의(*"언제 취소됐나"*)가 못 탄다.
        Index("ix_zone_operation_modes_zone_effective", "zone_id", text("effective_at desc")),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # NO ACTION 이다(ondelete 를 안 준다) — 위 docstring 의 근거. 존 삭제 슬롯이 이 표의
    # 해당 행들을 먼저 지워야 한다.
    zone_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("zones.id"))
    mode: Mapped[str] = mapped_column(Text)
    # 언제부터 효력인가. 미래 값이 곧 복귀 예약이라 이 칸에 상한이 없다.
    effective_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True), default=None)
    # 누른 사람. 이관·시스템이 만든 행에는 값이 없다.
    actor_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
