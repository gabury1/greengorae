"""adapters/outbound · PostgresRepository — `ZoneRepository` 포트의 Postgres 구현.

존 행의 저장·복원과, 존에 매달린 에어컨 배정을 맡는다. 업무 판정은 지지 않는다 — 값 검사도
전이 판정도 위층이 이미 걸었고, 여기는 Row 와 엔티티 사이를 오가며 문장을 발행할 뿐이다.

- **raw `text()` 가 없다.** 순수 CRUD·단건 SELECT 는 물론 배정 갱신까지 `orm/*` 매핑
  (`__table__`)에 SQLAlchemy Core 표현식을 얹어 짠다.
- **`delete`·`replace_aircons` 가 남의 테이블을 만진다.** `AirconRow` 의 `zone_id` 를 자기
  트랜잭션 안에서 함께 쓰고, `delete` 는 `ComfortFeedbackRow.zone_id` 도 같은 자리에서
  푼다(20260814_0002 로 존을 가리키는 참조가 둘이 됐다). 저장소 교차는 아니다 —
  import-linter 독립성 계약의 노드는
  `postgres_*_repository` 모듈이고 `orm/*` 은 공유 헬퍼라 빠져 있다(선례:
  `postgres_node_repository` 의 `HubRow` 읽기, `postgres_aircon_repository` 의 `NodeRow`
  쓰기). 자리 근거는 포트 docstring 의 "왜 원자 슬롯인가"다.
- **에러 번역이 없다.** `IntegrityError` 를 제약 이름으로 갈라 도메인 예외로 바꾸는 층이
  여기 없고, 부재도 예외가 아니라 `None`/`False` 로 돌려준다. 존 전용 에러코드가 아직 서지
  않아서이며(근거의 정본은 포트 docstring), 그 코드가 서는 날 이 파일은 형제 어댑터
  (`postgres_aircon_repository`)와 같은 모양으로 접힌다.

## 락 순서 — `zones → aircons → hubs → nodes`

**이 레포의 정본은 `aircons → hubs → nodes` 이고**(셋을 다 잡는 유일한 자리인
`postgres_node_repository.claim_slot` docstring), 존은 그 **바깥**이다. 존이 에어컨을
소유하는 방향이라(`aircons.zone_id`) 존을 만지는 트랜잭션은 반드시 aircons 를 뒤에 잡는다.

    zones → aircons → hubs → nodes

이 파일의 두 자리가 그 순서를 실제로 쓴다 — `delete` 는 zones 를 `FOR UPDATE` 로 잡고
aircons 를 해제하고, `replace_aircons` 는 zones 를 잡고 aircons 를 두 번 쓴다. 나머지 경로는
전부 이 순서의 부분열이다(`AirconRepository.delete` = aircons → nodes,
`HubService.unassign` = hubs → nodes).

**뒤집으면 무슨 일이 나나.** 한 매장에서 "에어컨 폐기"와 "존 배정 갱신"이 겹치는 것은
설치·정리 SOP 에서 실제로 일어난다. 이 파일이 aircons 를 먼저 잡고 zones 를 나중에 잡으면
그 둘이 AB-BA 가 되고, Postgres 가 한쪽을 죽인다 — `OperationalError: deadlock detected` 이고
번역기가 없으니 **무번역 500** 이다. 그 실패는 재현이 어렵고 로그에 도메인 어휘가 하나도 안
남는다. 그래서 순서를 여기 적어 두고, 존을 만지는 새 경로는 이 순서를 따른다.

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 자기 세션을 만들지
  않는다(엔진 주입이 아닌 것은 형제 저장소들과 동형).
"""

from __future__ import annotations

from typing import Callable, Optional, Sequence
from uuid import UUID

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.feedback import ComfortFeedbackRow
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.support.zone_row_converters import to_zone
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models.zone.zone import Zone
from app.core.ports.repositories.zone_repository import ZoneRepository


class PostgresZoneRepository(ZoneRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다.** 한 슬롯이 여러 문장을 발행해도 그 한 세션 안이라
    쪼개지지 않는다: `delete` 는 락 SELECT → 배정 해제 → 행 삭제를, `replace_aircons` 는
    락 SELECT → 해제 UPDATE → 배정 UPDATE 를 한 트랜잭션에서 낸다.

    NOTE 그 읽기/쓰기 구분 규율의 대가: **읽기 슬롯은 주변 `UnitOfWork` 세션에 합류하지
    않는다**(`read_tx()` 를 쓰는 저장소들과 갈리는 자리다). `find(for_update=True)` 의
    락이 슬롯 밖으로 안 이어지는 이유가 이것이다 — 포트 docstring 의 NOTE.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _zone(row: RowMapping) -> Zone:
        return to_zone(row)

    # ------------------------------------------------------------------ #
    # Zone CRUD                                                            #
    # ------------------------------------------------------------------ #

    def create(self, zone: Zone) -> Zone:
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(zones)
                    .values(
                        # 식별자와 시각은 엔티티가 들고 온다 — 어댑터가
                        # gen_random_uuid()/now() 로 만들지 않는다(`Zone.provision`).
                        # `status` 도 컬럼 기본값(`server_default 'ACTIVE'`)에 안 맡기고
                        # 엔티티 값을 명시한다: 컬럼을 안 적으면 "DB 가 정하는 칸"이라는
                        # 선언이 되고, 그러면 초기 상태의 단일 진실원이 도메인에서 스키마로
                        # 조용히 옮겨간다.
                        # 컬럼을 전부 이름으로 부르는 것이 C 슬롯의 계약이다 —
                        # tests/unit/test_orm_conventions.py 의 `test_insert_names_every_column`
                        # 이 `.values()` 키 집합을 테이블 컬럼과 통째로 맞댄다.
                        id=zone.id,
                        store_id=zone.store_id,
                        name=zone.name,
                        status=zone.status.value,
                        created_at=zone.created_at,
                        updated_at=zone.updated_at,
                    )
                    .returning(*zones.c)
                )
                .mappings()
                .first()
            )
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다(포트 docstring).
        return self._zone(row)

    def find(self, *, store_id: UUID, zone_id: UUID, for_update: bool = False) -> Optional[Zone]:
        # 경계 술어가 항상 걸린다 — 이 포트에는 `ANY_STORE` arm 이 없다(포트 docstring).
        zones = ZoneRow.__table__
        statement = select(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 계약은 포트 docstring 이 진다. 매치하는 행이 없으면
            # 잠기는 것도 없고, 이 어댑터는 주변 세션에 합류하지 않아 아래 `with` 가 닫히며
            # 락이 풀린다(클래스 docstring 의 NOTE).
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._zone(row)

    def find_all(self, *, store_id: UUID) -> list[Zone]:
        # 접힌 존도 포함한다 — 거르는 축은 아직 안 열었다(포트 docstring).
        zones = ZoneRow.__table__
        with self.session_factory() as session:
            rows = (
                session.execute(
                    select(zones).where(zones.c.store_id == store_id).order_by(zones.c.created_at)
                )
                .mappings()
                .all()
            )
        return [self._zone(row) for row in rows]

    def update(self, *, store_id: UUID, zone_id: UUID, mutate: Callable[[Zone], None]) -> Optional[Zone]:
        zones = ZoneRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다. WHERE 에 store_id 까지 걸려 있어 소유권
            #     경계가 원자적으로 보장된다 — 판정과 갱신 사이에 TOCTOU 창이 없다.
            locked = (
                session.execute(
                    select(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id).with_for_update()
                )
                .mappings()
                .first()
            )
            if locked is None:
                # 부재를 예외가 아니라 값으로 말한다 — 한시적이다(포트 docstring).
                return None

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정도 관용 강하도 없다.
            entity = self._zone(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는 발행되지
            #     않고 write_tx 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. zones 컬럼 집합이 엔티티 필드 집합과 정확히 맞아떨어진다
            #     (엔티티에 없는 컬럼 0). 개수는 여기 안 적는다 — 컬럼이 늘 때 산문만 낡는다.
            #     **드리프트 실패는 한 방향으로만 난다.** `.values()` 에서 빠진 컬럼은
            #     UPDATE 가 아예 건드리지 않으므로 저장값이 그대로 남는다. 위험한 쪽은
            #     반대다 — 마이그레이션이 컬럼을 더하고 엔티티에 (기본값 있는) 필드가
            #     생기면, (2)의 복원이 그 기본값을 집어들고 mutate 가 그 값을 바꿔도 아래
            #     `.values()` 에 없어서 **저장이 조용히 유실**된다(예외 0, 로그 0).
            #     세 집합(테이블 컬럼 · 엔티티 필드 · 아래 `.values()` 키)이 어긋나는
            #     순간은 tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
            row = (
                session.execute(
                    update(zones)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .values(
                        store_id=entity.store_id,
                        name=entity.name,
                        status=entity.status.value,
                        created_at=entity.created_at,
                        updated_at=entity.updated_at,
                    )
                    .returning(*zones.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은
            #     `id AND store_id` 라 락이 잡힌 행은 반드시 갱신된다. 그래도 막는 이유는
            #     **두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경**이기 때문이다. 그
            #     순간 여기가 0행이 되고, 방어가 없으면 (5)의 `to_zone(None)` 이 TypeError
            #     로 터져 부재 신호가 무번역 500 으로 열화한다.
            if row is None:
                return None
        # (5) 갱신된 행으로 재구성해 반환.
        return self._zone(row)

    def delete(self, *, store_id: UUID, zone_id: UUID) -> bool:
        """존 삭제 — 배정 해제 + 행 삭제를 한 트랜잭션으로.

        (1) 잠그는 SELECT 에 **경계 술어를 함께 건다**(U 슬롯과 같은 등급). 경계 확인과
            삭제가 다른 세션으로 갈리면 그 사이가 TOCTOU 창이다.
        (2) **락 순서 `zones → aircons`** — 모듈 docstring 의 정본
            `zones → aircons → hubs → nodes` 의 부분열이다. 존을 먼저 잡으므로 이 슬롯과
            `replace_aircons` 는 서로 줄을 서고, `AirconRepository.delete`(aircons → nodes)와
            AB-BA 가 되지 않는다. **이 순서를 뒤집지 마라** — 락이 배정 해제보다 먼저여야
            아래 FK 500 이 안 난다.
        (3) 해제 → 삭제(FK 의존 순서). `fk_aircons_zone_id_zones` 와
            `fk_comfort_feedback_zone_id_zones` 가 둘 다 NO ACTION 이라, 참조가 하나라도
            남은 채로 DELETE 를 내면 IntegrityError 다.

        **피드백 귀속은 푸는 것이지 지우는 것이 아니다.** 존이 사라져도 그 반응은 원장에
        남는다 — `comfort_feedback.store_id` 가 매장 귀속을 계속 지므로 행이 미아가 되지
        않고, 손님이 실제로 낸 반응을 관리자의 존 정리가 지워 버리면 그게 더 큰 사고다.
        그래서 `zone_id` 만 NULL 로 되돌린다.

        NOTE **이 해제 목록이 완전한지는 여기 산문으로 지킬 수 없다.** 존을 참조하는 FK 가
        또 늘면 그때 이 슬롯이 함께 안 바뀌는 것이 실패 지점이다. 재는 명령은 포트
        docstring 에 있고(`\\d zones` 의 'Referenced by' 절), 지켜야 하는 것은 **그 출력과
        아래 발행되는 문장 목록이 짝을 이루느냐**다.
        """
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        comfort_feedback = ComfortFeedbackRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다 — 0행이면 여기서 끝난다(타 매장 부재).
            #     이 락이 잡히기 전에는 아래 어떤 문장도 발행되지 않는다.
            locked = (
                session.execute(
                    select(zones.c.id)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                return False

            # (2) 배정 해제. 락을 쥔 뒤에 발행되므로, 락을 기다리는 동안 커밋된 배정도 이
            #     문장이 본다(READ COMMITTED — 문장 시작 시점에 다시 읽는다).
            #     **`aircons.updated_at` 을 안 건드린다** — 근거는 아래 `replace_aircons` 의
            #     같은 자리에 있다(clock 규약 §4 (c)).
            session.execute(
                update(aircons)
                .where(aircons.c.zone_id == zone_id, aircons.c.store_id == store_id)
                .values(zone_id=None)
            )
            # (3) 피드백 귀속 해제. 두 번째 참조라 이것도 안 풀면 아래 DELETE 가 FK 로
            #     막힌다(20260814_0002). 행을 지우지 않고 `zone_id` 만 되돌리는 근거는
            #     docstring 에 있다 — 매장 귀속은 `store_id` 가 계속 진다.
            #     `created_at` 은 안 건드린다: DB 시계를 유지해야 하는 컬럼이고, 그 값이
            #     움직이면 자동제어 중지 창 판정과 이벤트 피드 커서가 함께 흔들린다.
            session.execute(
                update(comfort_feedback)
                .where(
                    comfort_feedback.c.zone_id == zone_id,
                    comfort_feedback.c.store_id == store_id,
                )
                .values(zone_id=None)
            )
            # (4) 삭제 문장에도 매장 술어를 함께 건다. (1)의 락 술어와 같아서 오늘은 결과가
            #     달라질 수 없지만, 두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경이다.
            session.execute(delete(zones).where(zones.c.id == zone_id, zones.c.store_id == store_id))
        return True

    # ------------------------------------------------------------------ #
    # Aircon assignment (atomic)                                           #
    # ------------------------------------------------------------------ #

    def replace_aircons(
        self, *, store_id: UUID, zone_id: UUID, aircon_ids: Sequence[UUID]
    ) -> Optional[list[UUID]]:
        """배정 통째 교체 — 해제 UPDATE 와 배정 UPDATE 를 한 트랜잭션으로.

        두 문장 사이가 창이라는 것이 이 슬롯이 존재하는 이유다(포트 docstring). 순서는
        **해제 먼저**다 — 배정을 먼저 하면 그 사이에 이 존이 요청보다 넓게 보이고, 자동
        제어가 그 순간을 읽으면 안 보내야 할 에어컨에 명령이 나간다. 반대로 해제가 먼저면
        중간 상태는 요청보다 **좁다**(덜 보낸다) — 같은 길이의 창이라도 그쪽이 안전하다.

        락 순서는 `zones → aircons`(모듈 docstring 의 부분열). 존 행을 `FOR UPDATE` 로
        먼저 잡으므로 같은 존에 대한 동시 갱신은 줄을 서고, 그 뒤에야 aircons 를 만진다.

        **`aircons.updated_at` 을 안 움직인다 — 결정이다.** 두 근거가 같은 방향을 가리킨다:
          · **시계가 갈린다.** `aircons.created_at`/`updated_at` 은 이미 앱 시계로 판정돼
            있고(clock 규약 §6, `_TIMESTAMP_WRITERS["aircons"]`), 이 경로에는 앱 시계를
            내려보낼 인자가 없다. 여기서 `func.now()` 로 찍으면 **한 컬럼이 두 시계로
            갈린다** — 규약 §4 (c)가 금지하는 바로 그것이고, `AirconRepository.update` 가
            같은 컬럼에 엔티티 값을 쓰므로 두 경로의 뜻이 어긋난다.
          · **의미도 아니다.** 배정이 바뀐 것은 그 에어컨의 프로필이 바뀐 것이 아니다.
            움직이면 "언제 바뀐 에어컨인가"가 흐려진다 — 마이그레이션 `20260814_0001` 이
            같은 칸을 채우면서 같은 근거로 같은 선택을 했다.
        슬롯이 `now` 를 받게 되는 날(창구가 앱 시계를 들고 내려오는 날) 이 결정을 다시
        본다. 그때는 시계 인자를 받아 명시로 찍는 것이 맞고, `func.now()` 는 그때도 답이
        아니다.
        """
        zones = ZoneRow.__table__
        aircons = AirconRow.__table__
        # 중복은 집합으로 접는다 — 같은 id 를 두 번 보내도 술어는 한 번만 걸린다.
        # 순서는 반환값에서 의미를 갖지 않는다(정렬은 아래 RETURNING 이 정한다).
        wanted = set(aircon_ids)
        with write_tx(self.session_factory) as session:
            # (1) 존을 먼저 잠근다 — 경계 술어를 함께 건다. 0행이면 여기서 끝이라 아래
            #     어떤 쓰기도 발행되지 않는다.
            locked = (
                session.execute(
                    select(zones.c.id)
                    .where(zones.c.id == zone_id, zones.c.store_id == store_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                return None

            # (2) 이 존에 붙어 있는데 새 목록에 없는 에어컨을 뗀다. 매장 술어를 함께 건다 —
            #     `zone_id` 만으로도 오늘은 같은 행이 걸리지만(존이 매장을 넘지 않는다),
            #     두 술어 중 한쪽만 손대는 변경이 실제로 일어난다.
            detach = update(aircons).where(
                aircons.c.zone_id == zone_id,
                aircons.c.store_id == store_id,
            )
            if wanted:
                detach = detach.where(aircons.c.id.notin_(wanted))
            session.execute(detach.values(zone_id=None))

            if not wanted:
                # 빈 목록은 "전부 해제"다 — `None`(존 없음)과 뜻이 다르다(포트 docstring).
                return []

            # (3) 새 목록을 붙인다. **매장 술어가 여기가 진짜 경계다** — 남의 매장 에어컨은
            #     이 술어에 안 걸려 그냥 안 붙고, 그 사실이 반환값의 차집합으로 드러난다
            #     (400 으로 만드는 것은 창구의 일이다).
            attached = (
                session.execute(
                    update(aircons)
                    .where(aircons.c.id.in_(wanted), aircons.c.store_id == store_id)
                    .values(zone_id=zone_id)
                    .returning(aircons.c.id)
                )
                .mappings()
                .all()
            )
        return [row["id"] for row in attached]
