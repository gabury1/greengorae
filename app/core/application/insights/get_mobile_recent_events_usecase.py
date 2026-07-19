#══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: application/insights]
# 왜 이 레이어인가: 모바일 "최근 이벤트" 피드 한 화면을 완성하는 유스케이스다.
#   SensorRepository 포트로 원천 이벤트를 가져와(직접 I/O 없음), 정렬·커서 페이지네이션·
#   화면용 dict 투영(projection)을 '조율'한다. 원천 데이터의 저장/조회 방식은 모르고
#   포트 계약에만 의존하므로 driving측과 도메인 사이의 조정자 역할이다.
# 의존 규칙: application → ports·domain·common 만. 어댑터/fastapi/sqlalchemy 직접 import 금지.
# 경계 점검: ✅ import가 domain(models.MobileRecentEventSource)·ports(SensorRepository)·
#   application(auth.CurrentSession)·common(error)로만 향한다. 구체 리포지토리 클래스나
#   DB/HTTP 인프라를 직접 참조하지 않고 SensorRepository 포트만 쓴다. 방향 위반 없음.
#═══════════════════════════════════════════════════════
"""모바일 앱 '최근 이벤트' 피드 유스케이스.

핵심 책임:
- SensorRepository 포트에서 매장(store_id)의 원천 이벤트 소스를 조회한다.
- 최신순 정렬 + 불투명 커서(base64 JSON) 기반 페이지네이션을 수행한다.
- 원천 소스(comfort_feedback / device_commands)를 사용자 표시용 dict로 투영한다.

주요 협력자:
- 포트: app.core.ports.repository.SensorRepository (원천 조회 계약)
- 도메인: app.core.domain.models.MobileRecentEventSource (투영 대상 값)
- application: auth.CurrentSession (요청자의 store_id 스코프)
- common: AppException / MobileErrorCode (커서 파싱 실패 표준 에러)
"""

import base64
import json
from datetime import datetime
from typing import Any

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.domain.models import MobileRecentEventSource
from app.core.ports.repository import SensorRepository


STATUS_LABELS = {
    "reflected": "요청 반영",
    "applied": "적용 완료",
}

MODE_LABELS = {
    "cool": "냉방",
    "heat": "난방",
    "dry": "제습",
    "fan": "송풍",
    "auto": "자동",
}

# 손님 쾌적도 피드백 종류별 고정 문구 테이블. 피드백은 "접수/반영" 사실만 전하므로
# 온도·모드 같은 동적 값 없이 정적 투영으로 충분하다.
FEEDBACK_PROJECTIONS = {
    "TOO_HOT": {
        "event_type": "comfort_feedback_reflected",
        "action": "더워요 요청 반영",
        "title": "더워요 요청이 반영됐습니다",
        "body": "더워요 요청이 시스템에 반영됐습니다.",
    },
    "TOO_COLD": {
        "event_type": "comfort_feedback_reflected",
        "action": "추워요 요청 반영",
        "title": "추워요 요청이 반영됐습니다",
        "body": "추워요 요청이 시스템에 반영됐습니다.",
    },
    "PAUSE_AUTOMATION": {
        "event_type": "automation_pause_reflected",
        "action": "자동제어 중지 요청 반영",
        "title": "자동제어 중지 요청이 반영됐습니다",
        "body": "자동제어 중지 요청이 시스템에 반영됐습니다.",
    },
}


class GetMobileRecentEventsUsecase:
    def __init__(self, repo: SensorRepository):
        self.repo = repo

    def execute(self, session: CurrentSession, limit: int, cursor: str | None):
        cursor_key = self._decode_cursor(cursor) if cursor else None
        # 스코프는 세션의 store_id로 한정 — 남의 매장 이벤트가 새지 않도록.
        sources = self.repo.list_mobile_recent_event_sources(session.store_id)
        sorted_sources = sorted(sources, key=self._sort_key)
        if cursor_key is not None:
            # 커서 이후분만 남긴다. _sort_key가 최신→과거 순이라 "> cursor_key"가 곧 "더 과거".
            sorted_sources = [source for source in sorted_sources if self._sort_key(source) > cursor_key]

        projected: list[tuple[MobileRecentEventSource, dict]] = []
        for source in sorted_sources:
            event = self._project(source)
            # 투영 불가한 소스(대상 아님)는 건너뛴다 — limit은 '표시 가능한' 항목 기준으로 세어야 함.
            if event is not None:
                projected.append((source, event))
            # limit+1개를 모으면 "다음 페이지 있음"을 판정할 수 있으므로 초과 즉시 중단.
            if len(projected) > limit:
                break

        page_entries = projected[:limit]
        page_items = [event for _, event in page_entries]
        next_cursor = None
        # limit을 넘겼다는 건 다음 페이지가 존재한다는 뜻 → 마지막 노출 항목을 커서로.
        if len(projected) > limit:
            next_source = page_entries[-1][0]
            next_cursor = self._encode_cursor(next_source)

        return {"items": page_items, "next_cursor": next_cursor}

    def _project(self, source: MobileRecentEventSource) -> dict | None:
        # 원천 종류에 따라 서로 다른 투영 규칙으로 분기. 미지원 종류는 None(=피드에서 제외).
        if source.source_type == "comfort_feedback":
            return self._project_feedback(source)
        if source.source_type == "device_commands":
            return self._project_device_command(source)
        return None

    def _project_feedback(self, source: MobileRecentEventSource) -> dict | None:
        projection = FEEDBACK_PROJECTIONS.get(source.feedback_type or "")
        # 테이블에 없는 피드백 타입은 표시 대상 아님.
        if projection is None:
            return None
        return self._event(
            source=source,
            event_type=projection["event_type"],
            action=projection["action"],
            status="reflected",
            title=projection["title"],
            body=projection["body"],
            location=None,
            details=[
                ("동작", projection["action"]),
                ("상태", STATUS_LABELS["reflected"]),
            ],
        )

    def _project_device_command(self, source: MobileRecentEventSource) -> dict | None:
        # 실제 에어컨에 IR이 나가 '수신확인(ACKED)'된 명령만 사용자에게 '적용됨'으로 보여준다.
        # 그 외(대기·실패·다른 명령종류)는 피드에 노출하지 않음.
        if source.command_status != "ACKED" or source.command_type != "IR_SEND":
            return None

        payload = source.payload or {}
        mode_label = self._mode_label(payload.get("mode"))
        temp = payload.get("temp")
        temp_label = self._temp_label(temp)
        actor_label = "자동제어"
        event_type = "automation_applied"

        # 온도가 있으면 "모드+온도" 문구, 없으면(송풍 등) "모드만" 문구로 분기.
        if temp_label:
            action = f"{actor_label}가 {mode_label} {temp_label}로 설정"
            body = f"{actor_label}가 {mode_label} 온도를 {temp_label}로 설정했습니다."
        else:
            action = f"{actor_label}가 {mode_label} 설정 적용"
            body = f"{actor_label}가 {mode_label} 설정을 적용했습니다."

        details = []
        if source.location is not None:
            details.append(("대상", source.location))
        details.append(("동작", f"{mode_label} 설정"))
        if temp_label is not None:
            details.append(("설정 온도", temp_label))
        details.append(("상태", STATUS_LABELS["applied"]))

        return self._event(
            source=source,
            event_type=event_type,
            action=action,
            status="applied",
            title=f"{actor_label} 설정이 적용됐습니다",
            body=body,
            location=source.location,
            details=details,
        )

    def _event(
        self,
        *,
        source: MobileRecentEventSource,
        event_type: str,
        action: str,
        status: str,
        title: str,
        body: str,
        location: str | None,
        details: list[tuple[str, str]],
    ) -> dict:
        # 두 투영 경로가 공유하는 최종 dict 조립기. id는 종류:원천ID로 안정적 유일키를 만든다.
        created_at = source.created_at.isoformat()
        return {
            "id": f"{source.source_type}:{source.source_id}",
            "event_type": event_type,
            "created_at": created_at,
            "location": location,
            "action": action,
            "status": status,
            "title": title,
            "body": body,
            "detail_rows": [
                {"label": "발생 시각", "value": created_at},
                *[{"label": label, "value": value} for label, value in details],
            ],
        }

    def _sort_key(self, source: MobileRecentEventSource) -> tuple[float, str, str]:
        # 음수 timestamp로 최신 우선 정렬. 동시각 충돌 시 (종류, 원천ID)로 결정적 순서 보장 →
        # 커서 페이지네이션이 항목을 건너뛰거나 중복하지 않도록.
        return (-source.created_at.timestamp(), source.source_type, source.source_id)

    def _encode_cursor(self, source: MobileRecentEventSource) -> str:
        # 커서는 _sort_key를 재구성하기 위한 최소 정보를 담은 불투명 토큰. base64 URL-safe로
        # 인코딩하고 패딩(=)은 제거 — URL/쿼리에 그대로 실어도 안전하게.
        payload = {
            "created_at": source.created_at.isoformat(),
            "source_type": source.source_type,
            "source_id": source.source_id,
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _decode_cursor(self, cursor: str) -> tuple[float, str, str]:
        try:
            # 인코딩 때 떼어낸 패딩을 길이에 맞춰 복원한 뒤 역디코딩.
            padded = cursor + ("=" * (-len(cursor) % 4))
            decoded = base64.urlsafe_b64decode(padded.encode()).decode()
            payload = json.loads(decoded)
            created_at = datetime.fromisoformat(payload["created_at"])
            source_type = payload["source_type"]
            source_id = payload["source_id"]
        except (KeyError, ValueError, TypeError, json.JSONDecodeError):
            # 손상·위조된 커서는 표준 도메인 에러로 승격 — 클라이언트에 일관된 400 신호.
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        # 타입까지 검증해야 _sort_key 비교(str vs str)가 안전. 방어적 재확인.
        if not isinstance(source_type, str) or not isinstance(source_id, str):
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        return (-created_at.timestamp(), source_type, source_id)

    def _mode_label(self, mode: Any) -> str:
        # payload는 신뢰 못 할 외부 dict라 문자열이 아니면 기본값 '냉방'. 알려진 모드면 한글,
        # 매핑에 없는 문자열은 원문 그대로 노출.
        if not isinstance(mode, str):
            return "냉방"
        return MODE_LABELS.get(mode.lower(), mode)

    def _temp_label(self, temp: Any) -> str | None:
        # 온도 미지정(송풍 등)이면 라벨 없음 → 상위 분기가 "모드만" 문구를 택한다.
        if temp is None:
            return None
        return f"{self._number_label(temp)}도"

    def _number_label(self, value: Any) -> str:
        # 24.0 → "24"처럼 불필요한 소수부를 정리해 사람이 읽기 좋은 온도 문자열로.
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return str(number).rstrip("0").rstrip(".")
