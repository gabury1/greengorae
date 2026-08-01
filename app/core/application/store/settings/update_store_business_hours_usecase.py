"""모바일 앱에서 넘어온 영업시간(주간 스케줄 + 날짜별 override) 변경 유스케이스.

핵심 책임:
- 주간 스케줄·날짜별 override 입력을 dict로 정규화하고 형식/무결성(요일 집합·시간 형식·open<close·override 날짜 중복)을 검증
- 검증 통과분을 StoreRepository 포트에 위임해 매장별 영업시간을 갱신
- 갱신 대상이 없으면 MOBILE_SETTINGS_NOT_FOUND로 번역, 성공 시 audit 로그 기록

주요 협력자:
- 포트: StoreRepository.update (U 슬롯. 콜백은 `Store.change_business_hours`)
- 세션: MobileSession (store_id·member_id 획득)
- 공통: AppException / MobileErrorCode (도메인/모바일 오류 코드로 실패 표현)
"""

import logging
import re
from datetime import date, datetime
from typing import Any, Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode, StoreErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.ports.repositories.store_repository import StoreRepository

logger = logging.getLogger(__name__)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIME_PATTERN = re.compile(r"^(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})$")

# 저장값이 falsy(`{}`·null)일 때 응답으로 합성하는 빈 스켈레톤.
# 소비처(`mobile_router._business_hours_response`)가 요일 키 존재를 전제하고 읽기 때문에
# "DB에 있는 것"이 아니라 "**항상 같은 모양으로 정규화된 것**"을 돌려주는 계약이다.
# 전에는 이 합성이 저장소(`update_store_business_hours` 의 `or self._empty_business_hours()`)
# 에 있었다 — U 슬롯이 엔티티를 돌려주므로 표현 정규화는 여기가 자리다.
# ⚠️ 아래 `execute` 가 넣는 값은 `weekly` 7키 + `overrides` 를 항상 갖고 있어 falsy 가
#    될 수 없다. 그래도 지우지 않는다 — 이 경로 밖에서 들어간 `{}`·null 을 읽는 순간
#    응답이 KeyError 로 깨진다(그 방어가 원래 이 합성의 목적이다).
EMPTY_BUSINESS_HOURS: dict[str, Any] = {
    "weekly": {day: None for day in WEEKDAYS},
    "overrides": [],
}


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
class UpdateStoreBusinessHoursUsecase:
    def __init__(
        self,
        store_repository: StoreRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_repository = store_repository
        # clock 규약 §2. ⚠️ 이 시각은 **저장되지 않는다** — `Store.change_business_hours`
        # 가 엔티티의 `updated_at` 을 세우지만 U 슬롯의 통짜 UPDATE 는 그 컬럼만
        # `func.now()`(DB 시계)로 덮는다. 구 SQL 이 그랬고 이 슬롯화는 안 건드린다
        # (어댑터 `update` 의 (4) 주석 · `PostgresHubRepository.update` 선례).
        self.clock = clock

    def execute(self, session: MobileSession, weekly: Any, overrides: list[Any]) -> dict:
        """영업시간을 정규화·검증해 매장에 저장하고, 대상 없으면 도메인 에러로 승격한다.

        weekly는 7요일 키를 가진 dict 또는 대응하는 pydantic 모델.
        overrides는 반드시 list이고, 그 원소 각각이 dict 또는 pydantic 모델이다
        (dict를 overrides 자리에 통째로 넘기면 키 문자열을 순회해 깨진다).
        dict·모델 양쪽 수용은 `_model_to_dict`가 담당한다.

        미완: 유일한 호출자인 mobile_router는 request 대신 weekly/overrides를 넘기지만
        그 런타임 타입은 여전히 인바운드 DTO(WeeklyBusinessHoursRequest·
        BusinessHoursOverrideRequest)다. 어댑터 타입 탈피는 별도 항목으로 남아 있다.
        """
        normalized = {
            "weekly": self._normalize_weekly(weekly),
            "overrides": self._normalize_overrides(overrides),
        }

        now = self.clock()
        try:
            updated = self.store_repository.update(
                # 세션의 `store_id` 는 `str` 이다(`MobileSession` 의 TODO 참조). 포트는
                # UUID 로 통일했으므로 여기서 한 번 변환한다. **새 실패 경로가 아니다** —
                # 이 값은 사용자 입력이 아니라 `build_current_session` 이
                # `str(context.store.id)` 로 만든 것이고, 원본은 DB 의 uuid 컬럼이다.
                UUID(session.store_id),
                lambda store: store.change_business_hours(normalized, now=now),
            )
        except AppException as exc:
            # U 슬롯은 부재를 `STORE_NOT_FOUND` 로 올린다(정본 계약: `-> Store` 고정).
            # 이 채널의 wire 계약은 `MOBILE_SETTINGS_NOT_FOUND`(스냅샷
            # `tests/wire/__snapshots__/mobile_settings_not_found.json`)라 되번역한다 —
            # 리팩터가 에러 코드를 조용히 바꾸면 안 된다. 다른 코드는 그대로 통과시킨다.
            if exc.error_code is not StoreErrorCode.STORE_NOT_FOUND:
                raise
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND) from exc
        # 저장값이 falsy 여도 응답 모양은 고정이다 — 위 `EMPTY_BUSINESS_HOURS` 주석 참조.
        updated_business_hours = updated.business_hours or EMPTY_BUSINESS_HOURS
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
        return updated_business_hours

    def _normalize_weekly(self, weekly: Any) -> dict:
        weekly_data = self._model_to_dict(weekly)
        # 7요일 전부가 정확히 있어야 함 — 누락/오타/추가 키는 곧바로 무효 처리
        if set(weekly_data.keys()) != set(WEEKDAYS):
            self._raise_invalid()

        return {day: self._normalize_day(weekly_data[day]) for day in WEEKDAYS}

    def _normalize_overrides(self, overrides: list[Any]) -> list[dict]:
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
        # open은 24:00 불가 — 영업 시작이 하루 끝일 수는 없음
        minutes = self._parse_time(value, allow_24=False)
        return minutes

    def _parse_close_time(self, value: str) -> int:
        # close는 24:00(자정) 허용 — 마감을 하루의 끝으로 표현하기 위함
        return self._parse_time(value, allow_24=True)

    def _parse_time(self, value: str, *, allow_24: bool) -> int:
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
        # pydantic 모델(model_dump)과 순수 dict를 모두 받아들여 어댑터 스키마에 결합하지 않음
        if hasattr(value, "model_dump"):
            return value.model_dump()
        return dict(value)

    def _raise_invalid(self) -> None:
        raise AppException(MobileErrorCode.INVALID_MOBILE_BUSINESS_HOURS)
