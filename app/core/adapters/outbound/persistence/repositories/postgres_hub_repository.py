"""adapters/outbound · PostgresRepository — `HubRepository` 의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from typing import Callable, Optional, Sequence
from uuid import UUID

from sqlalchemy import BigInteger, column, func, or_, select, table, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.support.device_row_converters import (
    to_displayed_hub,
    to_hub,
)
from app.core.adapters.outbound.persistence.orm.device import (
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.ports.contracts.hub_whitelist import UINT32_MAX
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.store_scope import ANY_STORE, AnyStore
from app.core.domain.models.device.hub import Hub

_REVISION_RANGE_CONSTRAINT = "ck_hubs_whitelist_revision_range"

# `record_whitelist_report`·`get_whitelist_report`·`next_whitelist_revision` 전용 가벼운
# Core 표현 — `HubRow.__table__` 이 아니다. `sqlalchemy.table()`/`column()` 은 메타데이터에
# 안 걸리는 이름뿐인 표현이라, `HubRow` 가 이미 매핑한 같은 물리 테이블(`hubs`)을 가리켜도
# SQLAlchemy 의 테이블 레지스트리와 충돌하지 않는다. 이 세 칼럼을 `HubRow` 에 선언하지
# 않는 이유는 그 클래스 docstring 참조.
_hubs_whitelist_columns = table(
    "hubs",
    column("id"),
    column("whitelist_report", JSONB),
    column("whitelist_reported_at"),
    column("whitelist_revision", BigInteger),
)


class PostgresHubRepository(HubRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 읽기 메서드는
    `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시 Session.close()의 암묵적
    rollback으로 닫힌다 — 메서드가 어느 헬퍼를 쓰는지가 곧 그 메서드의 읽기/쓰기
    구분이다. `find_by` 만은 `read_tx()` 로 읽어 주변 `UnitOfWork` 에 합류한다(커밋은
    역시 없다).
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. upsert는 Postgres dialect
    `pg_insert().on_conflict_do_update()` 표현식으로 수행한다 — raw `text()`는 없다.
    예외는 `update`(U 슬롯) 하나로, 대상 행을 먼저 `SELECT … FOR UPDATE` 로 잠근 뒤
    같은 `write_tx` 안에서 후속 문장을 발행한다.

    `NodeRow.__table__`을 **읽기용으로만** 쓴다(node_count 상관 서브쿼리). nodes 쓰기는
    `NodeRepository.unpair_all` 이 지고 그 조율은 `HubService.unassign` 의
    `UnitOfWork` 블록이 진다 — 여기서 nodes 를 쓰면 트랜잭션 경계가 어댑터 안으로
    내려온 것이고, `tests/unit/test_hub_repository_contract.py` 가 nodes 테이블을 향한
    UPDATE 구문이 이 파일에 없음을 확인해 그것을 잰다.
    (그 검사가 소스 문자열을 훑으므로 여기에 그 구문을 **글자 그대로 적으면 안 된다** —
    주석이 검사를 깨뜨린다.)
    ORM 테이블은 독립성 계약 노드가 아니므로 이 읽기는 저장소 교차가 아니다 —
    import-linter 에 나열된 것은 `postgres_*` 모듈이고 `orm/*` 은 공유 헬퍼라 명시적으로
    빠져 있다. 선례는 `postgres_node_repository` 의 `HubRow` 읽기다.

    노드 임계(`offline_threshold_seconds`)는 받지 않는다 — 여기서 세우는 엔티티는 Hub
    뿐이라 `hub_offline_threshold_seconds` 하나만 쓴다. 안 쓰는 인자를 계속 받으면
    조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        hub_offline_threshold_seconds: int = Hub.OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        self.hub_offline_threshold_seconds = hub_offline_threshold_seconds

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _hub(self, row: RowMapping) -> Hub:
        """정본 복원 — `status` 는 저장값 그대로. U 슬롯이 쓰는 자리다."""
        return to_hub(row)

    def _displayed_hub(self, row: RowMapping) -> Hub:
        """표시용 사본 — lazy 오프라인 판정을 `status` 에 담는다. **읽기 전용.**

        이 어댑터에 표시 변환이 남아 있는 이유: 아래 두 슬롯의 결과가 DTO 없이
        그대로 응답 본문이 된다(`find_all` → `GET /stores/{id}/hubs` ·
        `GET /hubs/unassigned`, `find_by` → `POST /stores/{id}/hubs` — `hub_service.
        assign` 이 이 엔티티의 사본을 그대로 싣는다). 여기서 표시 판정을 걷으면 화면의
        오프라인 표시가 사라진다 — 표시 갈래를 조회 포트로 옮기는 것은 별건이다.
        쓰기로 되돌아가는 경로(U 의 복원)와 판정 입력이 되는 `find` 는 `_hub` 를 쓴다.
        `find_by` 는 소비자가 여럿이라 갈래가 섞인다 — `assign`(표시, 위)과 MAC 으로
        허브를 찾아 `id` 만 쓰는 자리들(노드 서비스 · 화이트리스트 보고). 후자는 `status`
        를 안 보므로 표시 갈래를 유지해도 판정이 오염되지 않는다.
        """
        return to_displayed_hub(row, self.hub_offline_threshold_seconds)

    @staticmethod
    def _node_count() -> object:
        # node_count 상관 스칼라 서브쿼리: (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id).
        # nodes만 FROM에 두면 바깥 hubs.c.id 참조가 자동 correlate 되어 허브당 노드 수를
        # 계산한다. 허브 목록·단건·미할당 3곳이 공유.
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        return (
            select(func.count())
            .select_from(nodes)
            .where(nodes.c.hub_id == hubs.c.id)
            .scalar_subquery()
            .label("node_count")
        )

    # ------------------------------------------------------------------ #
    # 원자                                                                 #
    # ------------------------------------------------------------------ #

    def announce(self, hub: Hub) -> Hub:
        # 상태 전이는 도메인이 결정한다(heartbeat 수신 = ONLINE). 저장소는 엔티티가 들고 온
        # status를 INSERT엔 그대로, ON CONFLICT엔 excluded(들어온 값)로 '반영만' 한다 —
        # 'ONLINE' 리터럴을 SQL에 못박지 않으므로, 도메인이 DISABLED 등 비복구 전이를
        # 도입해도 저장소는 손대지 않는다.
        hubs = HubRow.__table__
        # `id` 는 엔티티 값(`uuid7()`)이다 — DB 기본값(`gen_random_uuid()`)에 맡기면 이
        # 테이블만 PK 생성 규칙이 갈린다.
        # 시각 셋은 엔티티 값이 아니라 `now()` 다 — 포트 docstring 의 NOTE 참조(§6 판정).
        stmt = pg_insert(hubs).values(
            id=hub.id,
            name=hub.name,
            mac_address=hub.mac_address,
            firmware_version=hub.firmware_version,
            status=hub.status,
            last_seen_at=func.now(),
            created_at=func.now(),
            updated_at=func.now(),
        )
        # NOTE 여기에 엔티티 필드를 더 넣지 마라. 이미 등록된 허브가 하트비트를 보냈을 때
        #      `store_id`(엔티티는 없다)·`name`(운영자가 바꾼 것)·`created_at` 을 되쓰면
        #      **매장에서 떨어지거나 이름이 MAC 으로 되돌아간다.** 갱신하는 것은
        #      "살아 있음이 바꾸는 것"뿐이다.
        stmt = stmt.on_conflict_do_update(
            index_elements=[hubs.c.mac_address],
            set_={
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
        ).returning(*hubs.c)
        with write_tx(self.session_factory) as session:
            row = session.execute(stmt).mappings().first()
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        # `node_count` 는 세지 않는다(엔티티 기본값 0) — 보고마다 도는 자리인데 그 수를
        # 읽는 호출자가 없다. 수가 필요한 화면은 `find`·`find_all` 의 상관 서브쿼리가 채운다.
        return self._hub(row)

    def announce_many(self, hubs: list[Hub]) -> dict[str, Hub]:
        if not hubs:
            return {}
        hubs_table = HubRow.__table__
        # 칸마다 `announce` 와 같다 — 넣는 값 · 고치는 칸 셋 · 시각은 `now()`.
        # NOTE 고치는 칸을 늘리지 마라. 이유는 `announce` 의 NOTE 와 같다.
        stmt = pg_insert(hubs_table).values(
            [
                {
                    "id": hub.id,
                    "name": hub.name,
                    "mac_address": hub.mac_address,
                    "firmware_version": hub.firmware_version,
                    "status": hub.status,
                    "last_seen_at": func.now(),
                    "created_at": func.now(),
                    "updated_at": func.now(),
                }
                for hub in hubs
            ]
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[hubs_table.c.mac_address],
            set_={
                "status": stmt.excluded.status,
                "last_seen_at": func.now(),
                "updated_at": func.now(),
            },
        ).returning(*hubs_table.c)
        with write_tx(self.session_factory) as session:
            rows = session.execute(stmt).mappings().all()
        return {row["mac_address"]: self._hub(row) for row in rows}

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(
        self,
        *,
        store_id: UUID | AnyStore,
        hub_id: UUID,
        for_update: bool = False,
    ) -> Optional[Hub]:
        # store_id=UUID  : 테넌트(매장) 경계 안에서만 조회 → 타 매장 자원 접근 차단.
        # store_id=ANY_STORE: 매장 경계 없이 전역 조회 — MQTT 발행 토픽을 위한
        #   hub_id→MAC 해석(HubService.resolve_mac)용. 기본값이 없어서 "경계 없음"을
        #   부르는 쪽이 말해야 한다.
        hubs = HubRow.__table__
        criteria = [hubs.c.id == hub_id]
        if store_id is not ANY_STORE:
            criteria.append(hubs.c.store_id == store_id)
        statement = select(hubs, self._node_count()).where(*criteria)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다는 것이 포트 계약이다.
            # NOTE 아래는 `read_tx()` 가 아니라 자기 읽기 세션이라 주변 `UnitOfWork` 밖에서
            #      열린다 — `with` 가 끝나며 락이 풀리므로 오늘 이 켜기는 무효다.
            statement = statement.with_for_update()
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        # 저장값 그대로 — 이 결과가 페어링·작업서 검증의 판정 입력이다.
        return self._hub(row)

    def find_many(self, *, store_id: UUID | AnyStore, hub_ids: Sequence[UUID]) -> list[Hub]:
        """id 묶음 한 문장. 경계 규칙은 `find` 와 같다. 포트 docstring 참조."""
        if not hub_ids:
            return []
        hubs = HubRow.__table__
        criteria = [hubs.c.id.in_(list(hub_ids))]
        if store_id is not ANY_STORE:
            criteria.append(hubs.c.store_id == store_id)
        statement = select(hubs, self._node_count()).where(*criteria)
        with self.session_factory() as session:
            rows = session.execute(statement).mappings().all()
        return [self._hub(row) for row in rows]

    def find_by(self, *, mac_address: str, for_update: bool = False) -> Optional[Hub]:
        hubs = HubRow.__table__
        statement = select(hubs).where(hubs.c.mac_address == mac_address)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다는 것이 포트 계약이다.
            # NOTE 행이 없으면 잠기는 것도 없다(0행 락 반증, 포트 docstring).
            statement = statement.with_for_update()
        # 주변 `UnitOfWork` 가 있으면 그 세션으로 읽는다 — 같은 트랜잭션에서 방금 쓴 것을
        # 보고, `for_update` 의 락도 그 경계의 커밋까지 간다.
        with read_tx(self.session_factory) as session:
            # `.one_or_none()` — `uq_hubs_mac_address`(조건 없는 전면 유니크, NOT NULL
            # 컬럼)가 단건을 보장한다. 그 보장이 무너지는 날 `.first()` 는 두 행 중
            # 아무거나 조용히 돌려주고, 반환형의 `| None` 이 거짓말이 된다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        # 표시 변환 — `hub_service.assign` 이 이 엔티티를 읽어 화면에 보이던 상태를
        # 그대로 판정에 쓴다(node_count 는 채우지 않는다).
        return self._displayed_hub(row)

    def find_all(self, *, store_id: UUID | None | AnyStore) -> list[Hub]:
        # store_id=UUID      : 그 매장 소속.
        # store_id=None      : store_id IS NULL = 아직 매장에 배정 안 된 허브(온보딩 대기 풀).
        # store_id=ANY_STORE : 매장 경계 없이 전체.
        hubs = HubRow.__table__
        criteria = []
        if store_id is None:
            criteria.append(hubs.c.store_id.is_(None))
        elif store_id is not ANY_STORE:
            criteria.append(hubs.c.store_id == store_id)
        with self.session_factory() as session:
            rows = (
                session.execute(select(hubs, self._node_count()).where(*criteria).order_by(hubs.c.created_at))
                .mappings()
                .all()
            )
        # 표시 변환 — 이 목록이 DTO 없이 그대로 응답 본문이 된다.
        return [self._displayed_hub(r) for r in rows]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(
        self,
        *,
        store_id: UUID | None,
        hub_id: UUID,
        mutate: Callable[[Hub], None],
    ) -> Hub:
        hubs = HubRow.__table__
        # 경계 술어. `None` 은 "필터 없음"이 아니라 `IS NULL`(= 아직 미할당)이다 —
        # 쓰기에는 `ANY_STORE` arm 이 없으므로 여기 세 번째 갈래는 오지 않는다.
        scope = hubs.c.store_id.is_(None) if store_id is None else hubs.c.store_id == store_id
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다. `store_id=None` arm 은 "아직 미할당"을
            #     잠그므로, 할당 경로에서 "이미 할당됐나"라는 판정이 곧 락 술어가 된다 —
            #     판정과 갱신 사이에 TOCTOU 창이 없다.
            locked = (
                session.execute(select(hubs).where(hubs.c.id == hub_id, scope).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. 저장값 그대로 — 표시 판정을 태우면 굳은
            #     `OFFLINE` 이 (4)의 통짜 UPDATE 로 `hubs.status` 에 저장된다.
            #     node_count 는 이 SELECT 에 없다(엔티티 기본값 0). 저장 컬럼이 아니라
            #     계산 투영이므로 (4)에서도 쓰지 않는다.
            entity = self._hub(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE는
            #     발행되지 않고 write_tx가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. hubs 컬럼 10개 중 식별자를 뺀 9개를 전부 적는다.
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다
            #     (복원은 하고 mutate 도 먹었는데 되쓰지 않으므로). 세 집합(테이블 컬럼 ·
            #     엔티티 필드 · 아래 `.values()` 키)이 어긋나는 순간은
            #     tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다(그 래칫은
            #     **키만** 읽는다 — 값 표현식은 안 본다. 아래 `updated_at` 의 예외가
            #     래칫에 안 걸리는 이유다).
            #
            #     NOTE `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다.
            #     같은 컬럼을 하트비트 경로(`announce`)가 `now()` 로 찍고 있고,
            #     `hubs.updated_at` 은 DTO 없이 그대로 나가는 wire 값이라 여기서 앱 시계를
            #     쓰면 **한 컬럼이 두 시계로 갈린다**(포트 `announce` docstring 이 그것을
            #     금지한다). clock 규약(`app/common/clock.py`) §6 의 판정도 **`hubs.updated_at`
            #     은 DB 시계 유지**다((c) 위반). 즉 "나중에 앱 시계로 통일한다"가 아니라
            #     여기가 종착지다 — 옮기려면 announce 경로와 wire 노출을 먼저 없애야 한다.
            #     대가: mutate 가 아무것도 안 바꿔도 `updated_at` 이 움직인다(파일럿이
            #     Aircon 에서 정지시킨 "무변경 PATCH" 성질이 Hub 엔 아직 없다).
            #     NOTE 그 대가가 오늘 안 드러나는 근거는 **호출자 수가 아니라 락 술어**다:
            #     등록·해제 두 호출자 다 `store_id` 경계를 락 술어에 함께 걸어(등록은
            #     `IS NULL`, 해제는 그 매장), 콜백이 그 컬럼을 반드시 바꾸는 행만 잠근다.
            #     이미 그 상태인 행은 (1)에서 0행이라 404 로 끝나고 UPDATE 까지 못 온다.
            #     그래서 경계 없는 arm 을 여는 순간(예: `store_id=ANY_STORE` 로 잠그는
            #     mutate) 이 대가가 살아난다. U 의 호출자를 다시 세는 명령:
            #         grep -rn "hub_repository\.update(" app/ --include=*.py
            row = (
                session.execute(
                    update(hubs)
                    .where(hubs.c.id == hub_id, scope)
                    .values(
                        store_id=entity.store_id,
                        name=entity.name,
                        mac_address=entity.mac_address,
                        firmware_version=entity.firmware_version,
                        ip_address=entity.ip_address,
                        status=entity.status.value,
                        last_seen_at=entity.last_seen_at,
                        created_at=entity.created_at,
                        updated_at=func.now(),
                    )
                    .returning(*hubs.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 같아서
            #     락이 잡힌 행은 반드시 갱신된다. **단 하나의 예외가 있다**: 콜백이
            #     경계 컬럼(`store_id`)을 바꾸는 등록 arm 이다. 그때도 UPDATE 의 WHERE 는
            #     문장 시작 시점의 저장값(아직 NULL)으로 평가되므로 1행이 맞는다.
            #     그래도 막는 이유는 두 술어 중 한쪽만 손대는 것이 실제로 일어나는
            #     변경이기 때문이다 — 그 순간 여기가 0행이 되고, 방어가 없으면 (5)의
            #     `to_hub(None)` 이 TypeError 로 터져 타입 있는 404 가 무번역 500 으로
            #     열화한다. 실패 모드를 열화시키지 않는 한 줄이다.
            if row is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다 — 쓰기 응답에 표시 판정을
        #     담으면 "방금 저장한 것"과 "화면에 보이는 것"이 갈린다.
        return self._hub(row)

    def record_whitelist_report(self, *, hub_id: UUID, report: dict, observed_at: datetime) -> None:
        """허브가 보낸 화이트리스트 상태 원문으로 덮어쓴다 — `update(mutate)` 왕복 밖의 전용 원자.

        지금 값보다 이르게 받은 보고면 덮지 않는다. 비교는 WHERE 에 두어 읽기와 쓰기가 한 문장이다.

        **`HubRow` 에 이 두 컬럼을 선언하지 않는다.** `Hub` 엔티티가 이 값을 필드로 안
        가지므로(정본이 아니라 관측 스냅샷이다), ORM 에 컬럼을
        더하면 `test_orm_conventions.py` 의 "저장 컬럼 ↔ 엔티티 필드 1:1" 래칫
        (`test_stored_columns_and_entity_fields_are_one_to_one`)이 `HubRow.__table__` 전체와
        `Hub.model_fields` 를 통짜로 맞대면서 즉시 깨진다 — 그 래칫은 "이 컬럼은 U 슬롯
        밖에서만 쓴다"는 사정을 안 봐준다. `device_kind`(생성 컬럼, 위 클래스 docstring
        NOTE)가 이미 같은 이유로 ORM 선언 밖에 있다 — 이 칸 둘도 같은 자리에 선다.

        **그렇다고 raw `text()` 는 안 쓴다** — `test_orm_conventions.py::
        test_no_raw_text_calls_in_persistence_repositories` 가 `persistence/` 저장소의
        `text()` 호출을 0으로 잠가 뒀다(C-1e 래칫). 대신 `sqlalchemy.table()`/`column()` 로
        **이 메서드 전용의 가벼운 Core 표현**(`_hubs_whitelist_columns`, 모듈 상단)을 만들어
        쓴다 — `HubRow.__table__` 과는 별개 객체라 위 1:1 래칫의 대상도 아니고, `text()` 도
        아니라 저 래칫도 안 건드린다.

        행 upsert 가 아니다 — 허브 행 자체는 `announce` 가 이미 만들어 뒀다는 전제다(포트
        docstring). 존재하지 않는 `hub_id` 면 0행 UPDATE 로 조용히 끝난다 — 유일 호출부
        (MQTT 구독자의 `hub_status` 콜백)는 이미 그 허브의 존재를 전제로 도는 경로라 이
        슬롯이 다시 확인할 이유가 없다.
        """
        hubs = _hubs_whitelist_columns
        with write_tx(self.session_factory) as session:
            session.execute(
                update(hubs)
                .where(
                    hubs.c.id == hub_id,
                    or_(hubs.c.whitelist_reported_at.is_(None), hubs.c.whitelist_reported_at <= observed_at),
                )
                .values(whitelist_report=report, whitelist_reported_at=observed_at)
            )

    def get_whitelist_report(self, *, hub_id: UUID) -> tuple[Optional[dict], Optional[datetime]]:
        """`record_whitelist_report` 가 써 둔 원문과 관측 시각을 그대로 읽는다.

        `record_whitelist_report` 와 같은 이유로 `_hubs_whitelist_columns`(가벼운 Core
        표현)를 쓴다 — `HubRow.__table__` 이 아니라서 1:1 래칫과 무관하고, 단순 `select`
        라 raw `text()` 도 필요 없다.

        **읽기라 `session_factory()` 를 직접 연다**(`write_tx` 가 아니다) — 이 파일의
        R 슬롯이 전부 그렇듯 이 슬롯도 `UnitOfWork` 의 주변 세션에 합류하지 않는다.

        Returns:
            `(report, observed_at)`. 허브가 한 번도 보고하지 않았거나(둘 다 NULL) `hub_id`
            가 없으면(0행) `(None, None)` — 이 슬롯은 U 짝처럼 부재를 예외로 승격하지 않는다.
        """
        hubs = _hubs_whitelist_columns
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(hubs.c.whitelist_report, hubs.c.whitelist_reported_at).where(hubs.c.id == hub_id)
                )
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None, None
        return row["whitelist_report"], row["whitelist_reported_at"]

    def next_whitelist_revision(self, *, hub_id: UUID, floor: int) -> int:
        """`GREATEST(COALESCE(whitelist_revision, 0) + 1, :floor)` 한 문장으로 발급한다.

        발급과 저장이 한 UPDATE 안에 있으므로, 같은 허브를 겨눈 동시 호출은 Postgres 의
        행 단위 UPDATE 락이 줄 세운다 — 두 번째 실행은 첫 번째가 커밋할 때까지 이
        문장 자체에서 대기하다가 이미 갱신된 값을 자기 계산의 입력으로 본다.

        `write_tx` 를 쓴다 — 주변 `UnitOfWork` 가 있으면 합류하고 없으면 이 문장
        하나가 트랜잭션이다. `_hubs_whitelist_columns`(가벼운 Core 표현)를 쓴다 —
        `HubRow` 에 이 칼럼이 없는 이유는 클래스 docstring 참조.
        """
        hubs = _hubs_whitelist_columns
        try:
            with write_tx(self.session_factory) as session:
                revision = session.execute(
                    update(hubs)
                    .where(hubs.c.id == hub_id)
                    .values(
                        whitelist_revision=func.greatest(
                            func.coalesce(hubs.c.whitelist_revision, 0) + 1, floor
                        )
                    )
                    .returning(hubs.c.whitelist_revision)
                ).scalar_one_or_none()
        except IntegrityError as exc:
            if _REVISION_RANGE_CONSTRAINT in str(exc.orig):
                raise ValueError(
                    f"허브 화이트리스트 revision 이 계약 범위(1..{UINT32_MAX}) 밖이다: hub_id={hub_id}"
                ) from exc
            raise
        if revision is None:
            raise AppException(DeviceErrorCode.HUB_NOT_FOUND)
        return revision
