"""adapters/outbound · PostgresRepository — `AirconRepository` 포트의 Postgres 구현.

에어컨 행의 저장·복원과, 폐기에 딸린 자식 정리를 맡는다. 업무 판정은 지지 않는다 — 값
검사도 전이 판정도 위층이 이미 걸었고, 여기는 Row 와 엔티티 사이를 오가며 문장을 발행할
뿐이다.

- **raw `text()` 가 없다.** 순수 CRUD·단건 SELECT 는 물론 `delete` 의 control 테이블
  정리까지 `orm/*` 매핑(`__table__`)에 SQLAlchemy Core 표현식을 얹어 짠다.
- **`delete` 가 남의 테이블을 만진다.** `NodeRow`·`DeviceCommandRow`·`ControlPolicyRow`
  를 자기 트랜잭션 안에서 함께 정리한다. 저장소 교차는 아니다 — import-linter 독립성
  계약의 노드는 `postgres_*_repository` 모듈이고 `orm/*` 은 공유 헬퍼라 빠져 있다(선례:
  `postgres_node_repository` 의 `HubRow` 읽기). 자리 근거는 포트 docstring 이다.
- **오프라인 임계를 받지 않는다.** 에어컨 행→엔티티 변환(`to_aircon`)에 임계 인자가
  없다 — 허브·노드와 달리 `last_seen_at` 기반 판정 대상이 아니다. 안 쓰는 인자를 계속
  받으면 조립기가 그걸 넘기다 TypeError 로 터진다(`PostgresStoreRepository` 선례).

주요 협력자:
- `session_factory` — container 소유의 단일 `sessionmaker`. 저장소가 자기 세션을 만들지
  않는다(엔진 주입이 아닌 것은 auth 저장소와 동형).
"""

from __future__ import annotations

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.support.device_row_converters import to_aircon
from app.core.adapters.outbound.persistence.orm.device import AirconRow, NodeRow
from app.core.adapters.outbound.persistence.orm.control import (
    ControlPolicyRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.store_scope import ANY_STORE, AnyStore
from app.core.domain.models.device.aircon import Aircon


class PostgresAirconRepository(AirconRepository):
    """메서드 하나 = `Session` 하나(open → commit/rollback → close).

    쓰기 메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()` 를 직접 열어 커밋 없이 `with` 종료 시
    `Session.close()` 의 암묵적 rollback 으로 닫는다 — **어느 헬퍼를 쓰는지가 곧 그
    메서드의 읽기/쓰기 구분이다.** 한 슬롯이 여러 문장을 발행해도 그 한 세션 안이라
    쪼개지지 않는다: `update` 는 락 SELECT → 통짜 UPDATE 를, `delete` 는 락 SELECT →
    노드 해제 → 제어 흔적 정리 → 행 삭제(FK 의존 순서)를 한 트랜잭션에서 낸다.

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
    def _aircon(row: RowMapping) -> Aircon:
        return to_aircon(row)

    # ------------------------------------------------------------------ #
    # Aircon CRUD                                                          #
    # ------------------------------------------------------------------ #

    def create(self, aircon: Aircon) -> Aircon:
        aircons = AirconRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                row = (
                    session.execute(
                        insert(aircons)
                        .values(
                            # 식별자와 시각은 엔티티가 들고 온다 — 어댑터가
                            # gen_random_uuid()/now() 로 만들지 않는다.
                            # 근거는 clock 규약 §4 판정 (a) — aircons.created_at/updated_at 은
                            # SQL 안에서 func.now() 와 직접 비교되지 않는다.
                            # 이 컬럼에 닿는 쓰기 경로와 그 범주의 정본은 산문이 아니라
                            # tests/unit/test_clock_injection_convention.py 의
                            # `_TIMESTAMP_WRITERS` 다(달라지면 CI 가 빨개진다).
                            # 규약 정본: app/common/clock.py §5-1
                            id=aircon.id,
                            store_id=aircon.store_id,
                            # 신규 에어컨은 미배정(None)으로 태어난다 — 존 배정은 별도
                            # 슬롯의 관심사다. 그래도 여기 적는다: C 슬롯은 컬럼을 전부
                            # 이름으로 부르는 것이 계약이고(래칫), 빼면 "DB 가 정하는 칸"
                            # 이라는 선언이 되어 버린다.
                            zone_id=aircon.zone_id,
                            name=aircon.name,
                            brand=aircon.brand,
                            protocol=aircon.protocol,
                            rated_kw=aircon.rated_kw,
                            model=aircon.model,
                            install_location=aircon.install_location,
                            status=aircon.status.value,
                            created_at=aircon.created_at,
                            updated_at=aircon.updated_at,
                        )
                        .returning(*aircons.c)
                    )
                    .mappings()
                    .first()
                )
        except IntegrityError as exc:
            # SQLAlchemy 예외는 어댑터 경계에서 도메인 예외로 변환한다.
            # uq_aircons_store_id_name 위반만 409 — 다른 제약 위반은 그대로 전파.
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {aircon.name}",
                ) from exc
            raise
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다 — rated_kw 가
        # numeric(10,2) 라 저장 시 반올림된 값이 응답 계약이다(2.505 → 2.51).
        return self._aircon(row)

    def update(
        self,
        *,
        store_id: UUID,
        aircon_id: UUID,
        mutate: Callable[[Aircon], None],
    ) -> Aircon:
        aircons = AirconRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                # (1) 경계 술어를 락 술어에 함께 건다. WHERE에 store_id까지 걸려 있어
                #     소유권 경계가 원자적으로 보장된다 — 판정과 갱신 사이에 TOCTOU 창이
                #     없다.
                locked = (
                    session.execute(
                        select(aircons)
                        .where(aircons.c.id == aircon_id, aircons.c.store_id == store_id)
                        .with_for_update()
                    )
                    .mappings()
                    .first()
                )
                if locked is None:
                    raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)

                # (2) 잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정도 관용 강하도 없다.
                entity = self._aircon(locked)
                # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE는
                #     발행되지 않고 write_tx가 커밋 없이 끝나 롤백된다.
                mutate(entity)

                # (4) 통짜 UPDATE. aircons 컬럼 집합이 엔티티 필드 집합과 정확히 맞아
                #     떨어져서(엔티티에 없는 컬럼 0) 안전하다. Hub/Node는 아직 이 조건을
                #     확인하지 않았다. 개수는 여기 안 적는다 — 컬럼이 늘 때 산문만 낡는다
                #     (2026-08-14 `zone_id` 가 늘면서 "11개" 가 거짓이 됐다).
                #     **드리프트 실패는 한 방향으로만 난다.** `.values()` 에서 빠진 컬럼은
                #     UPDATE 가 아예 건드리지 않으므로 저장값이 그대로 남는다("한 컬럼만
                #     빠져도 그 컬럼이 지워진다"가 아니다). 위험한 쪽은 반대다 —
                #     마이그레이션이 컬럼을 더하고 엔티티에 (기본값 있는) 필드가 생기면,
                #     (2)의 복원이 그 기본값을 집어들고 mutate 가 그 값을 바꿔도 아래
                #     `.values()` 에 없어서 **저장이 조용히 유실**된다. 콜백은 성공하고
                #     예외도 없다(응답은 (5)에서 RETURNING 행으로 재구성되니 안 바뀐 옛
                #     값이 200 으로 나간다).
                #     세 집합(테이블 컬럼 · 엔티티 필드 · 아래 `.values()` 키)이 어긋나는
                #     순간은 tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다.
                row = (
                    session.execute(
                        update(aircons)
                        .where(aircons.c.id == aircon_id, aircons.c.store_id == store_id)
                        .values(
                            store_id=entity.store_id,
                            # **존 배정이 지나는 칸이다.** `Aircon.enter_zone`/`leave_zone`
                            # 을 먹인 `mutate` 가 이 값을 바꾸고, 그 밖의 콜백에서는
                            # (2)의 복원이 읽어 온 값이 그대로 되쓰인다. 빼면 배정이
                            # 조용히 유실된다(위 드리프트 문단의 "위험한 쪽").
                            zone_id=entity.zone_id,
                            name=entity.name,
                            brand=entity.brand,
                            protocol=entity.protocol,
                            rated_kw=entity.rated_kw,
                            model=entity.model,
                            install_location=entity.install_location,
                            status=entity.status.value,
                            created_at=entity.created_at,
                            updated_at=entity.updated_at,
                        )
                        .returning(*aircons.c)
                    )
                    .mappings()
                    .first()
                )
                # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같은
                #     `id AND store_id` 라 락이 잡힌 행은 반드시 갱신된다. 그래도 막는
                #     이유는 **두 술어 중 한쪽만 손대는 것이 실제로 일어나는 변경**이기
                #     때문이다. 그 순간 여기가 0행이 되고, 방어가 없으면 (5)의
                #     `to_aircon(None)` 이 TypeError 로 터져 타입 있는 404 가 무번역
                #     500 으로 열화한다. 실패 모드를 열화시키지 않는 한 줄이다.
                if row is None:
                    raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        except IntegrityError as exc:
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {entity.name}",
                ) from exc
            raise
        # (5) 갱신된 행으로 재구성해 반환. 락을 쥔 채로 갱신했으니 0행일 수 없다.
        return self._aircon(row)

    def delete(self, *, store_id: UUID, aircon_id: UUID) -> int:
        """에어컨 폐기 — 노드 해제 + 제어 흔적 정리 + hard delete 를 한 트랜잭션으로.

        (1) 잠그는 SELECT 에 **경계 술어를 함께 건다**(U 슬롯과 같은 등급). 경계 확인과
            삭제가 다른 세션으로 갈리면 그 사이가 TOCTOU 창이다.
        (2) 그 락은 페어링 경쟁도 닫는다. `UPDATE nodes SET aircon_id=:id` 는 FK 때문에
            부모 aircons 행에 `FOR KEY SHARE` 를 잡아야 하고, 그것이 여기 `FOR UPDATE` 와
            충돌한다. 페어링이 먼저 잡았으면 이 트랜잭션이 기다렸다가 **그 노드까지 보고**
            해제하고(아래 UPDATE 가 락 획득 후 발행되므로 커밋된 새 행을 읽는다),
            여기가 먼저 잡았으면 페어링이 사라진 부모에 걸려 거절된다.
            어느 쪽이든 "노드가 붙은 채로 DELETE 가 발행되는" 상태가 안 만들어진다.

            NOTE **결말은 셋이다 — 세 번째가 "Postgres 가 한쪽을 죽인다" 다.** 이 슬롯은
            aircons → nodes 순으로 잡으므로, `NodeRepository.claim_slot` 이 nodes(축출
            UPDATE·`FOR UPDATE`) → aircons(페어링 UPDATE 의 FK `FOR KEY SHARE`) 순으로
            잡으면 AB-BA 가 되고, 한 매장에서 에어컨 삭제와 노드 페어링이 겹치면(설치
            SOP 에서 흔하다) `deadlock detected` 로 한쪽이 **번역 없는 500** 을 받는다.
            순서는 `aircons → hubs → nodes` 로 통일돼 있고, 맞추는 쪽은 저기다 —
            **이 슬롯의 순서는 못 바꾼다**: 락이 노드 해제보다 먼저여야 FK 500 이 안 난다
            (포트 docstring 의 "왜 UnitOfWork 로 안 접었나"). 락 순서의 정본은
            `postgres_node_repository.claim_slot` docstring 이다.
        (3) 반환은 해제된 노드 수 — 라우터가 `{"unpaired_nodes": n}` 으로 그대로 내보내는
            wire 계약이라 `-> bool` 이 아니라 `-> int` 다.

        합의된 의미론(docs/api/dashboard-api.md): 노드 해제 후 레코드 hard delete.
        FK(NO ACTION)가 걸린 제어 흔적(명령/판단/정책)을 같은 트랜잭션에서
        먼저 정리해야 한다 — 안 하면 명령 이력이 생긴 에어컨은 FK 위반으로 500.

        control 테이블(device_commands/control_policies)은 다른 바운디드 컨텍스트
        소유지만, "session=메서드" 경계 아래서 원자 삭제를 보장하려면 이 한 트랜잭션
        안에서 함께 정리해야 한다 — 별도 control 저장소로 분리하면 트랜잭션이 쪼개져
        원자성이 깨진다. 삭제 순서는 FK 의존 순서(자식→부모)다.
        """
        # NOTE **이 정리 목록이 완전한지는 여기 산문으로 지킬 수 없다.** 산문에
        #   "live FK 는 N개" 를 적어 두면 테이블이 늘고 줄 때 수만 어긋난 채로 남고,
        #   어긋난 수는 자기가 틀렸다는 표시를 안 남긴다. 개수는 여기 안 적는다.
        #   재는 명령은 포트 docstring 에 있고(`\d aircons` 의 'Referenced by' 절),
        #   지켜야 하는 것은 **그 출력과 아래 발행되는 DELETE 목록이 짝을 이루느냐**다.
        #   짝이 깨지면 그 에어컨 삭제가 IntegrityError → 번역 없는 500 이 된다.
        #   TG-159 존 영향도 기능(`aircon_zone_influence`)이 되살아나면 그때 다시 재라 —
        #   그 테이블은 지금 없어서(20260714_0001_drop_qp_state_tables.py) 목록에 없다.
        aircons = AirconRow.__table__
        commands = DeviceCommandRow.__table__
        policies = ControlPolicyRow.__table__
        nodes = NodeRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다 — 0행이면 여기서 끝난다(타 매장 404).
            #     이 락이 잡히기 전에는 아래 어떤 문장도 발행되지 않는다.
            locked = (
                session.execute(
                    select(aircons.c.id)
                    .where(aircons.c.id == aircon_id, aircons.c.store_id == store_id)
                    .with_for_update()
                )
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)

            # (2) 자식 노드 해제. 락을 쥔 뒤에 발행되므로, 락을 기다리는 동안 커밋된
            #     페어링도 이 문장이 본다(READ COMMITTED — 문장 시작 시점에 다시 읽는다).
            #     rowcount 가 곧 응답 본문의 `unpaired_nodes` 다.
            unpaired = session.execute(
                update(nodes)
                .where(nodes.c.aircon_id == aircon_id)
                .values(aircon_id=None, updated_at=func.now())
            ).rowcount

            # 삭제 순서가 곧 FK 의존 순서 — 자식(commands)→정책→부모(aircons).
            session.execute(delete(commands).where(commands.c.aircon_id == aircon_id))
            session.execute(delete(policies).where(policies.c.aircon_id == aircon_id))
            # 삭제 문장에도 매장 술어를 함께 건다. (1)의 락 술어와 같아서 오늘은 결과가
            # 달라질 수 없지만(잠긴 그 행이 곧 이 행이다), 두 술어 중 한쪽만 손대는 것이
            # 실제로 일어나는 변경이다 — U 의 (4-1) 방어와 같은 이유로 남긴다.
            session.execute(delete(aircons).where(aircons.c.id == aircon_id, aircons.c.store_id == store_id))
        return unpaired

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        aircon_id: UUID,
        for_update: bool = False,
    ) -> Optional[Aircon]:
        # store_id=UUID  : 테넌트(매장) 경계 안에서만 조회 → 타 매장 자원 접근 차단.
        # store_id=ANY_STORE: 매장 경계 없이 전역 조회 — 내부 시스템 경로(노드→에어컨
        #   역참조 등)용. 기본값이 없어서 "경계 없음"을 부르는 쪽이 말해야 한다.
        aircons = AirconRow.__table__
        criteria = [aircons.c.id == aircon_id]
        if store_id is not ANY_STORE:
            criteria.append(aircons.c.store_id == store_id)
        statement = select(aircons).where(*criteria)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 계약은 포트 docstring 이 진다. 매치하는 행이 없으면
            # 잠기는 것도 없고, 이 어댑터는 주변 세션에 합류하지 않아 아래 `with` 가 닫히며
            # 락이 풀린다(클래스 docstring 의 NOTE).
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다. PK 조회라 실제로는
            # 절대 발동하지 않지만(비용 0), 발동하는 날은 그 주장이 무너진 날이다.
            # NOTE 여럿 중 하나를 고르는 조회(`limit(1)` + `order_by`)에는 쓰면 안 된다 —
            #      거긴 2행이 정상이라 `.one_or_none()` 이 500 을 만든다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._aircon(row)
