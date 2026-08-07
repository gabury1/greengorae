"""ControlPolicyRepository 포트의 Postgres 구현 어댑터.

매장 대표 제어정책 한 행의 목표 온도범위를 갱신하고 반영값을 되읽는다. 업무 판정은 여기
없다 — 값 검증은 usecase 가 `TemperatureRange` 로 이미 걸었고, 이 파일이 지는 것은
`ControlPolicyRow` 매핑과 경계 타입 사이의 왕복뿐이다.
"""

from __future__ import annotations

import logging
import math
from datetime import datetime
from typing import Optional
from uuid import UUID

from sqlalchemy import func, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.adapters.outbound.persistence.orm.control import ControlPolicyRow
from app.core.adapters.outbound.persistence.support.row_converters import _float_or_none
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import TemperatureRange
from app.core.ports.repositories.control_policy_repository import ControlPolicyRepository

_logger = logging.getLogger(__name__)


class PostgresControlPolicyRepository(ControlPolicyRepository):
    """엔진 대신 container 소유의 단일 `sessionmaker`를 주입받는다(store 저장소와 동형).

    메서드 하나 = `Session` 하나. 원자 `retune` 하나뿐이라 전부 쓰기이고
    `write_tx()`로 연다.

    **매장 대표 정책 슬라이스(`store_id` + `aircon_id IS NULL` + `status='ACTIVE'`)만
    만진다.** 같은 슬라이스의 생성은 `postgres_store_repository.create`(매장 생성의
    곁다리 쓰기), 조회는 `postgres_store_queries.get_settings` 다. 이 셋이 갈린 근거는
    각 포트 docstring 에 있다 — 여기서 다시 세지 않는다.
    """

    def __init__(self, session_factory: sessionmaker[Session]):
        self.session_factory = session_factory

    def retune(
        self,
        *,
        store_id: UUID,
        min_temp: float,
        max_temp: float,
        now: datetime,
    ) -> Optional[TemperatureRange]:
        """매장 대표 제어정책의 목표 온도범위를 재조정하고 반영된 값을 반환한다."""
        # default_target_temp의 greatest(min, least(default, max)) 클램프는 업무 규칙
        # ("목표 온도는 항상 새 범위 안에 있어야 한다")이지만 SQL 밖으로 빼지 않는다 —
        # 클램프가 현재 저장된 default_target_temp를 입력으로 쓰는데, 그 값을 먼저
        # SELECT한 뒤 Python에서 계산해 다시 UPDATE하면 두 스텝 사이에 동시 갱신이
        # 끼어들 수 있다(행 잠금 없이 read-then-write). 한 UPDATE 문 안에서 DB가 현재
        # 값을 읽고 계산하고 쓰는 걸 한 번에 하면 그 경쟁이 없다.
        # (포트 docstring 이 `ControlPolicy` 엔티티를 안 세우는 근거로 이 문단을 든다.)
        #
        # 대상 술어 셋이 UPDATE 의 WHERE 안에 있다는 것이 이 원자의 두 번째 축이다.
        # 술어가 문장 밖으로 나가면(먼저 SELECT 해서 id 를 찾고 그 id 로 UPDATE) 그 사이에
        # 정책이 비활성화돼도 죽은 행에 쓰고 200 을 준다.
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
                        min_target_temp=min_temp,
                        max_target_temp=max_temp,
                        default_target_temp=func.greatest(
                            min_temp, func.least(control_policies.c.default_target_temp, max_temp)
                        ),
                        # 앱 시계다 — 한 컬럼에 두 시계가 섞이는 비대칭(dev 시드는 같은
                        # 칸을 func.now() 로 찍는다)과 감수 근거는 포트 docstring 의 NOTE.
                        updated_at=now,
                    )
                    .returning(control_policies.c.min_target_temp, control_policies.c.max_target_temp)
                )
                .mappings()
                .first()
            )

        if row is None:
            return None

        # RETURNING으로 되읽은 DB 값 반환도 읽기 경로다. 입력값은 usecase에서
        # 이미 TemperatureRange()로 검증됐으므로 여기선 저장값을 validator로
        # 다시 안 터뜨리고 그대로 보존한다. finite 값은 model_construct로 보존하고,
        # 비유한 값(방어)만 None으로 차단한다.
        return self._temperature_range_or_none(
            row["min_target_temp"],
            row["max_target_temp"],
            context="retune",
        )

    @staticmethod
    def _temperature_range_or_none(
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

        NOTE **같은 헬퍼가 `postgres_store_queries` 에도 한 벌 더 있다.** 공유하지
        않는다 — import-linter 독립성 계약이 파일 단위라 두 저장소가 서로를 import 할 수
        없다. 두 벌인 사실을 숨기지 않는다: 한쪽만 고치면 읽기와 쓰기의 방어가 갈린다.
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
