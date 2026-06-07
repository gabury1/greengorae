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
    "configured": "설정 변경",
    "applied": "적용 완료",
}

MODE_LABELS = {
    "cool": "냉방",
    "heat": "난방",
    "dry": "제습",
    "fan": "송풍",
    "auto": "자동",
}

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
        sources = self.repo.list_mobile_recent_event_sources(session.store_id)
        sorted_sources = sorted(sources, key=self._sort_key)
        if cursor_key is not None:
            sorted_sources = [source for source in sorted_sources if self._sort_key(source) > cursor_key]

        projected: list[tuple[MobileRecentEventSource, dict]] = []
        for source in sorted_sources:
            event = self._project(source)
            if event is not None:
                projected.append((source, event))
            if len(projected) > limit:
                break

        page_entries = projected[:limit]
        page_items = [event for _, event in page_entries]
        next_cursor = None
        if len(projected) > limit:
            next_source = page_entries[-1][0]
            next_cursor = self._encode_cursor(next_source)

        return {"items": page_items, "next_cursor": next_cursor}

    def _project(self, source: MobileRecentEventSource) -> dict | None:
        if source.source_type == "comfort_feedback":
            return self._project_feedback(source)
        if source.source_type == "device_commands":
            return self._project_device_command(source)
        if source.source_type == "settings_update_event":
            return self._project_settings_update(source)
        return None

    def _project_feedback(self, source: MobileRecentEventSource) -> dict | None:
        projection = FEEDBACK_PROJECTIONS.get(source.feedback_type or "")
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
        if source.command_status != "ACKED" or source.command_type != "IR_SEND":
            return None

        payload = source.payload or {}
        mode_label = self._mode_label(payload.get("mode"))
        temp = payload.get("temp")
        temp_label = self._temp_label(temp)
        actor_label = "자동제어" if source.decision_id or source.command_source == "AUTO" else "운영자 조치"
        event_type = "automation_applied" if actor_label == "자동제어" else "operator_command_applied"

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

    def _project_settings_update(self, source: MobileRecentEventSource) -> dict | None:
        if source.min_target_temp is None or source.max_target_temp is None:
            return None
        range_label = f"{self._number_label(source.min_target_temp)}~{self._number_label(source.max_target_temp)}도"
        action = f"목표 온도 {range_label}로 설정"
        return self._event(
            source=source,
            event_type="target_temperature_updated",
            action=action,
            status="configured",
            title="목표 온도가 변경됐습니다",
            body=f"목표 온도 범위가 {range_label}로 설정됐습니다.",
            location=None,
            details=[
                ("동작", action),
                ("상태", STATUS_LABELS["configured"]),
            ],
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
        return (-source.created_at.timestamp(), source.source_type, source.source_id)

    def _encode_cursor(self, source: MobileRecentEventSource) -> str:
        payload = {
            "created_at": source.created_at.isoformat(),
            "source_type": source.source_type,
            "source_id": source.source_id,
        }
        raw = json.dumps(payload, separators=(",", ":")).encode()
        return base64.urlsafe_b64encode(raw).decode().rstrip("=")

    def _decode_cursor(self, cursor: str) -> tuple[float, str, str]:
        try:
            padded = cursor + ("=" * (-len(cursor) % 4))
            decoded = base64.urlsafe_b64decode(padded.encode()).decode()
            payload = json.loads(decoded)
            created_at = datetime.fromisoformat(payload["created_at"])
            source_type = payload["source_type"]
            source_id = payload["source_id"]
        except (KeyError, ValueError, TypeError, json.JSONDecodeError):
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        if not isinstance(source_type, str) or not isinstance(source_id, str):
            raise AppException(MobileErrorCode.INVALID_MOBILE_RECENT_EVENTS_CURSOR)
        return (-created_at.timestamp(), source_type, source_id)

    def _mode_label(self, mode: Any) -> str:
        if not isinstance(mode, str):
            return "냉방"
        return MODE_LABELS.get(mode.lower(), mode)

    def _temp_label(self, temp: Any) -> str | None:
        if temp is None:
            return None
        return f"{self._number_label(temp)}도"

    def _number_label(self, value: Any) -> str:
        number = float(value)
        if number.is_integer():
            return str(int(number))
        return str(number).rstrip("0").rstrip(".")
