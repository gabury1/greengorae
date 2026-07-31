"""AirconRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from decimal import Decimal
from typing import Optional
from uuid import UUID

from sqlalchemy import delete, func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.device_row_converters import to_aircon
from app.core.adapters.outbound.persistence.orm.device import AirconRow
from app.core.adapters.outbound.persistence.orm.control import (
    ControlPolicyRow,
    DeviceCommandRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.domain.models.device.aircon import Aircon


class PostgresAirconRepository(AirconRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close) — 구 "메서드=
    트랜잭션"(`engine.begin()`/`engine.connect()`) 경계를 그대로 보존한다. 쓰기
    메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다 — 메서드가 어느 헬퍼를 쓰는지가
    곧 그 메서드의 읽기/쓰기 구분이다.
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. control FK 그래프
    삭제(delete_aircon)도 orm/control.py에 매핑된 control 테이블 엔티티로 Core
    `delete()`를 조합해 raw SQL 없이 같은 세션(=트랜잭션)에서 원자 삭제하며,
    삭제 순서(자식→부모)는 FK 의존 순서 그대로 보존한다 — raw `text()`는 없다.

    오프라인 임계는 받지 않는다 — 에어컨 행→엔티티 변환(`to_aircon`)에 임계 인자가
    없다(허브·노드와 달리 last_seen_at 기반 판정 대상이 아니다). 안 쓰는 인자를 계속
    받으면 조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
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

    def insert_aircon(
        self,
        store_id: UUID,
        name: str,
        brand: str,
        protocol: str,
        rated_kw: Decimal,
        model: Optional[str] = None,
        install_location: Optional[str] = None,
    ) -> Aircon:
        aircons = AirconRow.__table__
        try:
            with write_tx(self.session_factory) as session:
                row = (
                    session.execute(
                        insert(aircons)
                        .values(
                            id=func.gen_random_uuid(),
                            store_id=store_id,
                            name=name,
                            brand=brand,
                            protocol=protocol,
                            rated_kw=rated_kw,
                            model=model,
                            install_location=install_location,
                            # 초기 status는 도메인 모델 default를 단일 진실원으로 참조(리터럴 'ACTIVE' 이중정의 제거).
                            status=Aircon.model_fields["status"].default.value,
                            created_at=func.now(),
                            updated_at=func.now(),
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
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {name}",
                ) from exc
            raise
        return self._aircon(row)

    def update_aircon(self, store_id: UUID, aircon_id: UUID, fields: dict) -> Aircon:
        aircons = AirconRow.__table__
        # 가변필드 화이트리스트는 도메인(Aircon.MUTABLE_FIELDS)이 단일 소유 — 그 컬럼만 SET에 담는다.
        set_values = {col: fields[col] for col in Aircon.MUTABLE_FIELDS if col in fields}
        if not set_values:
            # 막는 곳은 라우터 DTO(UpdateAirconRequest, extra="forbid")뿐이다 — AirconService는
            # 에어컨 존재만 확인하고 필드는 검증하지 않는다(원래 "DTO/service에서 이미 막지만"이라
            # 적혀 있었으나 service는 막지 않는다. 2026-07-22 정정).
            # FIXME(계약 강화): 그래서 이 분기가 침묵 실패 지점이다 — 모르는 키만 담겨 오면
            #   에러가 아니라 현재 상태를 성공으로 반환한다. fields를 타입 있는 값객체로
            #   바꾸면 이 분기 자체가 불필요해진다(UpdateAirconUsecase docstring 참조).
            existing = self.find_aircon(store_id, aircon_id)
            if existing is None:
                raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
            return existing
        try:
            with write_tx(self.session_factory) as session:
                # 동적 f-string SET → Core update().values(**dict). 컬럼은 도메인 화이트리스트에서만,
                # 값은 바인딩 파라미터. WHERE는 id+store_id로 소유권 경계를 원자적으로 스코핑.
                row = (
                    session.execute(
                        update(aircons)
                        .where(aircons.c.id == aircon_id, aircons.c.store_id == store_id)
                        .values(**set_values, updated_at=func.now())
                        .returning(*aircons.c)
                    )
                    .mappings()
                    .first()
                )
        except IntegrityError as exc:
            if "uq_aircons_store_id_name" in str(exc.orig):
                raise AppException(
                    DeviceErrorCode.DASHBOARD_AIRCON_NAME_TAKEN,
                    detail=f"이미 매장에서 사용 중인 에어컨 이름입니다: {fields.get('name')}",
                ) from exc
            raise
        if row is None:
            # 사전검증과 UPDATE 사이에 삭제/타 매장 이관된 경우(TOCTOU) — 500 대신 404.
            # WHERE에 store_id까지 걸려있어 소유권 경계가 원자적으로 보장된다.
            raise AppException(DeviceErrorCode.AIRCON_NOT_FOUND)
        return self._aircon(row)

    def delete_aircon(self, aircon_id: UUID) -> bool:
        """에어컨 hard delete.

        합의된 의미론(docs/api/dashboard-api.md): 노드 해제 후 레코드 hard delete.
        FK(NO ACTION)가 걸린 제어 흔적(명령/판단/정책)을 같은 트랜잭션에서
        먼저 정리해야 한다 — 안 하면 명령 이력이 생긴 에어컨은 FK 위반으로 500.

        control 테이블(device_commands/control_policies)은 다른 바운디드 컨텍스트 소유지만, "session=메서드" 경계
        아래서 원자 삭제를 보장하려면 이 한 트랜잭션 안에서 함께 정리해야 한다(별도
        control 저장소로 분리하면 트랜잭션이 쪼개져 원자성이 깨진다). 표현 방식만
        raw SQL → orm/control.py에 이미 매핑된 control 엔티티 기반 Core `delete()`로
        바꿔 문자열 SQL을 제거하고, 삭제 순서(FK 의존 순서)는 그대로 보존한다.
        """
        # FIXME(제어 재작성): 이 정리 목록이 낡았다 — aircons.id를 참조하는 FK는 6개인데
        #   여기서 4개만 지운다. 빠진 것: aircon_zone_influence
        #   (migrations/versions/20260705_0001_add_aircon_zone_influence.py:60,
        #    fk_aircon_zone_influence_aircon_id_aircons, ondelete=NO ACTION).
        #   나머지 1개 nodes는 usecase가 unpair_all로 선해제하므로 정상.
        #   지금 안 터지는 이유: aircon_zone_influence를 읽거나 쓰는 앱 코드가 0건이라
        #   (ORM 엔티티도 없다) 행이 생기지 않는다. TG-159 존 영향도 기능이 착지해
        #   행이 쌓이는 순간, 그 에어컨 삭제가 IntegrityError → 500이 된다.
        #   위 docstring이 "왜 이 4개를 여기서 지워야 하는지"를 성실히 논증하는 바람에
        #   "이 목록이 완전한가"라는 질문이 가려졌다. 개별 서술은 전부 참인데 집합이 불완전했다.
        #
        # 해소(작업 M-3, 2026-07-27): 위 FIXME 자체가 이제 낡았다 — 목록은 완전하다.
        # aircon_zone_influence 테이블이 20260714_0001_drop_qp_state_tables.py 로
        # DROP 됐다(qp 상태저장 테이블 3개 철거). 그래서 aircons.id 를 참조하는
        # live FK 는 6개가 아니라 5개다. 실측(pg_constraint, head 적용 DB):
        # nodes                          ← usecase 가 unpair_all 로 선해제
        # control_policies               ┐ 여기서 지우는 2개
        # device_commands                ┘
        # (dashboard_ac_control_requests 는 20260727_0002 에서 테이블째 걷혔다 —
        # live FK 는 이제 4개다.)
        # TG-159 존 영향도 기능이 되살아나면 그때 다시 세야 한다.
        # 원문은 지우지 않는다 — "왜 그때 불완전하다고 판단했는지"가 사라지면
        # 같은 질문을 또 하게 된다.
        aircons = AirconRow.__table__
        commands = DeviceCommandRow.__table__
        policies = ControlPolicyRow.__table__
        with write_tx(self.session_factory) as session:
            # 삭제 순서가 곧 FK 의존 순서 — 자식(commands)→정책→부모(aircons).
            session.execute(delete(commands).where(commands.c.aircon_id == aircon_id))
            session.execute(delete(policies).where(policies.c.aircon_id == aircon_id))
            result = session.execute(delete(aircons).where(aircons.c.id == aircon_id))
        return result.rowcount > 0

    def find_aircon(self, store_id: UUID, aircon_id: UUID) -> Optional[Aircon]:
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(aircons).where(
                        aircons.c.id == aircon_id,
                        aircons.c.store_id == store_id,
                    )
                )
                .mappings()
                .first()
            )
        if row is None:
            return None
        return self._aircon(row)

    def find_aircon_by_id(self, aircon_id: UUID) -> Optional[Aircon]:
        aircons = AirconRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(aircons).where(aircons.c.id == aircon_id)).mappings().first()
        if row is None:
            return None
        return self._aircon(row)
