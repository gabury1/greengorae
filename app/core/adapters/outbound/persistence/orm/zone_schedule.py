"""`zone_schedules` declarative 모델 — 존 시간표의 전환점 한 행.

*"이 요일 이 시각부터 몇 도"* 하나를 담는다. 컬럼·제약을 스키마와 1:1로 지고, 그 밖의
것은 아무것도 지지 않는다 — 값 규칙과 *"그 시각의 설정"* 판정은 도메인이,
조회 조립은 저장소 어댑터가 진다.

- 도메인 `ZoneSchedule` 과 두 벌인 것이 정상이다. 저쪽은 업무가 바뀔 때, 이쪽은 스키마가
  바뀔 때 바뀐다 — `at` 이 저쪽에서는 `datetime.time` 이고 여기서는 `Time` 이다.
- **채번 `id` 가 없다.** PK 가 `(zone_id, iso_weekday, at)` 자연키다(D9) — 이 전환점을
  가리키는 FK 가 없고(이력은 좌표를 FK 가 아니라 값으로 복사한다), 좌표가 곧 신원이라
  채번한 id 를 두면 그 유일성을 UNIQUE 로 한 벌 더 걸어야 한다. `DeviceRow` 가 같은
  모양이다(그쪽은 MAC).
- **`setpoint_c IS NULL` 은 "끄기 또는 규칙" 이다 — 더 이상 "끄기" 와 동의어가 아니다**
  (S3 정정, 2026-09-21). `OFF`·`RULE` 둘 다 이 칸을 비운다. 아래 온도 CHECK 가 여전히
  `IS NULL OR` 로 시작하는 이유는 그대로다 — NULL 까지 범위로 재면 두 값 다 적을 수
  없어진다. **어느 쪽인지는 `setpoint_c` 가 아니라 `kind` 가 가른다** — 바로 아랫줄.
- **`kind` 는 `setpoint_c`·`rule` 이 못 가르는 것을 명시로 적는 칸이다**(NOT NULL).
  `SETPOINT`·`OFF`·`RULE` 세 값이고(S3), 도메인 `ZoneSchedule.kind` 가 이제 독립 필드다 —
  `RULE` 도 `setpoint_c IS NULL` 이라 그 값 하나로는 `OFF` 와 못 가른다.
  `ck_zone_schedules_kind_value` 가 `kind`·`setpoint_c`·`rule` 세 칸의 짝을 강제한다.
  마이그레이션 정본은 `20260920_0001`(칼럼 신설) · `20260921_0001`(`RULE` 확장).
- **`rule` 은 `kind=RULE` 일 때만 값이 있는 jsonb 다**(nullable). `JSONB(none_as_null=True)`
  로 선언한다 — 기본값 그대로면 파이썬 `None` 이 `'null'::jsonb` 로 나가
  `rule IS NULL`/`rule IS NOT NULL` 로 재는 CHECK 와 조회가 SQL 층에서 조용히 깨진다
  (선례: `stores.business_hours`, `orm/store.py`). 모양은
  `ck_zone_schedules_rule_shape` 가 잰다(jsonpath) — 정본은 도메인
  `ZoneScheduleRule`·마이그레이션 `20260921_0001`(`RULE` 확장) ·
  `20260921_0002`(`action` 멤버십 추가).
- **`memo` 는 전환점에 붙는 메모다**(nullable). 저장 단위가 전환점이라 붙을 자리가 여기다 —
  사장님이 온도 바꾸기 시트에서 적고, 그 값을 실어 나르는 것은 이미 있던 시간표 조회·저장
  창구다(새 표도 새 창구도 서지 않는다). 마이그레이션 정본은 `20260915_0002`.
- FK: `ZoneScheduleRow.zone_id → zones.id`(ON DELETE CASCADE, orm/zone.py)는 대상 테이블이
  같은 Base.metadata 에 매핑된 뒤에야 붙는다 — 문자열 대상이라 import 순서는 무관하고,
  배럴(orm/__init__.py)이 전 엔티티 전량 등록을 보장한다.
- **CASCADE 다.** 존이 없으면 시간표가 무의미하고, 이력처럼 남겨 둘 값도 아니다 — 그래서
  존 삭제 슬롯(`PostgresZoneRepository.delete`)이 이 테이블 때문에 늘어나지 않는다.
  그 슬롯의 docstring 이 지는 것은 *지울 수 없어 귀속만 푸는* 참조들이다.
- `store_id` 가 없다. 제어 질의가 `aircons.zone_id → 전환점` 이라 매장 축으로 긁을 자리가
  없고, 두면 `zones.store_id` 와 두 벌이라 존이 옮겨갈 때 갱신 누락이 생긴다(D3).
- DB CHECK 를 `__table_args__` 에 미러링한다(D25 — ORM 이 스키마 진실원). 마이그레이션
  정본은 `20260821_0001`.
- 별도 인덱스가 없다. 조회가 *"그 요일에서 `at` 보다 앞선 마지막"* 이라 PK 앞머리
  `(zone_id, iso_weekday)` 탐색으로 닫힌다.
- `relationship()` 없음 — 존+시간표 조회는 명시 join 유지(레포 전역 0개).
"""

from __future__ import annotations

import uuid
from datetime import datetime, time
from typing import Any, Optional

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    PrimaryKeyConstraint,
    SmallInteger,
    Text,
    Time,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from app.core.domain.models.zone.enums.schedule_kind import ScheduleKind
from app.core.domain.models.zone.schedule import (
    MAX_ISO_WEEKDAY,
    MAX_MEMO_LENGTH,
    MAX_SETPOINT_C,
    MIN_ISO_WEEKDAY,
    MIN_SETPOINT_C,
)

from app.core.adapters.outbound.persistence.orm.base import Base


def _sql_values(enum_type) -> str:
    """도메인 enum 의 값 목록을 CHECK 제약에 넣을 SQL 리터럴로 만든다.

    값 목록을 손으로 베끼면 도메인과 스키마가 갈린다 — enum 에 값이 하나 늘 때 한쪽만
    고치는 사고가 난다. `orm/zone.py`·`orm/zone_operation_mode.py`·`orm/member.py`·
    `orm/zone_schedule_change.py` 가 같은 이유로 같은 helper 를 든다(어댑터가 도메인을
    참조하는 방향이라 헥사고날 레이어 계약 `adapters → domain.models` 에 어긋나지
    않는다). 실제 DB 반영은 마이그레이션이 별도로 진다.
    """
    return ", ".join(f"'{member.value}'" for member in enum_type)


class ZoneScheduleRow(Base):
    """`zone_schedules` 테이블 — 존 시간표의 전환점 하나.

    - 값 상수 셋(요일 1~7 · 온도 18~30 · 메모 길이 상한)의 정본은 도메인 `ZoneSchedule` 이
      든 상수다. 아래 CHECK 가 그 상수들에서 조립되므로 한쪽만 움직이는 사고가 나지 않는다.
      실제 DB 반영은 마이그레이션이 별도로 진다(그쪽은 그 시점 스냅샷 리터럴이다).
    - 같은 존 같은 요일 같은 시각에 두 값이 못 생기는 것은 PK 가 진다. 저장 전에 같은
      판정을 한 벌 더 하는 것은 저장소가 존 락 안에서 내는 좌표 선판정이다 —
      여기까지 오면 PK 위반이 트랜잭션을 통째로 못 쓰게 만들어 번역 없는 500 이 되기
      때문이다.
    """

    __tablename__ = "zone_schedules"
    __table_args__ = (
        # 컬럼 선언 순서가 아니라 이 제약이 PK 컬럼 순서를 못박는다 — 조회가
        # `(zone_id, iso_weekday)` 앞머리 탐색이라 순서가 뒤집히면 그 탐색이 사라진다
        # (`SensorReadingRow` 가 같은 이유로 같은 모양이다).
        PrimaryKeyConstraint("zone_id", "iso_weekday", "at", name="pk_zone_schedules"),
        # 제약 이름은 **완성형 하드코딩**이다. `NAMING_CONVENTION` 에 `ck` 키가 일부러
        # 없어서(base.py 참조) 조합이 아니라 이 이름 그대로 나간다.
        CheckConstraint(
            f"iso_weekday BETWEEN {MIN_ISO_WEEKDAY} AND {MAX_ISO_WEEKDAY}",
            name="ck_zone_schedules_weekday",
        ),
        # `IS NULL OR` 가 앞에 서야 "끄기" 가 표현된다 — NULL 을 범위로 재면 끄기 전환점이
        # 저장될 수 없다.
        CheckConstraint(
            f"setpoint_c IS NULL OR setpoint_c BETWEEN {MIN_SETPOINT_C} AND {MAX_SETPOINT_C}",
            name="ck_zone_schedules_temp",
        ),
        # 메모도 `IS NULL OR` 로 시작한다 — 안 적은 전환점이 정상이고, 그것이 이 칸의
        # 대부분이다. 길이를 `Text` 대신 CHECK 으로 재는 이유는 이 레포가 문자열 컬럼을
        # 전부 `Text` 로 두기 때문이다(varchar(n) 이 한 자리도 없다) — 상한을 타입에
        # 박으면 이 표만 다른 어휘를 쓰고, 상한을 옮길 때 타입 변경 마이그레이션이 된다.
        CheckConstraint(
            f"memo IS NULL OR char_length(memo) <= {MAX_MEMO_LENGTH}",
            name="ck_zone_schedules_memo_length",
        ),
        # 멤버십 — 어휘에 값이 늘면 `_sql_values` 가 이 목록을 자동으로 늘린다(형제 다섯
        # ORM 과 같은 관행). `RULE` 은 이미 `ScheduleKind` 의 멤버다(S3, `20260921_0001`) —
        # 그 값이 더해질 때 이 CHECK 는 손대지 않고도 세 값을 받았다. 손대야 했던 것은
        # 아래 짝 CHECK 쪽이다.
        CheckConstraint(f"kind IN ({_sql_values(ScheduleKind)})", name="ck_zone_schedules_kind"),
        # 짝 — `kind` 와 `setpoint_c`·`rule` 의 **관계**를 재는 것이라 멤버십과 다른
        # 조건이고, `_sql_values` 로 못 조립한다(S3 — 세 갈래로 늘어났다. 정본은 설계 문서
        # `ck_zone_schedules_kind_value`).
        CheckConstraint(
            f"(kind = '{ScheduleKind.SETPOINT.value}' AND setpoint_c IS NOT NULL AND rule IS NULL)"
            f" OR (kind = '{ScheduleKind.OFF.value}' AND setpoint_c IS NULL AND rule IS NULL)"
            f" OR (kind = '{ScheduleKind.RULE.value}' AND setpoint_c IS NULL AND rule IS NOT NULL)",
            name="ck_zone_schedules_kind_value",
        ),
        # `rule` 의 모양 — 조건 1~2개, 비교·행동 멤버십·기준값·행동·값 칸이 규칙을 지키는지
        # jsonpath 로 잰다. NULL 은 통과다(`kind != RULE` 인 행). 실측(2026-09-20 최초,
        # `action` 멤버십은 2026-09-21 추가 — 둘 다 로컬 PostgreSQL 17)으로 검증된 식을
        # 그대로 쓴다 — ⚠️ **도메인만 잡는 것은 셋이 아니라 열하나다**(S5 검수 4번
        # 재실측, 2026-09-21). `threshold_c` 소수·하한(AT_MOST) ≥ 상한(AT_LEAST) 역전·
        # 조건 키 누락 외에도 `AT_LEAST`/`AT_MOST` 각 둘·`id` 빈 문자열·`id` 중복·조건
        # 안의 모르는 키·`setpoint_c` 소수·`id` 가 문자열이 아님·`rules` 원소가 객체가
        # 아님을 이 CHECK 가 못 잡는다 — 전부 도메인(`ZoneScheduleRule`·`RuleCondition`)
        # 의 몫이다. 목록의 정본은 `tests/integration/test_zone_schedules_migration_db.py`
        # 의 `test_rule_shape_lets_the_eleven_domain_only_cases_through`.
        # 온도 상수(18·30)는 이 파일이 이미 든 `MIN/MAX_SETPOINT_C` 에서 조립한다 — 규칙
        # 조건의 `setpoint_c` 도 같은 사람이 고르는 값의 상식 범위라서다.
        #
        # `"AT_LEAST"`·`"AT_MOST"`·`"SETPOINT"`·`"OFF"` 를 `RuleComparison`·`RuleAction`
        # enum 을 거치지 않고 리터럴 문자열로 박는다 — `_sql_values(enum_type)` 는 `IN
        # (...)` 멤버십 목록만 조립하는데, 여기는 jsonpath 필터 식 안에서 `!=`/`==` 비교
        # 항으로 쓰여 그 helper 가 조립하는 모양과 다르다. `kind` 멤버십 CHECK(위)가 짝인
        # 이유는 그쪽은 평범한 `IN (...)` 이라 `_sql_values` 가 그대로 맞기 때문이다.
        CheckConstraint(
            "rule IS NULL OR ("
            "jsonb_typeof(rule) = 'object'"
            " AND rule ?& array['rules'] AND rule - 'rules' = '{}'::jsonb"
            " AND jsonb_typeof(rule->'rules') = 'array'"
            " AND jsonb_array_length(rule->'rules') BETWEEN 1 AND 2"
            ' AND NOT rule @? \'$.rules[*] ? (@.comparison != "AT_LEAST" && @.comparison != "AT_MOST")\''
            ' AND NOT rule @? \'$.rules[*] ? (@.action != "SETPOINT" && @.action != "OFF")\''
            " AND NOT rule @? '$.rules[*] ? (@.threshold_c.type() != \"number\")'"
            ' AND NOT rule @? \'$.rules[*] ? (@.action == "SETPOINT" && !(@.setpoint_c.type() == "number"))\''
            ' AND NOT rule @? \'$.rules[*] ? (@.action == "OFF" && @.setpoint_c.type() == "number")\''
            f' AND NOT rule @? \'$.rules[*] ? (@.setpoint_c.type() == "number"'
            f" && (@.setpoint_c < {MIN_SETPOINT_C} || @.setpoint_c > {MAX_SETPOINT_C}))'"
            ")",
            name="ck_zone_schedules_rule_shape",
        ),
    )

    zone_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("zones.id", ondelete="CASCADE"))
    # 1=월 … 7=일(ISO). Postgres 의 `dow` 는 0=일이라 한 칸 밀린다 — 두 규약이 한
    # 코드베이스에 섞이면 요일이 하루씩 어긋난 채 조용히 돈다.
    iso_weekday: Mapped[int] = mapped_column(SmallInteger)
    # 시간대를 안 붙인다. 매장 벽시계의 시각이라 UTC 오프셋을 실을 값이 아니고, KST 로
    # 접는 것은 `now` 를 쥔 바깥의 일이다.
    at: Mapped[time] = mapped_column(Time)
    setpoint_c: Mapped[Optional[int]] = mapped_column(SmallInteger, default=None)
    # 전환점 종류 — `SETPOINT`·`OFF`·`RULE`(S3). 도메인 `ZoneSchedule.kind` 가 독립 필드로
    # 승격했으니 이 칼럼도 저장값 그대로 왕복한다(계산으로 되짚지 않는다). `Text` 인
    # 이유는 이 레포의 문자열 컬럼이 전부 `Text` 라서다(`varchar(n)` 이 한 자리도 없다).
    kind: Mapped[str] = mapped_column(Text)
    # `kind=RULE` 일 때만 값이 있다(S3). `none_as_null=True` — 파이썬 `None` 을 JSONB
    # `null` 리터럴이 아니라 SQL NULL 로 내보낸다(근거는 `orm/store.py` 의
    # `business_hours` 같은 선언 — 안 그러면 `rule IS NULL` CHECK·조회가 SQL 층에서
    # 조용히 깨진다). NULL 표현 선언의 정본은 `tests/unit/test_orm_conventions.py` 의
    # `_NULLABLE_JSONB_NULL_SPELLING` 이다.
    rule: Mapped[Optional[dict[str, Any]]] = mapped_column(JSONB(none_as_null=True), default=None)
    # 사장님이 *"왜 이 온도인가"* 를 적는 칸. NULL 이 **안 적었다**이고 빈 문자열과 갈린다 —
    # 저장이 그 둘을 접지 않는 것은 도메인 `ZoneSchedule.memo` 와 같은 근거다.
    memo: Mapped[Optional[str]] = mapped_column(Text, default=None)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
