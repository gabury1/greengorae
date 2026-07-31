"""HubRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

from typing import Callable, Optional
from uuid import UUID

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker

from app.common.error import AppException, DeviceErrorCode
from app.core.adapters.outbound.persistence.device_row_converters import (
    to_displayed_hub,
    to_hub,
)
from app.core.adapters.outbound.persistence.orm.device import (
    HubRow,
    NodeRow,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.ports.repositories.hub_repository import HubRepository
from app.core.ports.repositories.store_scope import ANY_STORE, AnyStore
from app.core.domain.models.device.enums.device_status import DeviceStatus
from app.core.domain.models.device.hub import Hub
from app.core.domain.services.device.offline_status_service import OfflineStatusService


class PostgresHubRepository(HubRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(auth 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close) — 구 "메서드=
    트랜잭션"(`engine.begin()`/`engine.connect()`) 경계를 그대로 보존한다. 쓰기
    메서드는 `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고,
    읽기 메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다 — 메서드가 어느 헬퍼를 쓰는지가
    곧 그 메서드의 읽기/쓰기 구분이다.
    순수 CRUD·단건 SELECT는 SQLAlchemy Core `select()`/`insert()`/`update()`
    표현식(ORM 엔티티 `__table__`)으로 수행한다. upsert는 Postgres dialect
    `pg_insert().on_conflict_do_update()` 표현식으로 수행한다 — raw `text()`는 없다.
    예외는 `update`(U 슬롯)와 `release`(원자) 둘로, 둘 다 대상 행을 먼저
    `SELECT … FOR UPDATE` 로 잠근 뒤 같은 `write_tx` 안에서 후속 문장을 발행한다.

    `NodeRow.__table__`을 읽기용(node_count 상관 서브쿼리)과 **쓰기용**(`release` 의
    자식 노드 해제) 둘 다에 쓴다. 쓰기까지 여기서 하는 이유는 원자성이 컬럼 소유권보다
    위이기 때문이다 — "메서드 하나 = Session 하나"라 두 포트로 가르면 트랜잭션이
    갈리고, 그 갈린 틈이 정확히 `release` 가 없애려는 창이다(`AirconRepository.
    decommission` 이 `clear_nodes_by_aircon` 을 흡수한 것과 같은 근거). ORM 테이블은
    독립성 계약 노드가 아니므로 저장소 교차가 아니다 — 나열된 것은 `postgres_*` 모듈이고
    `orm/*` 은 공유 헬퍼라 명시적으로 빠져 있다. 선례는 `postgres_node_repository` 의
    `HubRow` 읽기다.

    노드 임계(`offline_threshold_seconds`)는 받지 않는다 — 여기서 세우는 엔티티는 Hub
    뿐이라 `hub_offline_threshold_seconds` 하나만 쓴다. 안 쓰는 인자를 계속 받으면
    조립기가 그걸 넘기다 TypeError 로 터진다(PostgresStoreRepository 선례).
    """

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        hub_offline_threshold_seconds: int = OfflineStatusService.HUB_OFFLINE_THRESHOLD_SECONDS,
    ):
        self.session_factory = session_factory
        # 오프라인 판정 임계 — 운영 튜닝용 주입값(기본값·판정 규칙은 도메인
        # OfflineStatusService 소유). 허브=heartbeat 주기.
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
        `GET /hubs/unregistered`, `find_by` → `POST /stores/{id}/hubs` — `hub_service.
        register` 가 이 엔티티의 사본을 그대로 싣는다). 여기서 표시 판정을 걷으면 화면의
        오프라인 표시가 사라진다 — 그건 이 항목의 범위가 아니다(표시 갈래를 조회 포트로
        옮기는 것은 별건이다).
        쓰기로 되돌아가는 경로(U 의 복원)와 판정 입력이 되는 `find` 는 `_hub` 를 쓴다.
        `find_by` 는 소비자가 둘이라 갈래가 섞인다 — `register`(표시, 위)와
        `DeviceRegistrationService.upsert_node`(판정: 허브 존재 확인 후 `hub.id` 만 쓴다).
        후자는 `status` 를 안 보므로 오늘은 표시 갈래를 유지해도 판정이 오염되지 않는다.
        """
        return to_displayed_hub(row, self.hub_offline_threshold_seconds)

    @staticmethod
    def _node_count() -> object:
        # node_count 상관 스칼라 서브쿼리: (SELECT count(*) FROM nodes n WHERE n.hub_id = h.id).
        # nodes만 FROM에 두면 바깥 hubs.c.id 참조가 자동 correlate 되어 허브당 노드 수를
        # 계산한다(구 raw text와 동일 SQL). 허브 목록·단건·미등록 3곳이 공유.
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
        nodes = NodeRow.__table__
        # `id` 는 엔티티 값(`uuid7()`)이다 — 전에는 여기만 DB `gen_random_uuid()`(uuid4)라
        # 다른 11개 엔티티와 PK 생성 규칙이 갈려 있었다.
        # 시각 셋은 엔티티 값이 아니라 `now()` 다 — 포트 docstring 의 ⚠️ 참조(§6 판정).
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
        # ⚠️ 여기에 엔티티 필드를 더 넣지 마라. 이미 등록된 허브가 하트비트를 보냈을 때
        #    `store_id`(엔티티는 없다)·`name`(운영자가 바꾼 것)·`created_at` 을 되쓰면
        #    **매장에서 떨어지거나 이름이 MAC 으로 되돌아간다.** 갱신하는 것은
        #    "살아 있음이 바꾸는 것"뿐이다.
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
            # node_count 상관 서브쿼리는 RETURNING에서 대상 행에 correlate되지 않으므로
            # (SQLAlchemy가 hubs를 서브쿼리 FROM에 끌어와 cartesian) 동일 트랜잭션에서
            # 값 동일한 count를 별도 조회해 채운다(구 RETURNING 서브쿼리와 결과 동일).
            node_count = session.execute(
                select(func.count()).select_from(nodes).where(nodes.c.hub_id == row["id"])
            ).scalar_one()
        # 저장값 그대로 복원한다. 표시 판정을 태워도 결과가 같다 — 방금 `last_seen_at`을
        # `now()`로 썼으므로 임계 안이다. 같은 값이면 담지 않는 쪽을 고른다.
        return self._hub({**row, "node_count": node_count})

    def release(self, hub_id: UUID, *, store_id: UUID) -> int:
        """매장 소속 해제 — 자식 노드 해제 + hubs 소속 해제를 한 트랜잭션으로.

        (1) 잠그는 SELECT 에 **경계 술어를 함께 건다**(U 슬롯과 같은 등급). 전에는
            `HubService.unregister` 가 `find_hub(store_id, hub_id)` 로 경계를 확인한 뒤
            매장 술어 없는 `clear_nodes_aircon_by_hub`/`update_hub_store` 를 **각각
            다른 세션**으로 불렀다 — 그 사이가 TOCTOU 창이었다.
        (2) 두 UPDATE 가 한 트랜잭션에서 커밋된다. 갈려 있으면 그 사이에 낀 페어링이
            "매장에서 떨어진 허브의 노드가 옛 매장 에어컨을 가리키는" 행을 남기고,
            조회는 hubs 를 조인하므로 화면에 안 보인다. **여기서 없앤 것은 해제 내부의
            그 분할이었고, 반대편 쓰기는 Node 포트 전환이 닫았다**(2026-07-31):
            원자 `NodeRepository.claim_slot` 의 UPDATE 는 WHERE 에 hubs 조인 + 매장
            술어를 들고, 같은 트랜잭션이 hubs 행을 `FOR SHARE` 로 먼저 잡는다.
            그 락과 아래 (1)의 `FOR UPDATE` 가 서로를 막으므로 어느 쪽이 먼저 잡든
            결말이 하나다 — 해제가 먼저면 페어링이 거절되고, 페어링이 먼저면 아래
            노드 해제가 그 행까지 보고 푼다(반환 수에도 들어간다).
        (3) 반환은 해제된 노드 수 — 라우터가 `{"unpaired_nodes": n}` 으로 그대로
            내보내는 wire 계약이라 `-> bool` 이 아니라 `-> int` 다.

        아래 두 UPDATE 는 구 `NodeRepository.clear_nodes_aircon_by_hub` 와
        `update_hub_store(hub_id, None)` 에서 **그대로 옮긴 것**이다. 바뀐 것은 hubs
        UPDATE 의 WHERE 에 `store_id` 가 함께 걸린 것 하나다 — 읽기만 술어로 좁히고
        쓰기를 놓치는 것이 2026-07-31 WorkOrder 전환의 실제 사고였다.
        """
        hubs = HubRow.__table__
        nodes = NodeRow.__table__
        scope = hubs.c.store_id == store_id
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다 — 0행이면 여기서 끝난다(타 매장 404).
            #     이 락이 잡히기 전에는 아래 어떤 문장도 발행되지 않는다.
            locked = (
                session.execute(select(hubs.c.id).where(hubs.c.id == hub_id, scope).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(DeviceErrorCode.HUB_NOT_FOUND)

            # (2) 자식 노드 해제. `aircon_id IS NOT NULL` 술어가 **필수**다 — rowcount 가
            #     그대로 HTTP 본문의 `unpaired_nodes` 라, 술어가 없으면 이미 풀려 있던
            #     노드까지 세어 응답 숫자가 조용히 틀려진다.
            unpaired = session.execute(
                update(nodes)
                .where(
                    nodes.c.hub_id == hub_id,
                    nodes.c.aircon_id.isnot(None),
                )
                .values(aircon_id=None, updated_at=func.now())
            ).rowcount

            # (3) 허브를 미등록 풀로 되돌린다. 술어는 (1)의 락 술어와 같다.
            session.execute(
                update(hubs).where(hubs.c.id == hub_id, scope).values(store_id=None, updated_at=func.now())
            )
        return unpaired

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, hub_id: UUID, *, store_id: UUID | AnyStore) -> Optional[Hub]:
        # store_id=UUID  : 테넌트(매장) 경계 안에서만 조회 → 타 매장 자원 접근 차단.
        # store_id=ANY_STORE: 매장 경계 없이 전역 조회 — MQTT 발행 토픽을 위한
        #   hub_id→MAC 해석(HubService.resolve_mac)용. 기본값이 없어서 "경계 없음"을
        #   부르는 쪽이 말해야 한다.
        hubs = HubRow.__table__
        criteria = [hubs.c.id == hub_id]
        if store_id is not ANY_STORE:
            criteria.append(hubs.c.store_id == store_id)
        with self.session_factory() as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(select(hubs, self._node_count()).where(*criteria)).mappings().one_or_none()
        if row is None:
            return None
        # 저장값 그대로 — 이 결과가 페어링·작업서 검증의 판정 입력이다.
        return self._hub(row)

    def find_by(self, *, mac_address: str) -> Optional[Hub]:
        hubs = HubRow.__table__
        with self.session_factory() as session:
            # `.one_or_none()` — `uq_hubs_mac_address`(조건 없는 전면 유니크, NOT NULL
            # 컬럼)가 단건을 보장한다. 그 보장이 무너지는 날 `.first()` 는 두 행 중
            # 아무거나 조용히 돌려주고, 반환형의 `| None` 이 거짓말이 된다.
            row = (
                session.execute(select(hubs).where(hubs.c.mac_address == mac_address))
                .mappings()
                .one_or_none()
            )
        if row is None:
            return None
        # 표시 변환 — `hub_service.register` 가 이 엔티티를 읽어 화면에 보이던 상태를
        # 그대로 판정에 쓴다(node_count 는 채우지 않는다 — 구 `find_hub_by_mac` 과 동일).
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
        hub_id: UUID,
        mutate: Callable[[Hub], None],
        *,
        store_id: UUID | None,
    ) -> Hub:
        hubs = HubRow.__table__
        # 경계 술어. `None` 은 "필터 없음"이 아니라 `IS NULL`(= 아직 미등록)이다 —
        # 쓰기에는 `ANY_STORE` arm 이 없으므로 여기 세 번째 갈래는 오지 않는다.
        scope = hubs.c.store_id.is_(None) if store_id is None else hubs.c.store_id == store_id
        with write_tx(self.session_factory) as session:
            # (1) 경계 술어를 락 술어에 함께 건다. `store_id=None` arm 은 "아직 미등록"을
            #     잠그므로, 등록 경로에서 "이미 등록됐나"라는 판정이 곧 락 술어가 된다 —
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
            #     ⚠️ `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다.
            #     같은 컬럼을 하트비트 경로(`announce`)가 `now()` 로 찍고 있고,
            #     `hubs.updated_at` 은 DTO 없이 그대로 나가는 wire 값이라 여기서 앱 시계를
            #     쓰면 **한 컬럼이 두 시계로 갈린다**(포트 `announce` docstring 이 그것을
            #     금지한다). 구 `update_hub_store`/`update_hub_name` 도 둘 다
            #     `updated_at=func.now()` 였다 — 이 슬롯화는 그 값을 안 건드린다.
            #     clock 주입 방식은 P1-b 에서 정해졌고(`app/common/clock.py`), 그 §6 의
            #     판정은 **`hubs.updated_at` 은 DB 시계 유지**다((c) 위반). 즉 "나중에 앱
            #     시계로 통일한다"가 아니라 여기가 종착지다 — 옮기려면 announce 경로와
            #     wire 노출을 먼저 없애야 한다.
            #     대가: mutate 가 아무것도 안 바꿔도 `updated_at` 이 움직인다(파일럿이
            #     Aircon 에서 정지시킨 "무변경 PATCH" 성질이 Hub 엔 아직 없다). 오늘 U 의
            #     호출자는 등록 하나뿐이고 등록은 언제나 두 컬럼을 바꾸므로 도달 경로가 없다.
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
