"""StoreRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

import json
from typing import Callable, Optional
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import BigInteger, Text, cast, func, insert, select, update
from sqlalchemy.engine import RowMapping
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.common.error import AppException, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.control import ControlPolicyRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.write_tx import read_tx, write_tx
from app.core.domain.models.control.values.default_control_policy import (
    DEFAULT_BUSINESS_HOURS_ONLY,
    DEFAULT_MAX_TARGET_TEMP_C,
    DEFAULT_MIN_COMMAND_INTERVAL_SECONDS,
    DEFAULT_MIN_TARGET_TEMP_C,
    DEFAULT_POLICY_MODE,
    DEFAULT_POLICY_NAME,
    DEFAULT_POLICY_STATUS,
    DEFAULT_TARGET_TEMP_C,
    DEFAULT_TEMPERATURE_DEADBAND_C,
)
from app.core.domain.models.store.enums.store_status import StoreStatus
from app.core.domain.models.store.store import Store
from app.core.ports.repositories.store_repository import Bucket, StoreRepository
from app.core.ports.repositories.store_scope import UNSET, Unset


class PostgresStoreRepository(StoreRepository):
    """`StoreRepository` 정본 네 슬롯의 Postgres 구현 — 변환과 왕복만 한다.

    업무 판정은 여기 없다. 규칙은 위층(usecase·엔티티)이 이미 걸었고, 이 클래스가
    소유하는 것은 `StoreRow` 와 `Store` 사이의 기술 매핑뿐이다.

    엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(device 저장소와 동형).
    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 읽기 메서드
    (R 슬롯 `find`·`find_all`)는 `read_tx()` 로 연다 — 메서드가 어느 헬퍼를 쓰는지가 곧
    그 메서드의 읽기/쓰기 구분이다(hub 저장소와 동형). `read_tx` 는 주변 `UnitOfWork` 가
    있으면 **그 트랜잭션 안에서 읽는다** — 작업서 완료가 매장을 승격하기 전에 이 슬롯으로
    상태를 보므로, 별도 세션이면 아직 커밋 안 된 값을 못 본다.
    `update`(U 슬롯)와 `create`(C, 곁다리 정책 INSERT 포함)는 둘 다 한 `write_tx` 안에서
    두 문장을 발행한다: 전자는 락 SELECT → 통짜 UPDATE, 후자는 stores INSERT →
    control_policies INSERT.

    조회(투영·집계·존재 판정·관용 파싱) 계약은 여기 없다 —
    `postgres_store_queries.PostgresStoreQueries`가 가진다. import-linter 독립성 계약이
    파일 단위라 두 구현은 서로 import 하지 않는다. R 슬롯이 있다고 그쪽이 줄지 않는다:
    여기가 주는 것은 **저장값 그대로의 엔티티**뿐이고, 존재 판정은 `StoreQueries.exists`
    가 진다(포트 `find` docstring 의 NOTE).

    `ControlPolicyRow.__table__`을 **쓰기**에 쓴다(`create`의 기본 정책 INSERT).
    남의 테이블이지만 원자성이 컬럼 소유권보다 위다 — 별도 저장소로 쪼개면 두 커밋이
    갈려 "정책 없는 매장"이 커밋된 채 남는다(백필 마이그레이션
    `20260710_0001` 의 존재 자체가 그 상태가 실재했다는 증거다). 같은 근거로
    `AirconRepository.delete`(정본 D)가 노드 해제를 자기 안에 두고 있다. ORM 테이블은
    독립성 계약 노드가 아니므로 저장소 교차가 아니다.
    **온도범위 갱신(`retune`)은 여기 없다** — `postgres_control_policy_repository.py`
    가 진다(그쪽 포트 docstring 에 근거).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _store(row: RowMapping) -> Store:
        """정본 복원 — **저장값 그대로, 엄격하게.**

        `schedule`·`business_hours` 두 JSONB 가 여기서 값객체로 복원되고, 어느 쪽이 깨져도
        같은 코드로 막힌다(아래).

        관용(깨진 `schedule` JSONB → 빈 값 강하)을 여기 두면 안 된다. U 가 통짜 UPDATE
        라 그 빈 값이 (4)에서 되쓰여 **제어 스케줄이 영구 소실**된다(04 §I). 파싱
        실패는 `StoreSchedule` 의 validator 가 막고, 아래에서 타입 있는 에러로 번역된다
        — 관용은 `PostgresStoreQueries.get_schedule` 에만 있다.

        `status`(문자열 → `StoreStatus`)·`schedule`(dict → `StoreSchedule`)·
        `business_hours`(dict → `BusinessHours`, NULL → `None`) 변환은 pydantic 이 한다.
        표시 판정을 태우는 자리는 없다 — 매장에는 lazy 오프라인 판정 같은 것이 없다.

        **실패는 타입 있는 에러다**(`STORE_SCHEDULE_CORRUPTED`, 409). 관용이 아니다 —
        여전히 막고, 다만 막힌 이유가 읽힌다. 여기 한 자리에 두는 이유는 이 복원을 타는 슬롯이
        넷(`find`·`find_all`·`create`·`update`)이고 그 위로 **막히는 경로가 다섯**이기
        때문이다(영업시간 저장 · 스케줄 저장 · 매장 커미셔닝 · 초대 발급 · 사장님 합류).
        슬롯마다 옮기면 그 다섯이 서로 다른 코드를 낸다.

        TODO(정본 통일) **복구 경로는 아직 없다** — 이 코드가 뜨는 매장은 직접 SQL 말고
          빠져나올 길이 없다. 08 문서 D2 의 ㉠(복원 없이 덮는 좁은 슬롯)을 지금 안 만든
          이유는 `business_hours ↔ stores.schedule.operating` 정본 통일이 예정돼 있어
          (spec §14 비범위) 곧 바뀔 구조 위에 짓게 되기 때문이다. **그 PR 의 선행 작업으로
          접었다** — 마이그레이션이 옛 행을 훑는 순간이 곧 이 코드가 뜨는 순간이다.
        """
        try:
            return Store(**dict(row))
        except ValidationError as exc:
            raise AppException(StoreErrorCode.STORE_SCHEDULE_CORRUPTED) from exc

    @staticmethod
    def _schedule_json(store: Store) -> dict:
        """`StoreSchedule` → JSONB 로 넣을 순수 dict.

        `model_dump()` 가 아니라 `model_dump_json()` 을 거친다 — 중첩 값(시각·소수)의
        JSON 표현을 pydantic 이 정하게 두려는 것이고, 저장 표현이 그 규칙에 고정된다.
        `model_dump()` 로 바꾸면 같은 엔티티가 다른 JSONB 로 저장된다.
        """
        return json.loads(store.schedule.model_dump_json())

    @staticmethod
    def _business_hours_json(store: Store) -> Optional[dict]:
        """`BusinessHours` → JSONB 로 넣을 순수 dict. 미설정(`None`)이면 `None`(SQL NULL).

        저장 모양은 **앱이 보낸 표기 그대로**다 — 앱 계약(`GET /mobile/settings`)이 이
        모양을 되읽는다. 그래서 두 부분을 다르게 덤프한다:
        쉬는 요일은 키를 남기고 값만 `null` 로 두고(요일 일곱이 늘 있다), 날짜 예외 한 줄은
        값이 있는 칸만 싣는다(휴무 줄에 `open: null` 을 붙이지 않는다).
        """
        business_hours = store.business_hours
        if business_hours is None:
            return None
        return {
            "weekly": business_hours.weekly.model_dump(mode="json"),
            "overrides": [o.model_dump(mode="json", exclude_none=True) for o in business_hours.overrides],
        }

    # ------------------------------------------------------------------ #
    # C                                                                    #
    # ------------------------------------------------------------------ #

    def create(self, store: Store) -> Store:
        """매장 행 + 그 매장의 기본 제어정책 행을 한 트랜잭션으로 쓴다.

        곁다리 쓰기(기본 `control_policies` 한 행)가 같은 트랜잭션에 붙어 있다. 이름이
        원자 동사가 아닌 것은 의도다 — 그 곁다리는 **"쪼갤 수 없어서"가 아니라 "쪼갤 값이
        없어서"** 남아 있고(포트 docstring 의 근거 문단), 이름이 원자라고 말하면 다음
        사람이 "못 건드린다"로 읽는다.
        """
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            # 식별자와 `region` 은 엔티티가 들고 온다 — 둘 다 업무 규칙이라
            # `Store.register` 가 정한다. 여기서 발급하거나 리터럴로 넣지 않는다.
            #
            # NOTE `created_at`/`updated_at` 은 `.values()` 에 **없다.** 컬럼
            #    `server_default now()`(DB 시계)를 받는다 — `list_store_summaries` 가
            #    `order_by(created_at desc)` 로 정렬하므로 두 시계가 섞이면 안 된다
            #    (clock 규약 §6 판정 (b)). 엔티티가 값을 들고 오지만 저장을 지시하지
            #    않는다. 그 비대칭의 정본은 이 주석이 아니라
            #    tests/unit/test_orm_conventions.py 의 `_CANON_CRUD_ADAPTERS` 여섯째 칸이다.
            #    나머지 컬럼은 DB/파이썬 기본값에 맡기지 않고 전부 적는다 — 엔티티가
            #    같은 값을 들고 오므로 저장되는 행은 같지만, 명시해야 래칫이 "컬럼이
            #    늘었는데 안 따라왔다"를 잡는다.
            row = (
                session.execute(
                    insert(stores)
                    .values(
                        id=store.id,
                        name=store.name,
                        address=store.address,
                        region=store.region,
                        store_type=store.store_type,
                        status=store.status.value,
                        floor_area_m2=store.floor_area_m2,
                        aircon_count=store.aircon_count,
                        business_hours=self._business_hours_json(store),
                        schedule=self._schedule_json(store),
                        last_occupied=store.last_occupied,
                    )
                    .returning(*stores.c)
                )
                .mappings()
                .first()
            )
            self._insert_default_control_policy(session, store.id)
        # 입력 엔티티가 아니라 RETURNING 행으로 재구성해 돌려준다 —
        # `floor_area_m2` 가 numeric(10,2) 라 저장 시 반올림된 값이 응답 계약이다.
        return self._store(row)

    @staticmethod
    def _insert_default_control_policy(session: Session, store_id: UUID) -> None:
        """`create` 의 두 번째 문장 — 매장 대표 제어정책 기본값 INSERT.

        `create` 안에 인라인하지 않고 뗀 이유는 두 가지다:
        ① 트랜잭션은 그대로다(같은 `session` 을 받는다) — 원자성은 안 깨진다.
        ② `.values()` 래칫(`_CANON_CRUD_ADAPTERS` 의 C 대조)이 "한 메서드 안의 **유일한**
           `.values()`" 를 전제한다. 두 INSERT 가 한 메서드에 있으면 그 래칫이
           `create` 를 아예 못 잰다 — "위반 0"이 아니라 "검사기가 안 봄"이 된다.

        회수(D-store): "무엇을 기본값으로 삼는가"는 업무 규칙이라 값의 정본은
        domain/models/control/values/default_control_policy.py 가 쥔다. 이 쓰기가
        원자적이어야 한다는 이유만으로 저장소가 남아 값을 참조·삽입한다.
        (분류 M-2 / M-3 과 같은 판단 기준 — 받을 저장소가 있어도 트랜잭션 경계가 우선한다.)
        """
        control_policies = ControlPolicyRow.__table__
        session.execute(
            control_policies.insert().values(
                id=str(uuid7()),
                store_id=store_id,
                aircon_id=None,
                name=DEFAULT_POLICY_NAME,
                mode=DEFAULT_POLICY_MODE,
                status=DEFAULT_POLICY_STATUS,
                min_target_temp=DEFAULT_MIN_TARGET_TEMP_C,
                max_target_temp=DEFAULT_MAX_TARGET_TEMP_C,
                default_target_temp=DEFAULT_TARGET_TEMP_C,
                temperature_deadband_c=DEFAULT_TEMPERATURE_DEADBAND_C,
                min_command_interval_seconds=DEFAULT_MIN_COMMAND_INTERVAL_SECONDS,
                business_hours_only=DEFAULT_BUSINESS_HOURS_ONLY,
                parameters={"source": "dashboard_store_create"},
            )
        )

    # ------------------------------------------------------------------ #
    # R                                                                    #
    # ------------------------------------------------------------------ #

    def find(self, store_id: UUID, *, for_update: bool = False) -> Optional[Store]:
        """매장 하나를 엔티티로 되찾는다. 없으면 `None`. **경계 인자가 없다**(03 규칙 4).

        복원은 `_store` 가 한다 — **저장값 그대로, 엄격하게**. 깨진 `schedule` JSONB 는
        여기서 `STORE_SCHEDULE_CORRUPTED`(409) 로 막힌다(관용은
        `PostgresStoreQueries.get_schedule` 에만 있다). 그 비대칭의 근거는 `update` 가
        통짜 UPDATE 라는 것이다.

        `for_update=True` 면 `SELECT … FOR UPDATE` 로 나간다. 락 술어는 `id` 하나다.

        NOTE **존재 판정에 쓰지 마라.** "이 매장이 있나"만 묻는 자리는 `StoreQueries.exists`
        다 — 그쪽 목적이 "FK 위반 500 대신 404" 인데 여기로 바꾸면 깨진 `schedule` 을 가진
        매장에서 재구성이 막혀 404 도 201 도 아닌 409 가 된다(포트 docstring).
        NOTE **남은 창(닫았다고 쓰지 않는다):** 그 실패 모드는 이 슬롯의 호출자에게도 그대로
        붙는다. 작업서 완료가 승격 대상을 보려고 이 슬롯을 타므로, 깨진 행을 가진 매장이면
        완료 자체가 409 로 막힌다. 그걸 감수한 이유는 "매장을 엔티티로 읽어야 전이를
        엔티티가 진다" 이고, 복구 경로는 아직 없다(`_store` 의 TODO).
        """
        stores = StoreRow.__table__
        statement = select(stores).where(stores.c.id == store_id)
        if for_update:
            # 고칠 셈으로 읽는 자리 — 커밋까지 이 행을 쥔다(포트 docstring).
            statement = statement.with_for_update()
        with read_tx(self.session_factory) as session:
            # `.first()` 가 아니라 `.one_or_none()` — 이 슬롯은 "단건"을 반환형(`| None`)으로
            # 주장하고, 그 주장을 지지하는 것은 PK 유일성뿐이다. `.first()` 는 2행이 나와도
            # 첫 번째를 조용히 돌려주므로 주장이 깨져도 아무도 모른다.
            row = session.execute(statement).mappings().one_or_none()
        if row is None:
            return None
        return self._store(row)

    def find_all(self, *, status: StoreStatus | Unset = UNSET, bucket: Bucket | Unset = UNSET) -> list[Store]:
        """매장 목록을 엔티티로 준다. **경계 인자가 없다** — 매장은 매장에 안 매달린다.

        선택 필터는 `status` · `bucket` 둘이다. 기본값이 `UNSET`("술어를 안 건다")인 것이 3어휘
        규약이고, `None` 을 기본값으로 쓰면 그 자리가 SQL NULL 과 겸해져 조용히 틀린다
        (`ports/repositories/store_scope.py`). 버킷은 DB 해시(`hashtext(id)`)로 가른다 —
        스케줄러가 여럿이어도 같은 매장을 같은 몫으로 본다.

        정렬은 `created_at` 하나다 — 화면 순서(요약 목록의 `created_at desc`)는 조회 쪽
        (`PostgresStoreQueries.list_store_summaries`)이 정한다. 이 슬롯이 주는 것은
        **저장값 그대로의 엔티티 목록**이고 표시 판정이 없다.
        """
        stores = StoreRow.__table__
        criteria = []
        if status is not UNSET:
            # 저장 컬럼은 문자열이다 — enum 을 그대로 바인딩하면 `StoreStatus` 가 str
            # 파생이라 통과하지만, 값이 아니라 멤버를 넣는 자리를 남기지 않는다.
            criteria.append(stores.c.status == status.value)
        if bucket is not UNSET:
            # `hashtext` 는 int4 라 -2^31 이 나오면 int4 `abs` 가 넘친다. bigint 로 올린 뒤에 접는다.
            share = func.abs(func.hashtext(cast(stores.c.id, Text)).cast(BigInteger)) % bucket.buckets
            criteria.append(share == bucket.k)
        with read_tx(self.session_factory) as session:
            rows = (
                session.execute(select(stores).where(*criteria).order_by(stores.c.created_at))
                .mappings()
                .all()
            )
        return [self._store(row) for row in rows]

    # ------------------------------------------------------------------ #
    # U                                                                    #
    # ------------------------------------------------------------------ #

    def update(self, store_id: UUID, mutate: Callable[[Store], None]) -> Store:
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            # (1) 대상 행을 잠근다. **경계 술어가 없다** — 매장 자신은 매장 경계에
            #     매달리지 않는다(03 규칙 4). 다른 도메인의 U 에서 `store_id` 가 락
            #     술어에 함께 걸리는 자리가 여기서는 `id` 하나로 접힌다.
            #     이 락이 stores 행에 대한 동시 쓰기(dev 시드 upsert 등)와 직렬화된다 —
            #     아래 (4)가 통짜 UPDATE 라 락 없이는 그 쓰기가 조용히 되감긴다.
            #     NOTE 작업서 완료의 ONBOARDING→ACTIVE 승격도 **이 슬롯을 탄다.**
            #     `stores.status` 를 쓰는 문장은 이것 하나이고, 그래서 승격과 설정
            #     저장이 서로 다른 문장이 아니라 같은 문장을 두 번 부르는 모양이 된다.
            locked = (
                session.execute(select(stores).where(stores.c.id == store_id).with_for_update())
                .mappings()
                .one_or_none()
            )
            if locked is None:
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)

            # (2) 잠근 행 → 엔티티 복원. **저장값 그대로, 엄격하게**(`_store` 참조).
            #     깨진 `schedule` JSONB 는 여기서 예외로 올라간다 — 빈 값으로 강하하면
            #     아래 (4)가 그 빈 값을 저장해 제어 스케줄이 사라진다.
            entity = self._store(locked)
            # (3) 호출자가 준 콜백(= 엔티티 메서드). 예외를 내면 아래 UPDATE 는
            #     발행되지 않고 write_tx 가 커밋 없이 끝나 롤백된다.
            mutate(entity)

            # (4) 통짜 UPDATE. **식별자를 뺀 저장 컬럼 전부**를 적는다(개수를 여기 적지
            #     않는다 — 마이그레이션이 컬럼을 더하면 산문이 먼저 낡는다).
            #     여기서 빠진 컬럼은 지워지는 게 아니라 **갱신이 조용히 유실**된다.
            #     세 집합(테이블 컬럼 · 엔티티 필드 · 아래 `.values()` 키)이 어긋나는
            #     순간은 tests/unit/test_orm_conventions.py 의 드리프트 래칫이 잡는다
            #     (`test_whole_row_update_names_every_column_but_the_identifier`).
            #
            #     NOTE `updated_at` 만 엔티티 값이 아니라 **DB 시계**(`func.now()`)다.
            #     엔티티의 `change_*` 가 세운 `updated_at` 은 그래서 저장되지 않는다 —
            #     `PostgresHubRepository.update` 와 같은 모양이다. 이 슬롯을 타는 쓰기는
            #     승격까지 포함해 전부 `stores.updated_at` 을 움직인다.
            #     대가: mutate 가 아무것도 안 바꿔도 `updated_at` 이 움직인다. 그래서
            #     이 슬롯을 부르는 쪽이 "바꿀 것이 있을 때만 부른다" 를 지켜야 한다 —
            #     영업시간·스케줄 저장은 PUT semantics 라 "무변경 PATCH" 라는 상태
            #     자체가 없고, 작업서 완료의 매장 승격은 `find` 로 대상인지 먼저 보고
            #     아닐 때 이 슬롯을 아예 안 부른다(`CompleteWorkOrderUsecase`).
            #     `created_at` 은 (2)에서 복원한 저장값을 그대로 되쓴다 — 값이 안 바뀐다.
            row = (
                session.execute(
                    update(stores)
                    .where(stores.c.id == store_id)
                    .values(
                        name=entity.name,
                        address=entity.address,
                        region=entity.region,
                        store_type=entity.store_type,
                        status=entity.status.value,
                        floor_area_m2=entity.floor_area_m2,
                        aircon_count=entity.aircon_count,
                        business_hours=self._business_hours_json(entity),
                        schedule=self._schedule_json(entity),
                        last_occupied=entity.last_occupied,
                        created_at=entity.created_at,
                        updated_at=func.now(),
                    )
                    .returning(*stores.c)
                )
                .mappings()
                .first()
            )
            # (4-1) 오늘은 도달 불가다 — (1)의 락 술어와 (4)의 UPDATE 술어가 `id` 로
            #     같아서 잠긴 행은 반드시 갱신된다. 그래도 막는 이유는 (5)의
            #     `_store(None)` 이 TypeError 로 터져 타입 있는 404 가 무번역 500 으로
            #     열화하는 것을 원치 않기 때문이다(Hub 선례).
            if row is None:
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)
        # (5) 갱신된 행으로 재구성해 반환. 저장값 그대로다.
        return self._store(row)
