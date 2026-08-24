"""`zone_schedule_changes` declarative 모델 — 시간표 전환점이 바뀐 이력 한 행.

*"이 좌표의 값이 언제 무엇에서 무엇으로 왜 바뀌었나"* 하나를 담는다. 컬럼·인덱스·제약을
스키마와 1:1로 지고, 그 밖의 것은 아무것도 지지 않는다 — 값 규칙은 도메인
(`ZoneScheduleChange`)이, 확장할 수 있나 없나 판정은 확장 창구가, 조회 조립은 저장소·
조회 어댑터가 진다.

- 도메인 `ZoneScheduleChange` 와 두 벌인 것이 정상이다. 저쪽은 업무가 바뀔 때, 이쪽은
  스키마가 바뀔 때 바뀐다 — `kind`·`cause` 가 저쪽에서는 enum 이고 여기서는 `Text` 다.
- **좌표가 FK 가 아니라 값 복사다.** `iso_weekday`·`at` 은 `zone_schedules` 를 가리키는
  참조가 아니라 그 시점 좌표를 그대로 베낀 값이다 — 저장이 통짜 교체라 매 저장마다
  delete + insert 가 일어나서, 참조로 걸면 방금 남긴 이력이 다음 저장에 딸려 사라진다.
  `WorkOrderDeviceRow` 가 같은 스냅샷 패턴이다. 스키마 정본은 `20260821_0003`.
- **채번 `id` 를 둔다.** 형제 표(`zone_schedules`)와 갈리는 자리다: 같은 좌표가 여러 번
  바뀌므로(23 → 24 → 23) 좌표로는 행 하나를 못 고르고, 추적 목록의 커서가 같은 시각
  행들을 가를 동점 키로 이 칸을 쓴다.
- **`group_id` 에 FK 가 없다.** 가리키는 표가 없어서다 — 묶음은 별도 실체가 아니라 *같은
  값을 든 형제 행들* 이고, 묶음 표를 세우면 행 하나짜리 묶음마다 빈 부모가 하나씩 는다.
- FK: `store_id → stores.id`(CASCADE) · `zone_id → zones.id`(NO ACTION) ·
  `actor_member_id → members.id`(NO ACTION). 대상 테이블들이 같은 Base.metadata 에 매핑된
  뒤에야 붙는다 — 문자열 대상이라 import 순서는 무관하고, 배럴(orm/__init__.py)이 전
  엔티티 전량 등록을 보장한다.
- **`actor_member_id` 에 FK 가 있다** — 형제 표(`zone_operation_mode.py`)와 갈리는
  자리다. 그쪽은 *누가 눌렀나* 를 남기는 스탬프 칸이라 조인하는 질의가 없지만, 이 표는
  추적 창구가 이 칸으로 `members` 를 조인해 **이름을 함께 낸다.** 조인하는 칸에 FK 가
  없으면 없는 회원을 가리키는 값이 저장돼 그 조인이 조용히 빈 이름을 낸다.
- **`before_c`·`after_c` 에 범위 CHECK 가 없다.** `ZoneScheduleRow.setpoint_c` 와 갈리는
  자리다 — 안전 범위(18~30)가 나중에 좁아지면 범위 밖 옛 값을 든 이력이 통째로 못 읽히게
  되고, 그때 잃는 것은 되돌릴 값 그 자체다. 도메인 엔티티도 같은 근거로 그 두 칸에만
  범위를 안 건다.
- DB CHECK 제약·인덱스를 `__table_args__` 에 미러링한다(D25 — ORM 이 스키마 진실원).
- `relationship()` 없음 — 이력+존+회원 조회는 명시 join 유지(레포 전역 0개).
"""

from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    SmallInteger,
    Text,
    Time,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.enums.schedule_change_kind import ScheduleChangeKind
from app.core.domain.models.zone.schedule import MAX_ISO_WEEKDAY, MIN_ISO_WEEKDAY

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum 의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum 에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/zone.py`·`orm/zone_operation_mode.py`·`orm/member.py` 가 같은
    이유로 같은 helper 를 든다(어댑터가 도메인을 참조하는 방향이라 헥사고날 레이어 계약
    `adapters → domain.models` 에 어긋나지 않는다). 실제 DB 반영은 마이그레이션이 별도로
    진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class ZoneScheduleChangeRow(Base):
    """`zone_schedule_changes` 테이블 — 전환점 하나가 바뀐 이력.

    - `kind`·`cause` 어휘의 정본은 도메인 `ScheduleChangeKind`·`ScheduleChangeCause` 다.
      아래 CHECK 가 그 enum 에서 조립되므로 값을 더하면 저장 제약도 함께 움직인다.
    - 요일 범위의 정본은 `ZoneSchedule` 이 든 상수다. 좌표가 시간표와 같은 어휘라 그 파일이
      상수를 소유하고 여기가 받아 쓴다 — 숫자를 다시 적으면 두 표의 좌표가 갈린다.
    - **낸 뒤로는 안 바뀌는 행이다.** UPDATE 하는 슬롯이 없다 — 나중의 편집도 원본 행을
      고치지 않고 새 행을 쌓는다(원본을 지우면 *"왜 이 값이 됐나"* 를 되짚을 자리를 가질
      데가 사라져 같은 묶음이 두 번 물린다).
    """

    __tablename__ = "zone_schedule_changes"
    __table_args__ = (
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다. 표 이름을 줄이지
        # 않는다 — 이 레포의 제약 이름은 전부 `ck_<테이블>_<컬럼>` 이고 축약 선례가 0건이다.
        CheckConstraint(f"kind IN ({_sql_values(ScheduleChangeKind)})", name="ck_zone_schedule_changes_kind"),
        CheckConstraint(
            f"cause IN ({_sql_values(ScheduleChangeCause)})", name="ck_zone_schedule_changes_cause"
        ),
        CheckConstraint(
            f"(before_iso_weekday IS NULL OR before_iso_weekday BETWEEN {MIN_ISO_WEEKDAY}"
            f" AND {MAX_ISO_WEEKDAY})"
            f" AND (after_iso_weekday IS NULL OR after_iso_weekday BETWEEN {MIN_ISO_WEEKDAY}"
            f" AND {MAX_ISO_WEEKDAY})",
            name="ck_zone_schedule_changes_weekday",
        ),
        # 좌표 한 벌은 요일과 시각이 **함께** 있거나 함께 없다. 반쪽만 든 행은 좌표가
        # 아니라 파편이라, 추적 화면이 어디를 가리킬지 못 정한다.
        CheckConstraint(
            "(before_iso_weekday IS NULL) = (before_at IS NULL)"
            " AND (after_iso_weekday IS NULL) = (after_at IS NULL)",
            name="ck_zone_schedule_changes_coordinate_pair",
        ),
        # 양쪽이 다 비면 아무 일도 안 일어난 이력이다.
        CheckConstraint(
            "before_at IS NOT NULL OR after_at IS NOT NULL",
            name="ck_zone_schedule_changes_coordinate_present",
        ),
        # 확장이 묻는 "그 존의 마지막 묶음" 이 `WHERE zone_id = ? ORDER BY created_at
        # DESC LIMIT 1` 이라 이 앞머리로 닫힌다. **방향을 `desc` 로 박는 것이 요점이다** —
        # 뒤집으면 별도 정렬이 붙고, 그때 실패 모드는 빨간불이 아니라 느려짐이라 아무도
        # 못 본다.
        Index("ix_zone_schedule_changes_zone_created", "zone_id", text("created_at desc")),
        # 묶음째 읽기(`WHERE group_id = ?`). 단일 컬럼이라 방향이 없다 — 묶음 안에서는
        # 정렬을 좌표로 하고(저장소 슬롯), 그 정렬은 행 수가 한 자릿수라 인덱스가 필요 없다.
        Index("ix_zone_schedule_changes_group", "group_id"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    # 한 번의 저장이 남긴 행들의 묶음. 가리키는 표가 없어 FK 가 없다(모듈 docstring).
    group_id: Mapped[uuid.UUID] = mapped_column()
    # CASCADE 다 — 매장이 이 표의 소유자라, 매장이 없으면 어느 매장 이력인지 말할 수 없다.
    store_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("stores.id", ondelete="CASCADE"))
    # NO ACTION 이다(ondelete 를 안 준다). 존 삭제 슬롯이 이 귀속을 먼저 풀어야 한다 —
    # 그래서 nullable 이다.
    zone_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("zones.id"), default=None)
    # 좌표는 전·후 두 벌이다 — 전환점을 다른 시각으로 옮기는 편집이 한 행으로 온다.
    # 한쪽이 통째로 비어 있는 것이 생성(전 없음)·삭제(후 없음)다.
    # 1=월 … 7=일(ISO). 시간표와 같은 규약이라야 좌표가 짝을 이룬다.
    before_iso_weekday: Mapped[Optional[int]] = mapped_column(SmallInteger, default=None)
    # 시간대를 안 붙인다 — 매장 벽시계의 시각이다(`zone_schedules.at` 과 같은 타입).
    before_at: Mapped[Optional[time]] = mapped_column(Time, default=None)
    after_iso_weekday: Mapped[Optional[int]] = mapped_column(SmallInteger, default=None)
    after_at: Mapped[Optional[time]] = mapped_column(Time, default=None)
    kind: Mapped[str] = mapped_column(Text)
    # 범위 CHECK 를 안 건다 — 모듈 docstring 의 근거.
    before_c: Mapped[Optional[int]] = mapped_column(SmallInteger, default=None)
    after_c: Mapped[Optional[int]] = mapped_column(SmallInteger, default=None)
    cause: Mapped[str] = mapped_column(Text)
    # 누른 사람. 이관·시스템이 만든 행에는 값이 없다.
    actor_member_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("members.id"), default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
