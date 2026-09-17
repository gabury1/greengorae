"""`ZoneScheduleChangeRepository` 포트의 Postgres 구현.

바뀐 전환점 한 묶음을 남기고, 묶음 하나와 쿨다운이 볼 시각 하나를 찾아 읽는다. 업무 판정은
지지 않는다 — 좌표·
어휘 규칙은 엔티티가, *"이 묶음을 아직 확장할 수 있나"* 는 확장 창구가 이미 말했고, 여기는
행과 엔티티 사이를 오가며 문장을 발행할 뿐이다.

- **raw `text()` 가 없다.** 조회도 쓰기도 `orm/*` 매핑(`__table__`)에 SQLAlchemy Core
  표현식을 얹어 짠다.
- **`zones` 도 `members` 도 안 읽는다.** 이 파일이 아는 표는 `zone_schedule_changes` 하나다
  — 이름을 얹는 조인은 조회 갈래(`PostgresZoneScheduleChangeQueries`)의 일이고, 정본은
  엔티티를 주고받는 자리라 이름을 실을 칸이 없다.
- **에러 번역이 없다.** 부재는 예외가 아니라 빈 목록이고 `IntegrityError` 는 무번역으로
  나간다. 번역을 지는 자리를 한 층 위(유즈케이스)로 골랐기 때문이며, 근거의 정본은 포트
  docstring 이다.

## 다건 INSERT — 묶음이 한 문장이다

같은 `group_id` 를 든 행들이 목록 하나로 와서 문장 하나로 저장된다. 행마다 INSERT 를 돌면
확장 한 번이 여러 번의 왕복이 되고, 중간에 터졌을 때 **묶음이 반쯤 남는다** — 그때
추적 화면이 그 저장을 반쪽만 그린다. 이 레포에서 다건 `.values([…])`
를 쓰는 자리가 여기라, 발행 문장을 계약 테스트가 문자열로 못박는다
(`tests/unit/test_zone_schedule_change_repository_contract.py`).

## 락을 잡지 않는다 — 이 표에는 잡을 것이 없다

형제 저장소 둘(`postgres_zone_schedule_repository` · `postgres_zone_operation_mode_repository`)
은 `zones` 를 먼저 잠근다. 여기는 안 잡는다: 그쪽 락은 *"같은 존을 동시에 고치는 둘"* 을
줄 세우는 장치인데, 이 표는 **저장되기만 하고 안 바뀌는 행**이라 줄 세울 경합이 없다. 이력을
남기는 호출은 시간표를 고치는 트랜잭션 안에서 일어나고(그 트랜잭션이 이미 존을 잠갔다),
`write_tx` 가 **주변 트랜잭션에 합류**하므로 이 슬롯의 INSERT 도 그 락 안에서 난다.

NOTE 그래서 **락 순서 사슬이 늘지 않는다.** `zones → …` 사슬(정본은
`postgres_zone_repository` 모듈 docstring)에 이 표가 새 잎으로 붙는 것은 합류한 트랜잭션
쪽이고, 이 파일이 스스로 여는 순서는 없다. 여기서 `zones` 를 따로 잠그기 시작하면 같은
사슬을 두 파일이 각자 그리게 된다.

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 자기 세션을 만들지
  않는다(엔진 주입이 아닌 것은 형제 저장소들과 동형).
"""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone_schedule_change import ZoneScheduleChangeRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.ports.repositories.zone_schedule_change_repository import (
    FEEDBACK_CAUSES,
    ZoneScheduleChangeRepository,
)


def _coordinate_weekday(rows):
    """정렬용 요일 — 좌표 두 벌 중 **있는 쪽**을 센다.

    생성 행은 `before_*` 가, 삭제 행은 `after_*` 가 비어 있다. 어느 한쪽만 보고 정렬하면
    그 갈래가 NULL 로 몰려 묶음 안의 차례가 좌표 순이 아니게 된다.
    """
    return func.coalesce(rows.c.after_iso_weekday, rows.c.before_iso_weekday)


def _coordinate_at(rows):
    """정렬용 시각 — 형제 함수와 같은 규약."""
    return func.coalesce(rows.c.after_at, rows.c.before_at)


class PostgresZoneScheduleChangeRepository(ZoneScheduleChangeRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다**(형제 어댑터들과 같은 규율).

    ## 그 구분의 예외가 셋이다 — 조회 슬롯 셋 다 `read_tx()` 로 연다

    `find_by_group` · `find_latest_group` · `find_last_feedback_adjusted_at` 은 **주변
    `UnitOfWork` 세션이 있으면 빌려 쓴다.** 없으면 자기 세션을 여니, 경계 밖에서 부르는
    호출자의 동작은 한 톨도 안 바뀐다.

    예외의 근거는 **고칠 셈으로 읽는 자리**가 이 슬롯들의 호출자 중에 있다는 것이다.
    확장(`ExpandFeedbackUsecase`)은 존 락을 잡은 뒤 `find_latest_group` 으로 *"이게 아직
    마지막 묶음인가"* 를 다시 묻고, 피드백 접수(`CreateFeedbackUsecase`)는 같은 락 뒤에서
    `find_last_feedback_adjusted_at` 으로 연속 입력 제한을 잰다. 둘 다 저장소 쓰기 슬롯의
    콜백 안이라(락을 잡는 것이 그 슬롯의 첫 단계다) 이 읽기가 그 트랜잭션의 세션을 빌려야
    락 뒤의 세상을 본다 — 자기 세션을 열면 락은 쓰기만 줄 세우고 판정 재료는 낡은 채라,
    옛 묶음에 새 행을 얹거나 연타를 그대로 통과시킨다.

    NOTE **`record` 의 반환값 규약은 그대로다.** 한 트랜잭션 안에서 *"방금 남긴
    행"* 을 다시 읽을 일이 생겨도 그 값은 `record` 가 돌려준다 — 그래서 이 슬롯이
    `RETURNING` 행으로 엔티티를 재구성해 돌려주고, 조회 슬롯이 합류하게 된 뒤에도 그 모양을
    안 바꾼다(합류는 *"경계 안에서 읽는다"* 지 *"경계 안에서 되읽는다"* 가 아니다).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _change(row: RowMapping) -> ZoneScheduleChange:
        """행 → `ZoneScheduleChange` **정본 복원**. 저장값 그대로 세운다.

        `support/zone_row_converters.py` 로 올리지 않는다 — 그 파일이 존재하는 이유는 같은
        행 모양을 **두 갈래**(정본 저장소·조회 구현)가 세워서인데, 이력 축의 조회 갈래
        (`PostgresZoneScheduleChangeQueries`)는 엔티티를 안 세운다: 그쪽이 내는 것은 이름을
        얹은 투영이라 이력 행을 통째로 복원할 일이 없다. 둘째 갈래가 서는 날 그때 올린다.

        `kind`·`cause` 는 저장에서 `Text` 이고 엔티티에서 enum 이다 — 그 번역은 pydantic 이
        어휘 값으로 세우며, 어휘 밖 문자열은 저장 CHECK 가 이미 막았다.
        """
        return ZoneScheduleChange(
            id=row["id"],
            group_id=row["group_id"],
            store_id=row["store_id"],
            zone_id=row["zone_id"],
            before_iso_weekday=row["before_iso_weekday"],
            before_at=row["before_at"],
            after_iso_weekday=row["after_iso_weekday"],
            after_at=row["after_at"],
            kind=row["kind"],
            before_c=row["before_c"],
            after_c=row["after_c"],
            cause=row["cause"],
            actor_member_id=row["actor_member_id"],
            created_at=row["created_at"],
        )

    # ------------------------------------------------------------------ #
    # 기록                                                                 #
    # ------------------------------------------------------------------ #

    def record(self, *, changes: list[ZoneScheduleChange]) -> list[ZoneScheduleChange]:
        """이력 묶음을 저장한다 — 문장 하나.

        **빈 목록이면 아무 문장도 발행하지 않는다.** `VALUES` 가 비어 있는 INSERT 는 SQL 로
        성립하지 않으므로 표현식을 만들 수 없고, 그때 이 호출의 뜻은 *"남길 것이 없다"* 라
        0행이 곧 답이다.

        **`created_at` 을 안 싣는다.** `server_default now()` 가 트랜잭션 시계를 찍어 한
        묶음의 행이 전부 같은 시각을 갖는다 — *"마지막 묶음"* 판정과 추적 목록의 정렬이 그
        성질 위에 선다(포트 docstring). 엔티티가 든 `created_at` 은 여기서 버려지고, 반환은
        저장된 값으로 다시 세운다.
        """
        if not changes:
            return []

        rows = ZoneScheduleChangeRow.__table__
        with write_tx(self.session_factory) as session:
            inserted = (
                session.execute(
                    pg_insert(rows)
                    .values(
                        [
                            {
                                "id": change.id,
                                "group_id": change.group_id,
                                "store_id": change.store_id,
                                "zone_id": change.zone_id,
                                "before_iso_weekday": change.before_iso_weekday,
                                "before_at": change.before_at,
                                "after_iso_weekday": change.after_iso_weekday,
                                "after_at": change.after_at,
                                "kind": change.kind.value,
                                "before_c": change.before_c,
                                "after_c": change.after_c,
                                "cause": change.cause.value,
                                "actor_member_id": change.actor_member_id,
                            }
                            for change in changes
                        ]
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .all()
            )
        # 저장된 행으로 재구성해 돌려준다(입력 목록이 아니다) — `created_at` 이 DB 것이라
        # 되읽지 않으면 응답이 앱이 지은 시각을 말하게 된다. 순서는 `VALUES` 순서라 호출자가
        # 준 차례 그대로이고, 그 차례를 여기서 다시 정하지 않는다: 무엇이 먼저 바뀌었나가
        # 아니라 **함께 바뀌었다**가 이 묶음의 뜻이다.
        return [self._change(row) for row in inserted]

    # ------------------------------------------------------------------ #
    # 조회                                                                 #
    # ------------------------------------------------------------------ #

    def find_by_group(self, *, store_id: UUID, group_id: UUID) -> list[ZoneScheduleChange]:
        rows = ZoneScheduleChangeRow.__table__
        # 경계 술어가 이 표의 컬럼 하나로 걸린다 — 형제 저장소(`zone_schedules`)와 갈리는
        # 자리다(그쪽은 컬럼이 없어 `zones` 조인으로 건다). 빼면 클라이언트가 준 묶음 id
        # 하나로 남의 매장 이력을 읽고 그 좌표까지 확장하게 된다.
        statement = (
            select(rows)
            .where(rows.c.group_id == group_id, rows.c.store_id == store_id)
            # 정렬을 저장소가 진다 — 한 묶음은 같은 시각에 저장돼 시각으로 차례가 안 정해지고,
            # 화면은 시간표와 같은 좌표 차례로 그려야 사람이 대조할 수 있다.
            .order_by(_coordinate_weekday(rows), _coordinate_at(rows))
        )
        # `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌린다(클래스 docstring 의
        # "그 규율의 예외"). 없으면 자기 세션을 여니 경계 밖 호출자의 동작은 안 바뀐다.
        with read_tx(self.session_factory) as session:
            found = session.execute(statement).mappings().all()
        return [self._change(row) for row in found]

    def find_last_feedback_adjusted_at(self, *, zone_id: UUID) -> datetime | None:
        """피드백 계열이 마지막으로 조정한 시각 — **시각 하나만 싣고 온다.**

        행을 통째로 세워 버리지 않는다. 부르는 쪽이 쓰는 것이 `created_at` 하나라, 나머지
        열넷을 실어 오면 그만큼이 읽는 사람에게 *"여기서 그 값들도 본다"* 로 읽힌다.

        까닭 술어는 `FEEDBACK_CAUSES` 가 든다 — 어느 둘인지를 여기서 글자로 다시 적으면
        어휘가 바뀐 날 이 문장만 옛 목록을 든 채 남는다.
        """
        rows = ZoneScheduleChangeRow.__table__
        statement = (
            select(rows.c.created_at)
            .where(
                rows.c.zone_id == zone_id,
                # 저장에서 `cause` 는 `Text` 라 어휘가 아니라 그 값으로 견준다(`record` 와 같다).
                rows.c.cause.in_([cause.value for cause in FEEDBACK_CAUSES]),
            )
            # `zone_id` 술어 + `created_at DESC` 는 인덱스
            # `ix_zone_schedule_changes_zone_created` 의 앞머리 그대로다. 까닭 술어는 그
            # 인덱스가 안 드니 고른 행 위에서 걸러진다 — 한 존의 이력이 그만큼 짧다.
            .order_by(rows.c.created_at.desc())
            .limit(1)
        )
        # `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌린다(클래스 docstring 의
        # "그 규율의 예외"). 이 슬롯은 존 락 뒤에서 불리므로 그 합류가 판정의 전제다.
        with read_tx(self.session_factory) as session:
            found = session.execute(statement).mappings().all()
        # 빈 결과가 그대로 *"잰 적 없는 존"* 이다 — 부재를 따로 분기하지 않는다(포트 docstring).
        return found[0]["created_at"] if found else None

    def find_latest_group(self, *, zone_id: UUID) -> list[ZoneScheduleChange]:
        """그 존의 마지막 묶음 전부 — **문장 하나**다.

        묶음 id 를 먼저 읽고 그 값으로 다시 묻는 두 왕복으로 하지 않는다. 갈리면 그 사이에
        새 이력이 저장돼 *"방금 고른 마지막"* 과 *"지금 읽는 묶음"* 이 다른 것을 가리킬 수
        있고, 읽는 쪽은 그 어긋남을 알 방법이 없다.

        안쪽 SELECT 의 동점 키(`id`)는 **장식이 아니다.** 한 트랜잭션에 두 묶음이 저장되면
        (오늘 그 경로는 없지만 막는 것도 없다) 시각이 같아 어느 묶음이 마지막인지 정해지지
        않는다 — 그때 이 슬롯이 호출마다 다른 답을 내는 것이 최악이라 순서를 못박는다.

        이력이 없으면 안쪽이 NULL 을 내고 `group_id = NULL` 은 어떤 행도 안 고른다 — 빈
        목록이 그대로 답이라 부재를 따로 분기하지 않는다.
        """
        rows = ZoneScheduleChangeRow.__table__
        # `WHERE zone_id = ? ORDER BY created_at DESC` 는 인덱스
        # `ix_zone_schedule_changes_zone_created` 의 앞머리 그대로다(방향까지).
        latest_group = (
            select(rows.c.group_id)
            .where(rows.c.zone_id == zone_id)
            .order_by(rows.c.created_at.desc(), rows.c.id.desc())
            .limit(1)
            .scalar_subquery()
        )
        statement = (
            select(rows)
            .where(rows.c.group_id == latest_group)
            .order_by(_coordinate_weekday(rows), _coordinate_at(rows))
        )
        # `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌린다(클래스 docstring 의
        # "그 규율의 예외"). 없으면 자기 세션을 여니 경계 밖 호출자의 동작은 안 바뀐다.
        with read_tx(self.session_factory) as session:
            found = session.execute(statement).mappings().all()
        return [self._change(row) for row in found]
