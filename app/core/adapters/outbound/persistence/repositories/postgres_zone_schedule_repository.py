"""adapters/outbound · PostgresRepository — `ZoneScheduleRepository` 포트의 Postgres 구현.

한 존의 전환점 목록을 읽고 통째로 갈아 끼운다. 업무 판정은 지지 않는다 — 범위 검사는
엔티티가, 목록 안 좌표 충돌 선판정은 도메인 서비스가 이미 걸었고, 여기는 행과 엔티티 사이를
오가며 문장을 발행할 뿐이다.

- **raw `text()` 가 없다.** 조회도 교체도 `orm/*` 매핑(`__table__`)에 SQLAlchemy Core
  표현식을 얹어 짠다.
- **`zones` 를 읽는다.** `zone_schedules` 에 `store_id` 컬럼이 없어서(D3) 매장 경계가
  그 조인·그 락으로만 걸린다. 저장소 교차는 아니다 — import-linter 독립성 계약의 노드는
  `postgres_*` 모듈이고 `orm/*` 은 공유 헬퍼라 빠져 있다(선례: `postgres_node_repository`
  의 `HubRow` 읽기, `postgres_zone_repository` 의 `AirconRow` 쓰기).
- **에러 번역이 없다.** 부재는 예외가 아니라 빈 목록이고 `IntegrityError` 는 무번역으로
  나간다. 어휘가 없어서가 아니라 번역을 지는 자리를 한 층 위(유즈케이스)로 골랐기
  때문이다 — 근거의 정본은 포트 docstring 이다.

## 다건 INSERT — 이 파일이 첫 사례다

이 레포의 프로덕션 코드에 다건 `.values([...])` 선례가 **0건**이었다(단건
`ON CONFLICT DO UPDATE` 는 셋 — `postgres_hub_repository.announce` ·
`postgres_node_repository` · `postgres_member_repository`). 유일한 다건은 `dev_seed.py` 인데
그 파일이 스스로 *"프로덕션 배포 전 제거 대상"* 이라 선례로 인용할 수 없다. 그래서 발행되는
문장 자체를 계약 테스트가 문자열로 못박는다
(`tests/unit/test_zone_schedule_repository_contract.py`).

문장을 목록당 **하나**로 내는 것이 이 슬롯의 성질이다. 행마다 INSERT 를 돌면 존당 여섯 번의
왕복이 되고, 중간에 터졌을 때 몇 행까지 들어갔는지가 문장 수만큼 갈린다.

## 락 순서 — `zones → zone_schedules`

정본 사슬은 `zones → aircons → hubs → nodes` 다(`postgres_zone_repository` 모듈 docstring).
이 파일은 그 사슬의 **머리만 쓰고** 뒤에 새 잎을 단다 — 존을 먼저 잠그고 그 다음 시간표를
지우고 넣는다. aircons 이하는 이 파일이 만지지 않으므로 두 사슬이 `zones` 에서만 만난다.

**뒤집으면 무슨 일이 나나.** 시간표를 먼저 건드리고 존을 나중에 잠그면, 같은 존을 대상으로
"시간표 저장" 과 "존 삭제"(그쪽은 `zones` → `aircons` 순서다)가 겹치는 순간 서로의 락을
기다린다 — `OperationalError: deadlock detected` 이고 번역기가 없으니 **무번역 500** 이다.
그리고 락보다 먼저 발행된 DELETE 는 경계 판정 밖이라, 남의 매장 존의 시간표를 지운 뒤에야
거절하는 경로가 열린다.

**다만 "존을 먼저 잡는 쪽이 전부" 는 참이 아니다.** 존 행에 락을 거는 것은 명시적인
SELECT 만이 아니다 — `zones` 를 FK 로 가리키는 자식 표에 INSERT 하면 Postgres 가 부모 행에
`FOR KEY SHARE` 를 **자동으로** 잡는다. 그런 자식이 다섯이고(`aircons` · `zone_schedules` ·
`comfort_feedback` · `zone_operation_modes` · `zone_schedule_changes`), 그중
`postgres_feedback_repository.create` 는 존 락을 명시로 잡지 않고 `comfort_feedback` 을
바로 넣는다. `create_feedback_usecase` 가 그 INSERT 와 이 파일의 `replace_all` 을 한
`UnitOfWork` 에 담으므로, 한 트랜잭션이 **KEY SHARE 를 쥔 채 존 락으로 올라간다**.

## 락 강도 — `FOR NO KEY UPDATE`

그래서 존 락을 `FOR UPDATE` 로 잡으면 안 된다. 같은 존에 손님 둘이 동시에 누르면 KEY SHARE
둘은 양립하지만 이어지는 승격 둘이 서로를 기다린다 — `DeadlockDetected` 이고 번역기가 없어
**무번역 500** 이다(실측: `FOR UPDATE` 는 한쪽이 죽고 `FOR NO KEY UPDATE` 는 둘 다 통과).

강도를 낮춰도 이 락이 노린 것은 그대로 산다. 셋 다 실 Postgres 로 쟀다.
- `FOR NO KEY UPDATE` 끼리는 **충돌한다** → 동시 통짜 교체 직렬화가 그대로 산다.
- `DELETE FROM zones` 는 그 행에 `FOR UPDATE` 강도를 잡으므로 **여전히 막힌다** → 존이
  중간에 사라지는 것을 막는 성질도 그대로다.
- 잃는 것은 같은 존 자식 FK INSERT 를 커밋까지 막던 것 하나뿐이고, 그건 애초에 이 락이
  노린 것이 아니다 — 시간표 행의 원자성은 같은 트랜잭션 안의 DELETE→INSERT 가 진다.

선례는 `postgres_node_repository` 의 (0) 문장이다. 그쪽도 자식 쓰기가 자동으로 잡는 락과
명시 `FOR UPDATE` 가 부딪히는 같은 실패 모드를 겪고 강도를 낮췄다.

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 자기 세션을 만들지
  않는다(엔진 주입이 아닌 것은 형제 저장소들과 동형).
"""

from __future__ import annotations

from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.orm.zone_schedule import ZoneScheduleRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


class PostgresZoneScheduleRepository(ZoneScheduleRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다**(형제 어댑터 `PostgresZoneRepository` 와 같은 규율).
    `replace_all` 은 락 SELECT → DELETE → INSERT 셋을 그 한 세션 안에서 낸다.

    NOTE 그 읽기/쓰기 구분 규율의 대가: 한 트랜잭션 안에서 저장한 뒤 같은 값을 다시 읽어
    응답에 싣는 창구는 `replace_all` 의 반환값을 쓰면 되고, 그래서 이 슬롯이 `RETURNING`
    행으로 엔티티를 재구성해 돌려준다.

    ## 그 규율의 예외가 하나다 — `find_all` 은 `read_tx()` 로 연다

    **주변 `UnitOfWork` 세션이 있으면 빌려 쓴다.** 없으면 자기 세션을 여니, 경계 **밖**에서
    부르는 호출자(`GetZoneScheduleUsecase` · `SaveZoneScheduleUsecase` ·
    `CreateFeedbackUsecase` · `ExpandFeedbackUsecase`)의 동작은 한 톨도 안 바뀐다.

    예외의 근거는 **고칠 셈으로 읽는 자리**가 이 슬롯의 호출자 중에 있다는 것이다.
    되돌리기(`RevertScheduleChangeUsecase`)는 여기서 읽은 목록을 그대로 되짚어
    `replace_all` 로 **되쓴다** — 읽기와 쓰기 사이가 갈리면 그 사이에 앉은 남의 저장이
    통짜 교체에 덮인다. 락은 쓰기만 줄 세우지 읽은 값의 낡음은 못 막으므로, 그 창을 닫는
    유일한 방법이 판정과 쓰기를 한 트랜잭션에 넣는 것이다.

    NOTE **저장 창구(`SaveZoneScheduleUsecase`)는 이 예외를 아직 안 쓴다.** 그쪽이 되쓰는
    값은 클라이언트가 통째로 들고 온 payload 라 락이 줄 세우면 값은 안 잃고, 잃는 것은
    이력의 `before_c` 하나다(그 클래스 NOTE 가 자백해 뒀다). 성질이 다르므로 한 판에 같이
    안 옮긴다.

    **`replace_all` 은 그대로 `write_tx()` 다.** 어느 헬퍼를 쓰는지로 읽기/쓰기를 가르는
    규율은 이 예외 뒤에도 산다 — `read_tx` 는 커밋하지 않는다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _schedule(row: RowMapping) -> ZoneSchedule:
        """행 → `ZoneSchedule` **정본 복원**. 저장값 그대로 세운다.

        `support/zone_row_converters.py` 로 올리지 않는다 — 그 파일이 존재하는 이유는
        같은 행 모양을 **두 갈래**(정본 저장소·조회 구현)가 세워서인데, `zone_schedules`
        에는 오늘 조회 갈래가 없다(이 판이 여는 Queries 는 모드와 이력 축이다). 둘째
        갈래가 서는 날 그때 올린다.

        `updated_at` 은 엔티티에 없어 버려진다 — 그 컬럼은 "언제 저장됐나" 라는 저장
        메타이고, 업무 판정이 읽는 값이 아니다(전환점의 뜻은 좌표와 `setpoint_c` 가
        전부다).
        """
        return ZoneSchedule(
            zone_id=row["zone_id"],
            iso_weekday=row["iso_weekday"],
            at=row["at"],
            setpoint_c=row["setpoint_c"],
        )

    # ------------------------------------------------------------------ #
    # 조회                                                                 #
    # ------------------------------------------------------------------ #

    def find_all(self, *, store_id: UUID, zone_id: UUID) -> list[ZoneSchedule]:
        schedules = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        # 경계 술어가 `zones` 를 지나서 걸린다 — 이 테이블에는 `store_id` 가 없다(D3).
        # 조인을 빼면 남의 매장 존의 시간표가 그대로 딸려 나온다.
        statement = (
            select(schedules)
            .join(zones, zones.c.id == schedules.c.zone_id)
            .where(schedules.c.zone_id == zone_id, zones.c.store_id == store_id)
            # 정렬을 저장소가 진다 — 호출자마다 다시 정렬하면 화면과 판정의 순서가 갈린다.
            .order_by(schedules.c.iso_weekday, schedules.c.at)
        )
        # `read_tx()` 다 — 주변 `UnitOfWork` 세션이 있으면 빌린다(클래스 docstring 의
        # "그 규율의 예외"). 없으면 자기 세션을 여니 경계 밖 호출자의 동작은 안 바뀐다.
        with read_tx(self.session_factory) as session:
            rows = session.execute(statement).mappings().all()
        return [self._schedule(row) for row in rows]

    # ------------------------------------------------------------------ #
    # 전체 교체                                                            #
    # ------------------------------------------------------------------ #

    def replace_all(
        self, *, store_id: UUID, zone_id: UUID, schedules: list[ZoneSchedule]
    ) -> list[ZoneSchedule]:
        """전환점 전체 교체 — 존 잠금 + 전량 삭제 + 전량 삽입을 한 트랜잭션으로.

        (1) 잠그는 SELECT 에 **경계 술어를 함께 건다.** 0행이면 즉시 빈 목록이고 아래 어떤
            문장도 발행되지 않는다. `store_id` 를 술어에 같이 거는 이유는 남의 매장 존을
            잠그지 않기 위해서다 — *"잠그는 사이에 이 존이 남의 매장 것이 된다"* 는 아니다:
            존은 매장을 옮기지 않는다(`Zone` 에 그 전이가 없고, `zones.store_id` 를 적는
            문장은 `PostgresZoneRepository.update` 의 통짜 되쓰기 하나뿐인데 그것도 방금
            잠근 행에서 복원한 같은 값을 되쓴다).
            락이 실제로 사는 이유는 둘이다.
              · **존이 중간에 사라지는 것을 막는다.** 없으면 (3)의 INSERT 가 FK 위반으로
                무번역 500 이 되는데, 락이 있으면 이 SELECT 가 0행이라 `return []` 로
                접히고 창구가 404 로 말한다.
              · **동시 통짜 교체를 줄 세운다.** 없으면 뒤엣것의 DELETE 가 문장 스냅샷 탓에
                앞엣것의 새 행을 못 보고, 이어지는 INSERT 가 PK 충돌로 무번역 500 이 된다.
        (2) **락 순서 `zones → zone_schedules`** — 모듈 docstring 의 정본. 존을 먼저 잡는
            경로(`PostgresZoneRepository.delete`)와 순서가 같다. 강도는 `FOR NO KEY UPDATE`
            다(모듈 docstring 의 "락 강도").
        (3) DELETE → INSERT. 같은 좌표가 지워지고 다시 들어오는 것이 정상이라 순서가
            뒤집히면 PK 로 막힌다.

        빈 목록을 받으면 INSERT 를 **발행하지 않는다.** `VALUES` 가 비어 있는 INSERT 는
        SQL 로 성립하지 않으므로 표현식을 만들 수 없다 — "전부 지운다" 는 뜻은 (3)의
        DELETE 하나로 이미 완결된다.
        """
        rows = ZoneScheduleRow.__table__
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다 — 0행이면 여기서 끝난다(타 매장·부재).
            #     NOTE 강도가 `FOR NO KEY UPDATE` 다(`key_share=True`). `FOR UPDATE` 로
            #     잡으면 같은 존을 가리키는 자식 FK INSERT 가 커밋까지 줄을 서고, 그
            #     INSERT 를 먼저 낸 트랜잭션이 이 락으로 올라오는 경로(`comfort_feedback`
            #     → `create_feedback_usecase`)에서 KEY SHARE 승격이 겹쳐 데드락이 난다.
            #     낮춰도 존 삭제 차단과 동시 교체 직렬화는 그대로다 — 근거와 실측은 모듈
            #     docstring 의 "락 강도" 절에 있다.
            locked = (
                session.execute(
                    select(zones.c.id)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .with_for_update(key_share=True)
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                # 부재를 예외가 아니라 값으로 말한다 — 번역은 창구가 진다(포트 docstring).
                return []

            # (2) 전량 삭제. 존 축 하나로 지운다 — 요일로 좁히면 "그 요일만 교체" 가 되어
            #     통짜 교체 계약이 슬롯 안에서 갈린다.
            session.execute(delete(rows).where(rows.c.zone_id == zone_id))

            if not schedules:
                return []

            # (3) 전량 삽입 — 문장 하나. `zone_id` 는 **인자**에서 온다: 엔티티가 든 값을
            #     쓰면 (1)에서 잠근 존 밖으로 행이 앉아, 경계를 통과한 호출이 남의 존
            #     시간표를 덮는다(포트 docstring).
            #     `updated_at` 은 넣지 않는다 — `server_default now()` 가 정하는 저장
            #     메타이고, 엔티티에 그 필드가 없어 내려보낼 앱 시계 자체가 없다.
            inserted = (
                session.execute(
                    pg_insert(rows)
                    .values(
                        [
                            {
                                "zone_id": zone_id,
                                "iso_weekday": schedule.iso_weekday,
                                "at": schedule.at,
                                "setpoint_c": schedule.setpoint_c,
                            }
                            for schedule in schedules
                        ]
                    )
                    .returning(*rows.c)
                )
                .mappings()
                .all()
            )
        # (4) 저장된 행으로 재구성해 돌려준다(입력 목록이 아니다). 조회 슬롯과 같은 순서로
        #     세운다 — 두 슬롯의 반환 순서가 갈리면 화면이 저장 직후와 새로고침 후에 다른
        #     차례를 그린다. `RETURNING` 의 행 순서는 `VALUES` 순서라 호출자가 준 목록
        #     차례인데, 그 목록이 정렬돼 있다는 보장이 없다.
        return sorted(
            (self._schedule(row) for row in inserted),
            key=lambda schedule: (schedule.iso_weekday, schedule.at),
        )
