"""`stores` declarative 모델.

- StoreRow가 이 파일에서 처음 매핑돼, 다른 파일의 `*.store_id → stores.id` FK가 해소된다.
- JSONB 컬럼(`business_hours`/`schedule`)은 값 전체 재할당이라
  `MutableDict.as_mutable(...)`이 불필요.
- DB CHECK 제약을 `__table_args__`에 미러링한다(D25 — ORM이 스키마 진실원).
- `relationship()` 없음.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal
from typing import Any, Optional

from sqlalchemy import Boolean, CheckConstraint, DateTime, Integer, Numeric, Text, func, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.adapters.outbound.persistence.orm.base import Base

# 20260703_0001의 stores.schedule 기본값(JSONB) — 손작성 마이그레이션과 lockstep(R1).
#
# ⚠️ **이 값의 정본은 여기가 아니라 도메인이다** — `StoreSchedule()` 의 필드 기본값
# (`TemperatureSchedule.default_c` 등)이 정하고, 이 리터럴과 마이그레이션 DDL 은 그것을
# **미러링**한다. 방향이 그렇게 정해진 이유는 신규 매장 schedule 을 쓰는 자리가 둘로
# 갈려 있어서다:
#   · `postgres_store_repository.provision` — `Store.register_as_submitted()` 가 세운
#     `StoreSchedule()` 을 `.values(schedule=…)` 로 **직접 쓴다.** 대시보드로 태어나는
#     매장은 이 값을 받는다(구 `create_store` 는 `.values()` 에 안 넣어 아래
#     server_default 를 받았다 — 2026-08-01 에 바뀌었다).
#   · 앱을 안 거치는 쓰기 — 아래 `server_default`. 세는 명령은
#     `app/core/domain/models/store/store.py` 의 `register_as_submitted` docstring 에 있다.
# 두 값이 갈리면 **같은 테이블에 두 기본값이 산다**(경로에 따라 24.0 과 25.0). 그래서
# 도메인 기본값 == 이 리터럴 == 마이그레이션 DDL 리터럴을 **값으로** 맞대는 래칫을 둔다:
# `tests/unit/test_orm_conventions.py::test_store_schedule_default_is_one_value_in_three_places`.
# 컬럼 드리프트 래칫(`.values()` 키 집합)은 **값을 안 보므로** 이 어긋남을 못 잡는다.
_STORE_SCHEDULE_SERVER_DEFAULT = (
    """'{"operating": {"hours": [], "special_days": [], "closed_on_holidays": false}, """
    """"temperature": {"default_c": 24.0, "peaks": []}}'::jsonb"""
)


class StoreRow(Base):
    """`stores` 테이블 — 매장. 이 파일에서 최초 매핑(위 모듈 docstring 참조)."""

    __tablename__ = "stores"
    __table_args__ = (
        CheckConstraint(
            "status IN ('ACTIVE', 'INACTIVE', 'ONBOARDING', 'ARCHIVED')",
            name="ck_stores_status",
        ),
        CheckConstraint("floor_area_m2 is null or floor_area_m2 > 0", name="ck_stores_floor_area_m2"),
        CheckConstraint("aircon_count >= 0", name="ck_stores_aircon_count"),
    )

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    address: Mapped[str] = mapped_column(Text)
    region: Mapped[str] = mapped_column(Text)
    store_type: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text, server_default=text("'ONBOARDING'"))
    floor_area_m2: Mapped[Optional[Decimal]] = mapped_column(Numeric(10, 2), default=None)
    aircon_count: Mapped[int] = mapped_column(Integer, server_default=text("0"))
    # `none_as_null=True` — 파이썬 `None` 을 JSONB `null` 리터럴이 아니라 **SQL NULL** 로
    # 내보낸다. 이 칸을 `.values()` 에 적는 슬롯이 생기면서 필요해졌다: 구 `create_store` 는
    # 이 컬럼을 아예 안 적었고 구 `save_store_schedule` 은 `schedule` 만 SET 했는데,
    # 정본 U(`update`)와 원자 `provision` 은 통짜/전 컬럼 래칫에 걸려 **반드시** 적는다.
    # 기본값 그대로 두면 `None` 이 `'null'::jsonb` 로 나가 `where business_hours is null`
    # 이 그 행을 못 세고, 포트 계약(`ports/contracts/store.py` — "None 은 영업시간 미설정")
    # 이 SQL 층에서만 조용히 깨진다. NULL 표현 선언의 정본은
    # `tests/unit/test_orm_conventions.py` 의 `_NULLABLE_JSONB_NULL_SPELLING` 이다.
    #
    # ⚠️ **오늘 이 선언에 소비자가 없다 — "지금 깨져 있다"가 아니라 "지금은 안 드러난다"다.**
    # 앱은 이 칸을 psycopg 로 읽는데 JSONB `null` 도 파이썬 `None` 으로 돌아오므로
    # `mobile_router` 의 `is not None` 가드와 wire 응답은 어느 표현에서도 같다. 차이는
    # **SQL 로 세는 쪽에서만** 난다. 그 술어를 쓰는 자리를 세는 명령:
    #     grep -rn "business_hours" app scripts migrations --include=*.py --include=*.sh
    # 출력에서 `is null` / `is not null` 술어를 찾아라. 없으면 이 선언은 아직 예방책이고,
    # 생기는 날(로드맵의 `business_hours` ↔ `stores.schedule.operating` 통일
    # 마이그레이션이 그 술어를 쓴다) 곧바로 정답을 준다. 실 DB 로 재는 그물은
    # `tests/integration/test_postgres_store_repository_db.py` 에 있다.
    business_hours: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True), default=None)
    schedule: Mapped[dict[str, Any]] = mapped_column(
        JSONB, server_default=text(_STORE_SCHEDULE_SERVER_DEFAULT)
    )
    last_occupied: Mapped[Optional[bool]] = mapped_column(Boolean, default=None)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
