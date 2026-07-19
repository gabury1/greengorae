#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/store]
# 왜 이 레이어인가: 모바일 영업시간 변경이라는 단일 유스케이스를 조율한다. 요청 페이로드를
#   정규화·검증한 뒤 SensorRepository 포트로 저장을 위임하고, 없으면 도메인 오류로 번역해 던지고
#   감사 로그를 남긴다. 직접 I/O(DB/HTTP)는 하지 않고 오로지 포트를 경유하며, 자신은 driving측과
#   저장소 포트 사이의 조정자 역할만 한다.
# 의존 규칙: application → ports·domain·common만 참조. adapters·fastapi·sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import는 app.common.error(공통), app.core.application.auth.current_session(같은 application),
#   app.core.ports.repository.SensorRepository(포트)뿐 — 어댑터/프레임워크/구체 저장소를 직접 참조하지 않고
#   저장은 line 27 self.repo(포트) 경유. 규칙 준수.
#   참고: 시간·요일 정규화/검증 규칙(_normalize_*, _parse_time 등)은 순수 로직이라 domain service로 추출
#   가능한 후보지만, 현재 어떤 인프라도 참조하지 않으므로 의존 방향 위반은 아님.
#═══════════════════════════════════════════════════════
"""모바일 앱에서 넘어온 영업시간(주간 스케줄 + 날짜별 override) 변경 유스케이스.

핵심 책임:
- 요청 페이로드를 dict로 정규화하고 형식/무결성(요일 집합·시간 형식·open<close·override 날짜 중복)을 검증
- 검증 통과분을 SensorRepository 포트에 위임해 매장별 영업시간을 갱신
- 갱신 대상이 없으면 MOBILE_SETTINGS_NOT_FOUND로 번역, 성공 시 audit 로그 기록

주요 협력자:
- 포트: SensorRepository.update_mobile_business_hours (실제 저장은 outbound 어댑터가 구현)
- 세션: CurrentSession (store_id·member_id 획득)
- 공통: AppException / MobileErrorCode (도메인/모바일 오류 코드로 실패 표현)
"""
import logging
import re
from datetime import date
from typing import Any

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.ports.repository import SensorRepository

logger = logging.getLogger(__name__)


WEEKDAYS = ("mon", "tue", "wed", "thu", "fri", "sat", "sun")
TIME_PATTERN = re.compile(r"^(?P<hour>[0-9]{2}):(?P<minute>[0-9]{2})$")


class UpdateMobileBusinessHoursUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, request) -> dict:
        normalized = {
            "weekly": self._normalize_weekly(request.weekly),
            "overrides": self._normalize_overrides(request.overrides),
        }

        updated_business_hours = self.repo.update_mobile_business_hours(
            store_id=session.store_id,
            business_hours=normalized,
        )
        # 갱신 결과 None = 해당 매장의 모바일 설정 레코드 자체가 없음 → 검증 실패가 아닌 not-found로 구분
        if updated_business_hours is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)
        logger.info(
            "모바일 영업시간 변경",
            extra={"_obs": {
                "event": "mobile_business_hours_updated",
                "log_group": "audit",
                "payload": {
                    "member_id": str(session.member_id),
                    "store_id": str(session.store_id),
                },
            }},
        )
        return updated_business_hours

    def _normalize_weekly(self, weekly: Any) -> dict:
        weekly_data = self._model_to_dict(weekly)
        # 7요일 전부가 정확히 있어야 함 — 누락/오타/추가 키는 곧바로 무효 처리
        if set(weekly_data.keys()) != set(WEEKDAYS):
            self._raise_invalid()

        return {
            day: self._normalize_day(weekly_data[day])
            for day in WEEKDAYS
        }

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
