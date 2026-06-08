from collections.abc import Callable
from datetime import datetime, timezone

from app.common.error import AppException, MobileErrorCode
from app.core.application.auth.current_session import CurrentSession
from app.core.domain.models import MobileHomeSnapshot
from app.core.ports.repository import SensorRepository


class GetMobileHomeUsecase:
    def __init__(self, repo: SensorRepository, clock: Callable[[], datetime] | None = None):
        self.repo = repo
        self.clock = clock or (lambda: datetime.now(timezone.utc))

    def execute(self, session: CurrentSession):
        snapshot = self.repo.get_mobile_home_snapshot(session.store_id)
        if snapshot is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)

        server_time = self.clock()
        automation = self._automation(snapshot)
        freshness = self._freshness(snapshot, server_time)
        comfort = self._comfort(snapshot)
        quick_alert = self._quick_alert(freshness["status"], automation["status"], comfort["status"], snapshot, server_time)

        return {
            "store": {"id": snapshot.store_id, "name": snapshot.store_name},
            "automation": automation,
            "sensor_status": {
                "temperature_c": snapshot.latest_temperature_c,
                "humidity_percent": snapshot.latest_humidity_percent,
                "last_sensor_seen_at": self._iso_or_none(snapshot.latest_sensor_seen_at),
            },
            "comfort": comfort,
            "control": {"last_applied_at": self._iso_or_none(snapshot.last_applied_at)},
            "freshness": freshness,
            "savings_estimate": self._savings_estimate(snapshot),
            "quick_alert": quick_alert,
            "server_time": server_time.isoformat(),
        }

    def _automation(self, snapshot: MobileHomeSnapshot) -> dict:
        if snapshot.pause_reflected_at is not None:
            return {
                "status": "paused",
                "label": "자동제어 중지 요청 반영",
                "pause_reflected_at": snapshot.pause_reflected_at.isoformat(),
            }
        if snapshot.store_status != "ACTIVE" or not snapshot.active_policy_exists:
            return {
                "status": "inactive",
                "label": "자동제어 비활성",
                "pause_reflected_at": None,
            }
        return {
            "status": "running",
            "label": "자동제어 중",
            "pause_reflected_at": None,
        }

    def _freshness(self, snapshot: MobileHomeSnapshot, server_time: datetime) -> dict:
        if snapshot.latest_sensor_seen_at is None:
            return {
                "status": "no_data",
                "last_sensor_seen_at": None,
                "server_time": server_time.isoformat(),
                "message": "센서 데이터가 없습니다",
            }

        age_seconds = (server_time - snapshot.latest_sensor_seen_at).total_seconds()
        if age_seconds <= 5 * 60:
            status = "fresh"
            message = None
        elif age_seconds <= 15 * 60:
            status = "delayed"
            message = "센서 수신이 지연되고 있습니다"
        else:
            status = "stale"
            message = "센서 수신이 오래 지연되고 있습니다"

        return {
            "status": status,
            "last_sensor_seen_at": snapshot.latest_sensor_seen_at.isoformat(),
            "server_time": server_time.isoformat(),
            "message": message,
        }

    def _comfort(self, snapshot: MobileHomeSnapshot) -> dict:
        temperature = snapshot.latest_temperature_c
        if temperature is None or snapshot.policy_min_c is None or snapshot.policy_max_c is None:
            return {"status": "unknown", "message": "쾌적 상태를 판단할 데이터가 부족합니다"}
        if temperature > snapshot.policy_max_c:
            return {"status": "warm", "message": "설정한 목표 온도보다 높습니다"}
        if temperature < snapshot.policy_min_c:
            return {"status": "cold", "message": "설정한 목표 온도보다 낮습니다"}
        return {"status": "comfortable", "message": "쾌적함을 유지하며 운영 중입니다"}

    def _quick_alert(
        self,
        freshness_status: str,
        automation_status: str,
        comfort_status: str,
        snapshot: MobileHomeSnapshot,
        server_time: datetime,
    ) -> dict | None:
        if freshness_status == "no_data":
            return {
                "level": "warning",
                "title": "센서 데이터가 없습니다",
                "message": "아직 수신된 센서 데이터가 없습니다.",
            }
        if freshness_status == "stale":
            age_minutes = int((server_time - snapshot.latest_sensor_seen_at).total_seconds() // 60) if snapshot.latest_sensor_seen_at else 0
            return {
                "level": "warning",
                "title": "센서 수신이 지연되고 있습니다",
                "message": f"마지막 센서 수신이 {age_minutes}분 전입니다.",
            }
        if automation_status == "paused":
            return {
                "level": "info",
                "title": "자동제어 중지 요청이 반영됐습니다",
                "message": "자동제어 중지 요청이 시스템에 반영됐습니다.",
            }
        if comfort_status == "warm":
            return {
                "level": "warning",
                "title": "매장이 설정 범위보다 덥습니다",
                "message": "현재 온도가 목표 온도 범위를 초과했습니다.",
            }
        if comfort_status == "cold":
            return {
                "level": "warning",
                "title": "매장이 설정 범위보다 춥습니다",
                "message": "현재 온도가 목표 온도 범위보다 낮습니다.",
            }
        return None

    def _savings_estimate(self, snapshot: MobileHomeSnapshot) -> dict:
        if snapshot.avoided_runtime_min is None or snapshot.rated_power_kw is None or snapshot.ac_count <= 0:
            return {
                "period": "today",
                "estimated_kwh": None,
                "avoided_runtime_min": None,
                "rated_power_kw": None,
                "ac_count": snapshot.ac_count,
                "confidence": "insufficient_data",
                "method": "insufficient_data",
                "basis": "전력량계 실측 데이터가 없어 추정하지 않았습니다",
                "is_metered": False,
            }

        estimated_kwh = round(snapshot.avoided_runtime_min / 60 * snapshot.rated_power_kw * snapshot.ac_count, 2)
        return {
            "period": "today",
            "estimated_kwh": estimated_kwh,
            "avoided_runtime_min": snapshot.avoided_runtime_min,
            "rated_power_kw": snapshot.rated_power_kw,
            "ac_count": snapshot.ac_count,
            "confidence": "low",
            "method": "control_log_based",
            "basis": "자동제어 전 같은 시간대 기준 대비",
            "is_metered": False,
        }

    def _iso_or_none(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        return value.isoformat()
