"""application · Usecase — 사장님이 보낸 영업시간을 검증해 매장에 저장한다.

형식·무결성을 재고 통과분만 정본 U 슬롯으로 쓴다.

- 밟는 순서: 정규화·검증 → U 슬롯으로 저장(콜백 `Store.change_business_hours`) →
  부재 코드 되번역 → 감사 로그 → Result 조립
- 규칙을 맡기는 도메인 서비스: 없다. 검증이 여기 있는 것은 `stores.business_hours` 가
  스키마 없는 JSONB 라 값 규칙을 질 값객체가 없기 때문이다(아래 FIXME 가 그 뿌리다)
- 트랜잭션 경계: U 슬롯 안이다 — 이 유즈케이스가 따로 열지 않는다
- 부작용: `stores.business_hours` 를 쓴다. 되돌릴 수 없다
- NOTE 부재 코드를 되번역한다. U 슬롯은 `STORE_NOT_FOUND` 를 올리는데 이 채널의 wire
  계약은 `MOBILE_SETTINGS_NOT_FOUND` 다 — 걷으면 응답 코드가 조용히 바뀐다.
"""

import logging
import re
from datetime import date, datetime
from typing import Any, Callable

from pydantic import BaseModel
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode, StoreErrorCode
from app.core.application.store.settings.result.business_hours_result import BusinessHoursResult
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIME_PATTERN = re.compile(r"^(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})$")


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

    # TODO(영업시간 스펙) `weekly: Any` · `overrides: list[Any]` 는 타입이 아니다.
    #   `_model_to_dict` 가 pydantic 모델과 dict 를 둘 다 받게 짜여 있어 채널 DTO 가 그대로
    #   여기까지 통과한다 — 시그니처만 보고는 무엇을 받는지 알 수 없다(Usecase.md §2).
    #   같은 뿌리에서 나온 문제가 하나 더 있다: 아래 `_normalize_weekly` 부터
    #   `_raise_invalid` 까지 사설 함수가 여섯 겹이다(공통 규칙 "함수는 한 겹까지만 판다").
    #   시간 문자열 파싱을 값객체로 빼면 **둘이 함께 풀린다.**
    #   따로 고치면 같은 파일을 두 번 뜯으므로, 영업시간 스펙을 바꿀 때 한 판으로 민다.
    #   (부품 규약 감사 2026-08-08 의 H1·M11)
    def execute(
        self, *, session: MobileSession, weekly: Any, overrides: list[Any]
    ) -> BusinessHoursUpdateResult:
        """영업시간을 검증해 저장하고, 저장된 결과를 응답 본문 모양으로 돌려준다.

        1. 요일 집합·시간 형식·`open < close`·override 날짜 중복을 검증한다.
        2. 정본 U 슬롯으로 저장한다 — 콜백이 `Store.change_business_hours`.
           **되돌릴 수 없는 지점이다.**
        3. 부재 코드를 이 채널의 것으로 되번역한다(아래 NOTE).
        4. 감사 로그를 남긴다.
        5. `BusinessHoursResult` 로 옮겨 담는다.

        Args:
            session: 어느 매장 설정인지를 정한다.
            weekly: 7요일 키를 가진 dict 또는 대응하는 pydantic 모델. 키가 모자라거나
                남으면 거절한다.
            overrides: 날짜별 예외 목록. 원소 각각이 dict 또는 모델이다.
        Returns:
            저장된 영업시간과 반영 시점 안내 문구.
        Raises:
            AppException: 형식·무결성 위반이면 `MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS`.
                매장이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
        """
        # 1 형식·무결성을 여기서 전부 건다 — 통과 못 하면 저장까지 가지 않는다.
        normalized = {
            "weekly": self._normalize_weekly(weekly),
            "overrides": self._normalize_overrides(overrides),
        }

        now = self.clock()

        # 2 정본 U 슬롯으로 저장한다. **되돌릴 수 없는 지점이다.** 세션의 `store_id` 가
        #   `str` 이라 여기서 한 번 접는다(사용자 입력이 아니라 DB uuid 를 문자열로 만든
        #   값이라 새 실패 경로가 아니다).
        try:
            updated = self.store_repository.update(
                UUID(session.store_id),
                lambda store: store.change_business_hours(normalized, now=now),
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
            business_hours=BusinessHoursResult.of_stored_dict(updated.business_hours or {}),
        )

    def _normalize_weekly(self, weekly: Any) -> dict:
        """7요일 키를 강제하고 각 요일을 정규화한다 — 키가 모자라거나 남으면 거절한다."""
        weekly_data = self._model_to_dict(weekly)

        # 7요일 전부가 정확히 있어야 함 — 누락/오타/추가 키는 곧바로 무효 처리
        if set(weekly_data.keys()) != set(WEEKDAYS):
            self._raise_invalid()

        return {day: self._normalize_day(weekly_data[day]) for day in WEEKDAYS}

    def _normalize_overrides(self, overrides: list[Any]) -> list[dict]:
        """날짜별 예외를 정규화하고 날짜순으로 세운다 — 같은 날짜가 둘이면 거절한다."""
        normalized = []
        seen_dates = set()
        for override in overrides:
            override_data = self._model_to_dict(override)
            override_date = override_data.get("date")
            # date 객체/문자열 무엇이 와도 동일 키로 통일해 중복 판정과 저장 포맷을 일치시킴
            date_key = override_date.isoformat() if isinstance(override_date, date) else str(override_date)
            if date_key in seen_dates:
                self._raise_invalid()
            seen_dates.add(date_key)

            closed = override_data.get("closed")
            # 휴무(closed=True)면 영업시간이 있으면 안 됨 — open/close 동시 지정은 모순이라 무효
            if closed is True:
                if override_data.get("open") is not None or override_data.get("close") is not None:
                    self._raise_invalid()
                item = {"date": date_key, "closed": True}
                if override_data.get("reason") is not None:
                    item["reason"] = override_data["reason"]
            else:
                day = self._normalize_day(
                    {"open": override_data.get("open"), "close": override_data.get("close")}
                )
                item = {"date": date_key, **day}
                # closed가 명시된 경우(False 등)만 보존 — None이면 굳이 키를 남기지 않음
                if closed is not None:
                    item["closed"] = closed
                if override_data.get("reason") is not None:
                    item["reason"] = override_data["reason"]
            normalized.append(item)

        # 저장 결과는 항상 날짜 오름차순 — 클라이언트 입력 순서에 의존하지 않게 정렬
        return sorted(normalized, key=lambda item: item["date"])

    def _normalize_day(self, day: Any) -> dict | None:
        """한 요일을 정규화한다 — `None` 은 그날 휴무라는 뜻이라 그대로 통과시킨다."""
        if day is None:
            return None

        day_data = self._model_to_dict(day)
        open_time = day_data.get("open")
        close_time = day_data.get("close")
        # 둘 다 비면 "해당 요일 미영업"으로 간주(None), 한쪽만 있으면 불완전 → 무효
        if open_time is None and close_time is None:
            return None
        if open_time is None or close_time is None:
            self._raise_invalid()

        open_minutes = self._parse_open_time(open_time)
        close_minutes = self._parse_close_time(close_time)
        # 여는 시각이 닫는 시각 이상이면 논리 오류(자정 넘김은 close의 24:00으로만 표현)
        if open_minutes >= close_minutes:
            self._raise_invalid()
        return {"open": open_time, "close": close_time}

    def _parse_open_time(self, value: str) -> int:
        """여는 시각을 판다 — `24:00` 을 막는다(그 시각에 여는 영업은 없다)."""
        # open은 24:00 불가 — 영업 시작이 하루 끝일 수는 없음
        minutes = self._parse_time(value, allow_24=False)
        return minutes

    def _parse_close_time(self, value: str) -> int:
        """닫는 시각을 판다 — `24:00`(자정 마감)을 허용한다는 점만 여는 쪽과 다르다."""
        # close는 24:00(자정) 허용 — 마감을 하루의 끝으로 표현하기 위함
        return self._parse_time(value, allow_24=True)

    def _parse_time(self, value: str, *, allow_24: bool) -> int:
        """`HH:MM` 을 분으로 판다 — 여닫이 두 자리가 같은 규칙을 쓰도록 갈라 뒀다."""
        match = TIME_PATTERN.match(value)
        if match is None:
            self._raise_invalid()
        hour = int(match.group("hour"))
        minute = int(match.group("minute"))
        if minute > 59:
            self._raise_invalid()

        # 24:00만 특례 통과(닫는 시각 한정), 24:30 등은 무효
        if hour == 24:
            if not allow_24 or minute != 0:
                self._raise_invalid()
            return 24 * 60
        if hour > 23:
            self._raise_invalid()
        return hour * 60 + minute

    def _model_to_dict(self, value: Any) -> dict:
        """pydantic 모델과 순수 dict 를 함께 받는다 — 채널 스키마에 묶이지 않으려고."""
        # pydantic 모델(model_dump)과 순수 dict를 모두 받아들여 어댑터 스키마에 결합하지 않음
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return dict(value)

    def _raise_invalid(self) -> None:
        """형식·무결성 위반을 한 코드로 던진다 — 검증 여덟 자리가 같은 코드를 내야 한다."""
        raise AppException(MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS)
