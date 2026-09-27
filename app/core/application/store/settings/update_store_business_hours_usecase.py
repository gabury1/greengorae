"""application · Usecase — 사장님이 보낸 영업시간을 검증해 매장에 저장한다."""

import logging
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Any, Callable

from pydantic import BaseModel
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode, StoreErrorCode
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.store.values.business_hours import BusinessHours
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


# FIXME(정본 통일): 여기 저장한 영업시간은 제어에 닿지 않는다.
#   영업시간이 두 벌로 저장된다 — 이 경로가 쓰는 stores.business_hours(스키마 없는 JSONB)와,
#   제어가 읽는 stores.schedule.operating(OperatingSchedule). 둘을 잇는 코드는 0건이다.
#   결과: 사장님이 모바일에서 영업시간을 바꾸면 200을 받고 반영된 줄 알지만, 갱신되는 건
#   business_hours뿐이고 제어가 보는 값은 그대로다. 이 값을 되읽는 곳도 GET /mobile/settings
#   (get_store_settings) 하나뿐 — 사장님에게 되비추기만 하고 제어는 이 컬럼을 아예 안 읽는다.
#   반대편 정본(stores.schedule)은 PUT /dashboard/stores/{id}/schedule로만 쓸 수 있고 그건
#   플랫폼 관리자 전용이라, 사장님에게는 제어용 영업시간을 바꿀 수단 자체가 없다.
#   지금 사고로 안 보이는 이유 — 자동제어 루프가 코드에서 삭제돼(TG-222, app/main.py에
#   scheduler task 생성 경로가 아예 없음) 주기적 영업구간 판정이 일어나지 않는다.
#   제어 재작성이 루프를 되살리는 순간 발현된다: create_store가 schedule을 안 넣어 대부분의
#   매장이 server_default(operating.hours: [] = 영업 구간 0개)인 채라 "종일 영업 외"가 된다.
#   상세·결정 근거: docs/superpowers/specs/2026-07-11-rule-based-auto-control-design.md
#   (§14 비범위 — business_hours↔schedule 통합은 별도 PR)
class BusinessHoursUpdateResult(BaseModel):
    """application · Result — 영업시간 저장 결과.

    `UpdateStoreBusinessHoursUsecase` 의 반환이며 그대로 응답 본문이 된다. 저장된 값을
    되비추고, 이 변경이 언제 실제로 듣는지를 한 문장으로 함께 싣는다.
    """

    business_hours: BusinessHoursResult
    message: str = "다음 자동제어 판단부터 반영됩니다"
    # 즉시 반영이 아니라 다음 제어 tick 부터 적용됨을 사용자에게 명시(오해 방지).


class UpdateStoreBusinessHoursUsecase:
    """형식·무결성을 통과한 영업시간만 정본 U 슬롯에 저장한다."""

    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_repository = store_repository
        # clock 규약 §2. NOTE 이 시각은 **저장되지 않는다** — `Store.change_business_hours`
        # 가 엔티티의 `updated_at` 을 세우지만 U 슬롯의 통짜 UPDATE 는 그 컬럼만
        # `func.now()`(DB 시계)로 덮는다(어댑터 `update` 의 (4) 주석 ·
        # `PostgresHubRepository.update` 선례).
        self.clock = clock

    def execute(
        self,
        *,
        session: MobileSession,
        weekly: BaseModel | Mapping[str, Any],
        overrides: Sequence[BaseModel | Mapping[str, Any]],
    ) -> BusinessHoursUpdateResult:
        """영업시간을 검증해 저장하고, 저장된 결과를 응답 본문 모양으로 돌려준다.

        1. `BusinessHours` 값객체로 세운다 — 요일 집합·시간 형식·`open < close`·override
           날짜 중복·`closed` 모순을 그 값객체가 생성 시점에 건다.
        2. 정본 U 슬롯으로 저장한다 — 콜백이 `Store.change_business_hours`.
           **되돌릴 수 없는 지점이다.**
        3. 부재 코드를 이 채널의 것으로 되번역한다(아래 NOTE).
        4. 감사 로그를 남긴다.
        5. `BusinessHoursResult` 로 옮겨 담는다.

        Args:
            session: 어느 매장 설정인지를 정한다.
            weekly: 7요일 키를 가진 채널 DTO 또는 mapping. 키가 모자라거나 남으면 거절한다.
            overrides: 날짜별 예외 목록. 원소 각각이 채널 DTO 또는 mapping 이다.
        Returns:
            저장된 영업시간과 반영 시점 안내 문구.
        Raises:
            AppException: 형식·무결성 위반이면 `MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS`.
                매장이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
        """
        # 1 형식·무결성은 값객체가 건다 — 통과 못 하면 저장까지 가지 않는다. 거절 사유가
        #   무엇이든 이 채널의 wire 계약은 코드 하나다(pydantic 의 ValidationError 도
        #   ValueError 다).
        try:
            business_hours = BusinessHours.model_validate(
                {"weekly": self._plain(weekly), "overrides": [self._plain(o) for o in overrides]}
            )
        except ValueError as exc:
            raise AppException(MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS) from exc

        now = self.clock()

        # 2 정본 U 슬롯으로 저장한다. **되돌릴 수 없는 지점이다.** 세션의 `store_id` 가
        #   `str` 이라 여기서 한 번 접는다(사용자 입력이 아니라 DB uuid 를 문자열로 만든
        #   값이라 새 실패 경로가 아니다).
        try:
            updated = self.store_repository.update(
                UUID(session.store_id),
                lambda store: store.change_business_hours(business_hours, now=now),
            )

        # 3 U 슬롯은 부재를 `STORE_NOT_FOUND` 로 올리는데 이 채널의 wire 계약은
        #   `MOBILE_SETTINGS_NOT_FOUND` 다(스냅샷 `mobile_settings_not_found.json`).
        #   다른 코드는 그대로 통과시킨다.
        except AppException as exc:
            if exc.error_code is not StoreErrorCode.STORE_NOT_FOUND:
                raise
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND) from exc

        # 4 되돌릴 수 없는 변경이라 누가 바꿨는지 audit 그룹에 남긴다.
        logger.info(
            "모바일 영업시간 변경",
            extra={
                "_obs": {
                    "event": "mobile_business_hours_updated",
                    "log_group": "audit",
                    "payload": {
                        "member_id": str(session.member_id),
                        "store_id": str(session.store_id),
                    },
                }
            },
        )

        # 5 저장된 것을 조회와 같은 모양으로 되비춘다 — 두 경로가 갈리면 계약이 갈린다.
        return BusinessHoursUpdateResult(
            business_hours=BusinessHoursResult.of_stored_dict(
                updated.business_hours.model_dump() if updated.business_hours is not None else {}
            ),
        )

    @staticmethod
    def _plain(value: BaseModel | Mapping[str, Any]) -> Any:
        """채널 DTO 면 JSON 모양으로 덤프하고, mapping 이면 그대로 둔다.

        JSON 모양이어야 하는 이유는 날짜다 — DTO 의 `date` 는 `datetime.date` 인데 값객체는
        앱 표기 문자열(`YYYY-MM-DD`)을 받는다.
        """
        return value.model_dump(mode="json") if isinstance(value, BaseModel) else value
