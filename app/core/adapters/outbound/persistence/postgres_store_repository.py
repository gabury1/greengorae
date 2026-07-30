"""StoreRepository 포트의 Postgres 구현 어댑터."""

from __future__ import annotations

import json
import logging
import math
from typing import Optional
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy import (
    and_,
    func,
    literal,
    select,
    update,
)
from sqlalchemy.orm import Session, sessionmaker
from uuid6 import uuid7

from app.core.adapters.outbound.persistence.orm.control import ControlPolicyRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.row_converters import _float_or_none
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import TemperatureRange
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
from app.core.domain.models.store.values.schedule import StoreSchedule
from app.core.ports.contracts.store import StoreSettingsView
from app.core.ports.repositories.store_repository import StoreRepository

_logger = logging.getLogger(__name__)


class PostgresStoreRepository(StoreRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(device 저장소와 동형).

    메서드 하나 = `Session` 하나(open → commit/rollback → close). 쓰기 메서드는
    `write_tx()`(persistence/write_tx.py)로 열어 정상 종료 시 커밋하고, 읽기
    메서드는 `session_factory()`를 직접 열어 커밋 없이 `with` 종료 시
    Session.close()의 암묵적 rollback으로 닫힌다.

    조회(투영·집계) 계약은 여기 없다 — `postgres_store_queries.PostgresStoreQueries`가
    가진다. import-linter 독립성 계약이 파일 단위라 두 구현은 서로 import 하지 않는다.
    오프라인 임계·중지 창 같은 주입 설정도 그쪽으로 함께 갔다(여기선 쓰는 곳이 0이다).
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def store_exists(self, store_id: UUID) -> bool:
        # 엔티티 컬럼 대신 literal(1)을 select — 존재 판정에 행 내용이 필요 없다.
        stores = StoreRow.__table__
        with self.session_factory() as session:
            row = session.execute(
                select(literal(1)).select_from(stores).where(stores.c.id == store_id).limit(1)
            ).first()
        return row is not None

    def create_store(self, name: str, store_type: str, address: str) -> str:
        """매장 행과 기본 제어정책을 한 트랜잭션으로 생성하고 새 store_id를 반환한다."""
        store_id = str(uuid7())
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        with write_tx(self.session_factory) as session:
            session.execute(
                stores.insert().values(
                    id=store_id,
                    name=name,
                    address=address,
                    region="",
                    store_type=store_type,
                )
            )
            # 분류(M-2, store 저장소 잔여 정리): 아래는 control_policies write지만 이관하지
            # 않는다 — 매장 행과 기본 정책 행을 단일 트랜잭션으로 함께 써야 한다는 게 위
            # docstring의 계약이다. 별도 저장소로 쪼개면 두 커밋이 갈려 원자성이 깨진다.
            # M-3(delete_aircon의 control_policies FK 정리, git 4cf8284)과 같은 판단 기준 —
            # 받을 저장소가 있어도 트랜잭션 경계가 우선한다.
            # 회수(D-store): "무엇을 기본값으로 삼는가"는 업무 규칙이라 값의 정본은
            # domain/models/control/values/default_control_policy.py가 쥔다. 이 쓰기가
            # 원자적이어야 한다는 이유만으로 리포지토리가 남아 값을 참조·삽입한다.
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
        return store_id

    def get_store_settings(self, store_id: str) -> Optional[StoreSettingsView]:
        """매장의 모바일 설정(온도범위·영업시간)을 조회한다(없으면 None)."""
        # 분류(M-2): control_policies 읽기 — store_id·aircon_id IS NULL(매장 대표 정책)
        # 슬라이스만 본다. 프로덕션 경로에서 이 슬라이스를 쓰는 것은 store뿐이다
        # (create_store가 생성하고 update_store_temperature_range가 갱신한다) —
        # 남의 몫이 아니라 매장 설정 자체다.
        # ※ dev_seed.py 도 같은 슬라이스를 upsert 하지만 그 파일은 첫 줄부터
        #   「DEVELOPMENT TEST ONLY · 프로덕션 배포 전 제거 대상」이라 셈에서 뺀다.
        stores = StoreRow.__table__
        control_policies = ControlPolicyRow.__table__
        with self.session_factory() as session:
            row = (
                session.execute(
                    select(
                        stores.c.business_hours,
                        control_policies.c.min_target_temp,
                        control_policies.c.max_target_temp,
                    )
                    .select_from(
                        stores.outerjoin(
                            control_policies,
                            and_(
                                control_policies.c.store_id == stores.c.id,
                                control_policies.c.aircon_id.is_(None),
                                control_policies.c.status == "ACTIVE",
                            ),
                        )
                    )
                    .where(stores.c.id == store_id)
                    .limit(1)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # 읽기 경로는 저장된 값을 그대로 보존한다(strict write / lenient read).
        # control_policies엔 16~30 CHECK가 없어 범위 밖 legacy 값이 있을 수 있고,
        # TemperatureRange() 검증으로 감싸면 조회가 500난다. 헬퍼가 finite 값은
        # model_construct로 validator를 우회해 보존하고, 비유한(NaN/inf) 쓰레기만
        # None으로 차단한다. 입력 검증은 write 경로가 계속 강제한다.
        temperature_range = self._mobile_temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="get_store_settings",
        )

        # StoreSettingsView()는 중첩된 temperature_range를 재검증하므로(model_construct로 만든
        # 인스턴스도 부모 생성 시 다시 validator를 탄다) 부모도 model_construct로 조립해
        # 저장값을 보존한다.
        return StoreSettingsView.model_construct(
            temperature_range=temperature_range,
            business_hours=row["business_hours"],
        )

    def update_store_temperature_range(
        self,
        store_id: str,
        min_c: float,
        max_c: float,
    ) -> Optional[TemperatureRange]:
        """매장 대표 제어정책의 목표 온도범위를 갱신하고 반영된 값을 반환한다(대상 없으면 None)."""
        # 분류(M-2, 판단 갈림): control_policies UPDATE다. TemperatureRange 값객체 자체는
        # app/core/domain/models/control/values/temperature_range.py에 "control 도메인"
        # 값객체로 선언돼 있어 표면만 보면 (가) 남의 몫으로 보인다. 그런데 여기서 갱신하는
        # 행은 store_id·aircon_id IS NULL인 "매장 대표 정책" 하나뿐이고(제약
        # uq_control_policies_active_store_default), 그 행의 생성(create_store)·조회
        # (get_store_settings)를 이미 이 파일이 쥐고 있다 — 쓰기만 떼어 새 저장소로
        # 옮기면 같은 한 행의 CRUD가 두 저장소로 갈린다. 받을 저장소도 없다(자동제어
        # 관련 control 저장소는 작업 R·L에서 대부분 철거돼, 프로덕션에서 이 슬라이스를
        # 읽고 쓰는 것이 store뿐이다 — dev_seed.py 의 upsert 는 dev 전용이라 뺀다).
        # 그래서 옮기지 않았다.
        #
        # 잔류(원자성, D-store): default_target_temp의 greatest(min, least(default, max))
        # 클램프는 업무 규칙("목표 온도는 항상 새 범위 안에 있어야 한다")이지만 SQL 밖으로
        # 빼지 않는다 — 클램프가 현재 저장된 default_target_temp를 입력으로 쓰는데, 그
        # 값을 먼저 SELECT한 뒤 Python에서 계산해 다시 UPDATE하면 두 스텝 사이에 동시
        # 갱신이 끼어들 수 있다(행 잠금 없이 read-then-write). 한 UPDATE 문 안에서
        # DB가 현재 값을 읽고 계산하고 쓰는 걸 한 번에 하면 그 경쟁이 없다.
        control_policies = ControlPolicyRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(control_policies)
                    .where(
                        control_policies.c.store_id == store_id,
                        control_policies.c.aircon_id.is_(None),
                        control_policies.c.status == "ACTIVE",
                    )
                    .values(
                        min_target_temp=min_c,
                        max_target_temp=max_c,
                        default_target_temp=func.greatest(
                            min_c, func.least(control_policies.c.default_target_temp, max_c)
                        ),
                        updated_at=func.now(),
                    )
                    .returning(control_policies.c.min_target_temp, control_policies.c.max_target_temp)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # RETURNING으로 되읽은 DB 값 반환도 읽기 경로다. 입력값은 usecase(:19)에서
        # 이미 TemperatureRange()로 검증됐으므로 여기선 저장값을 validator로
        # 다시 안 터뜨리고 그대로 보존한다. finite 값은 model_construct로 보존하고,
        # 비유한 값(방어)만 None으로 차단한다.
        return self._mobile_temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="update_store_temperature_range",
        )

    def update_store_business_hours(
        self,
        store_id: str,
        business_hours: dict,
    ) -> Optional[dict]:
        """매장 영업시간(JSONB)을 교체하고 저장된 값을 반환한다(대상 없으면 None)."""
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(stores)
                    .where(stores.c.id == store_id)
                    .values(business_hours=business_hours, updated_at=func.now())
                    .returning(stores.c.business_hours)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None
        return row["business_hours"] or self._empty_business_hours()

    def get_store_schedule(self, store_id: str) -> Optional[StoreSchedule]:
        """stores.schedule JSONB 조회 → StoreSchedule 반환.
        매장 없음 → None. 깨진 JSONB → ValidationError 잡아 StoreSchedule() 강하 + 에러 로그.
        """
        # 판정(D-store, 파싱 실패 삼킴): 의도된 관용(strict write / lenient read, 파일 내
        # get_store_settings·_mobile_temperature_range_or_none과 같은 원칙)이다 — 사고가
        # 아니다. 쓰기(save_store_schedule)는 이미 검증된 StoreSchedule 도메인 객체만
        # 받으므로 정상 경로에서 깨진 JSONB가 새로 생기지 않는다. null·비dict·검증 실패는
        # 전부 레거시/외부 변조 방어용이라, 조회를 500으로 죽이는 대신 에러 로그를 남기고
        # 빈 StoreSchedule()로 내려간다 — 그대로 두고 이유만 밝힌다.
        stores = StoreRow.__table__
        with self.session_factory() as session:
            row = session.execute(select(stores.c.schedule).where(stores.c.id == store_id)).mappings().first()

        if row is None:
            return None

        raw = row["schedule"]
        if raw is None:
            _logger.error(
                "get_store_schedule: store %s schedule is null — safe fallback StoreSchedule()",
                store_id,
            )
            return StoreSchedule()

        try:
            data = raw if isinstance(raw, dict) else json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError(
                    f"get_store_schedule: schedule JSONB가 dict가 아님 (type={type(data).__name__})"
                )
            return StoreSchedule.model_validate(data)
        except Exception as exc:
            _logger.error(
                "get_store_schedule: store %s — 파싱 실패, safe fallback StoreSchedule(). err=%s",
                store_id,
                exc,
            )
            return StoreSchedule()

    def save_store_schedule(
        self,
        store_id: str,
        schedule: StoreSchedule,
    ) -> Optional[StoreSchedule]:
        """stores.schedule 전체 교체. 매장 없으면 None 반환."""
        # FIXME(정본 통일): 제어가 읽는 영업시간 정본이 이 컬럼인데, 여기로 쓰는 경로가
        #   PUT /dashboard/stores/{id}/schedule 하나뿐이고 그건 플랫폼 관리자 전용이다
        #   (dashboard_router.save_store_schedule — Security(get_dashboard_admin_session)).
        #   사장님이 모바일에서 바꾼 영업시간은 stores.business_hours에 따로 쌓이고
        #   (UpdateStoreBusinessHoursUsecase), 그걸 이 컬럼으로 옮겨오는 코드는 0건이다.
        #   그래서 (1) 사장님은 제어용 영업시간을 바꿀 수단이 없고, (2) create_store가
        #   schedule을 안 넣어 대부분의 매장이 server_default(operating.hours: [] =
        #   영업 구간 0개)로 만들어진 뒤 아무도 이 함수를 부르지 않아 그대로 남는다.
        #   지금 조용한 이유 — 자동제어 루프가 코드에서 삭제돼(TG-222, app/main.py) 이 값을
        #   주기적으로 읽는 쪽이 없다. 남은 유일한 독자는 관리자 전용 setpoint 오버라이드
        #   생성 가드뿐이다(ManageOverrideUsecase.create → resolve_schedule_state, hours가
        #   비면 occupied=False라 422 OVERRIDE_OUTSIDE_BUSINESS_HOURS로 막힌다).
        #   상세: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
        #   (§14 비범위 — 별도 PR)
        #
        #   UPDATE(작업 R, 2026-07-27): 위 문단이 말하던 "남은 유일한 독자"도 없어졌다.
        #   ManageOverrideUsecase가 「사용처 0 경로 정리」로 철거되며 OVERRIDE_OUTSIDE_
        #   BUSINESS_HOURS 에러코드도 raiser 0건이라 함께 삭제했다(dashboard_error_code.py).
        #   실측: resolve_schedule_state·compute_setpoint_until의 프로덕션 호출자는 이제
        #   0건 — 호출하는 코드가 남은 곳은 domain/services/__init__.py의 re-export와
        #   tests/unit/test_store_schedule.py다(그 밖엔 store/values/schedule.py의
        #   소비처 주석이 이름만 언급한다). 즉 이 컬럼은 지금 어떤 프로덕션 경로도
        #   읽지 않는다. 원문은 삭제 당시의 판단 근거로 남겨둔다(지우지 않는다).
        schedule_dict = json.loads(schedule.model_dump_json())
        stores = StoreRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    update(stores)
                    .where(stores.c.id == store_id)
                    .values(schedule=schedule_dict, updated_at=func.now())
                    .returning(stores.c.schedule)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        raw = row["schedule"]
        data = raw if isinstance(raw, dict) else json.loads(raw)
        try:
            return StoreSchedule.model_validate(data)
        except ValidationError as exc:
            # 판정(D-store, 파싱 실패 삼킴): 쓰기 자체는 이미 성공했다(위 UPDATE·commit).
            # 이 실패는 "RETURNING으로 되읽은 값을 재검증"하는 방어적 이중 확인 단계일
            # 뿐이라, 실패해도 쓰기를 롤백하거나 예외를 전파하지 않는다 — 이미 검증을
            # 통과해 들어온 입력 schedule(파라미터) 객체를 그대로 돌려주는 게 안전하고
            # 정확하다(그 값이 곧 방금 직렬화해 저장한 값이다). get_store_schedule과 같은
            # strict write / lenient read 원칙의 쓰기측 대응 — 사고가 아니라 의도다.
            _logger.error(
                "save_store_schedule: post-write validate failed for store %s: %s",
                store_id,
                exc,
            )
            return schedule

    @staticmethod
    def _empty_business_hours() -> dict:
        return {
            "weekly": {
                "mon": None,
                "tue": None,
                "wed": None,
                "thu": None,
                "fri": None,
                "sat": None,
                "sun": None,
            },
            "overrides": [],
        }

    @staticmethod
    def _mobile_temperature_range_or_none(
        min_raw: object,
        max_raw: object,
        *,
        context: str,
    ) -> Optional[TemperatureRange]:
        """DB 저장 온도값을 읽기 경로용 TemperatureRange로 변환.

        strict write / lenient read 원칙: finite 값은 범위 밖(legacy 10·40 등)이라도
        model_construct로 validator를 우회해 저장값을 왜곡 없이 그대로 보존한다.

        단, 비유한(NaN·inf·-inf) 값은 DB CHECK(min ≤ default ≤ max 순서만 검사)를
        통과해 저장될 수 있는데, 보존해봤자 JSONResponse 직렬화에서
        `Out of range float values are not JSON compliant`로 500을 유발하는 쓰레기다.
        보존 의미가 없으므로 repo 경계에서 정책 없음(None)으로 차단하고 에러 로그를 남긴다.
        """
        min_c = _float_or_none(min_raw)
        max_c = _float_or_none(max_raw)
        if min_c is None or max_c is None:
            return None
        if not (math.isfinite(min_c) and math.isfinite(max_c)):
            _logger.error(
                "%s: 비유한 온도값 감지 (min_c=%r, max_c=%r) → 정책 없음(None) 취급",
                context,
                min_c,
                max_c,
            )
            return None
        return TemperatureRange.model_construct(min_c=min_c, max_c=max_c)
