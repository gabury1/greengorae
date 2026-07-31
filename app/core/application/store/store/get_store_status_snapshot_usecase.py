"""모바일 홈(매장 현황) 조회 유스케이스 — 스냅샷·존별 리딩을 모아 홈 화면 응답을 조립한다."""

from collections.abc import Callable
from datetime import datetime

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.services import SavingsEstimateService
from app.core.ports.contracts.store import (
    StoreStatusSnapshotView,
    StoreZoneSnapshotView,
)
from app.core.ports.queries.insights_queries import InsightsQueries
from app.core.ports.queries.store_queries import StoreQueries


# 마지막 수신이 이보다 오래된 zone 리딩은 끊긴 것으로 보고 온도/습도를 숨긴다(null).
# freshness 배너(5분 delayed / 15분 stale)는 매장 대표 신호로 별도 유지 — "지연 배너를
# 언제 띄우나"는 화면 규칙이라 도메인으로 올리지 않는다(소비처가 이 파일 하나뿐).
#
# 이 10분 임계는 다르다 — 정본은 `SensorReading.STALE_AFTER` 다(2026-07-30 흡수).
# 전에는 여기와 `zone_rule_service.py`(제어 스케줄러, `6305a23` 에서 철거됨)에 각자
# 있었다 — 한쪽만 바뀌면 홈 화면이 "끊김"으로 숨긴 존을 제어기는 fresh로 믿는 어긋남이
# 생길 뻔했다.
ZONE_READING_STALE_AFTER = SensorReading.STALE_AFTER


class GetStoreStatusSnapshotUsecase:
    def __init__(
        self,
        store_queries: StoreQueries,
        insights_queries: InsightsQueries,
        savings_estimate_service: SavingsEstimateService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.store_queries = store_queries
        # 홈 화면의 절감 조각(`get_dashboard_savings_estimate_inputs`)만 이 포트로 읽는다.
        # 그 데이터 소유가 insights 도메인이라 매장 포트에 넣지 않았다.
        self.insights_queries = insights_queries
        self.savings_estimate_service = savings_estimate_service
        # 전에는 이 자리만 `clock or (lambda: datetime.now(timezone.utc))` 였다. 값은
        # 다른 usecase 의 `= utc_now` 와 같지만 철자가 둘이면 다음 사람이 어느 쪽을
        # 베낄지 모르므로 P1-b 에서 정본 철자로 맞췄다(`app/common/clock.py` 의 규약 §2).
        # 몇 곳이 그 철자인지는 여기 안 적는다 — 산문의 개수는 아무도 안 재고 썩는다.
        # 규칙 자체는 래칫이 잰다: `tests/unit/test_clock_injection_convention.py` 의
        # `test_application_clock_params_default_to_utc_now`.
        # 이 usecase 는 시각을 **읽기만** 한다 — 저장 컬럼에 닿지 않으므로 이 정리는
        # DB 시계 → 앱 시계 이동이 아니다.
        self.clock = clock

    def execute(self, session: MobileSession):
        """매장 스냅샷·존별 리딩을 조회해 홈 화면 응답(자동제어·쾌적·freshness 등)을 조립한다."""
        snapshot = self.store_queries.get_store_status_snapshot(session.store_id)
        if snapshot is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)

        zone_snapshots = self.store_queries.list_store_zone_snapshots(session.store_id)
        server_time = self.clock()
        # TG-193: 헤드라인 온도/습도는 화면의 zone 타일과 항상 일치하도록
        # 에어컨-페어링 경로(zones)의 최신값에서 뽑는다. hub-path(미페어 센서 포함)
        # 스냅샷은 freshness/last_seen("센서가 살아있나") 신호로만 계속 쓴다.
        rep_temperature_c, rep_humidity_percent = self._representative_reading(zone_snapshots, server_time)
        automation = self._automation(snapshot)
        freshness = self._freshness(snapshot, server_time)
        comfort = self._comfort(rep_temperature_c, snapshot)
        quick_alert = self._quick_alert(
            freshness["status"],
            automation["status"],
            comfort["status"],
            snapshot,
            server_time,
        )

        return {
            "store": {"id": snapshot.store_id, "name": snapshot.store_name},
            "automation": automation,
            "sensor_status": {
                "temperature_c": rep_temperature_c,
                "humidity_percent": rep_humidity_percent,
                "last_sensor_seen_at": self._iso_or_none(snapshot.latest_sensor_seen_at),
            },
            "comfort": comfort,
            "control": {"last_applied_at": self._iso_or_none(snapshot.last_applied_at)},
            "freshness": freshness,
            "savings_estimate": self._savings_estimate(session.store_id),
            "quick_alert": quick_alert,
            "zones": self._zones(
                zone_snapshots,
                snapshot,
                automation["status"],
                server_time,
            ),
            "server_time": server_time.isoformat(),
        }

    def _automation(self, snapshot: StoreStatusSnapshotView) -> dict:
        """자동제어 상태(paused/inactive/running)와 라벨을 판정한다."""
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

    def _freshness(self, snapshot: StoreStatusSnapshotView, server_time: datetime) -> dict:
        """마지막 센서 수신 경과로 freshness(fresh/delayed/stale/no_data)를 판정한다."""
        if snapshot.latest_sensor_seen_at is None:
            return {
                "status": "no_data",
                "last_sensor_seen_at": None,
                "server_time": server_time.isoformat(),
                "message": "센서 데이터가 없습니다",
            }

        age_seconds = (server_time - snapshot.latest_sensor_seen_at).total_seconds()
        # FIXME(이름 붙이기): 5분·15분이 이름 없는 매직넘버로 박혀 있다.
        #   ZONE_READING_STALE_AFTER(10분)와 뜻이 다른 임계인데 이름은 하나뿐이라,
        #   읽는 사람이 셋을 같은 값으로 착각하고 한 곳만 고칠 수 있다.
        #   도메인으로 올리지 마라 — 이건 "지연 배너를 언제 띄우나"라는 화면 규칙이고
        #   소비처가 mobile_response.py(DTO) 하나뿐이다. 여기 남기되 이름만 준다.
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

    def _representative_reading(
        self,
        zone_snapshots: list[StoreZoneSnapshotView],
        server_time: datetime,
    ) -> tuple[float | None, float | None]:
        """헤드라인 대표 온도/습도 = 가장 최근 수신된 zone(에어컨-페어링)의 값.

        hub-path 미페어 센서가 헤드라인을 끌고 가서 zone 타일과 어긋나는 것을 막는다.
        stale(10분 컷) zone은 타일과 동일하게 제외 — 타일이 `--`인데 헤드라인만
        과거 온도를 보여주는 모순을 막는다.
        리딩 있는 zone이 없으면 (None, None) — hub-path로 폴백하지 않는다(TG-193 결정).
        `sensor_readings.temperature`는 NOT NULL이라 last_sensor_seen_at 이 있으면 온도도 있다.
        """
        freshest: StoreZoneSnapshotView | None = None
        for zone in zone_snapshots:
            if self._reading_is_stale(zone.latest_sensor_seen_at, server_time):
                continue
            if freshest is None or zone.latest_sensor_seen_at > freshest.latest_sensor_seen_at:
                freshest = zone
        if freshest is None:
            return None, None
        return freshest.latest_temperature_c, freshest.latest_humidity_percent

    def _reading_is_stale(self, seen_at: datetime | None, server_time: datetime) -> bool:
        """리딩 없음 또는 마지막 수신이 컷(10분) 이상 지난 경우 stale.

        View 원시값(집계된 `latest_sensor_seen_at`)이라 엔티티를 못 세운다 —
        `SensorReading.judge_stale` 이 그 자리를 위한 것이다.
        """
        return SensorReading.judge_stale(seen_at, server_time, stale_after=ZONE_READING_STALE_AFTER)

    def _comfort(self, temperature: float | None, snapshot: StoreStatusSnapshotView) -> dict:
        """comfort 상태와 사용자 안내 메시지를 조립한다."""
        status = self._comfort_status(temperature, snapshot)
        messages = {
            "unknown": "쾌적 상태를 판단할 데이터가 부족합니다",
            "warm": "설정한 목표 온도보다 높습니다",
            "cold": "설정한 목표 온도보다 낮습니다",
            "comfortable": "쾌적함을 유지하며 운영 중입니다",
        }
        return {"status": status, "message": messages[status]}

    def _comfort_status(
        self,
        temperature: float | None,
        snapshot: StoreStatusSnapshotView,
    ) -> str:
        """매장 대표 정책(target range) 기준 comfort 판정. 온도/정책 없으면 unknown."""
        if temperature is None or snapshot.policy_min_c is None or snapshot.policy_max_c is None:
            return "unknown"
        if temperature > snapshot.policy_max_c:
            return "warm"
        if temperature < snapshot.policy_min_c:
            return "cold"
        return "comfortable"

    def _zones(
        self,
        zone_snapshots: list[StoreZoneSnapshotView],
        snapshot: StoreStatusSnapshotView,
        automation_status: str,
        server_time: datetime,
    ) -> list[dict]:
        """TG-193: 에어컨(zone)별 상태 배열.

        v1 결정:
        - comfort_status는 매장 대표 정책(target range)으로 각 zone 온도에 대해 계산
          (zone별 정책 미지원). zone 온도 없으면 'unknown'.
        - automation_status는 매장 대표 값을 모든 zone이 공유 (zone별 자동제어 상태 미지원).
        - co2_ppm은 v1 센서 미지원 — 항상 None.
        - stale(10분 컷) zone은 온도/습도를 null로 보내 과거 리딩이 현재처럼 위장되지
          않게 한다. last_sensor_seen_at은 그대로 노출(마지막 수신 시각은 사실이므로).
        """
        payloads = []
        for zone in zone_snapshots:
            stale = self._reading_is_stale(zone.latest_sensor_seen_at, server_time)
            temperature_c = None if stale else zone.latest_temperature_c
            payloads.append(
                {
                    "id": zone.aircon_id,
                    "name": zone.aircon_name,
                    "temperature_c": temperature_c,
                    "humidity_percent": None if stale else zone.latest_humidity_percent,
                    "co2_ppm": None,
                    "comfort_status": self._comfort_status(temperature_c, snapshot),
                    "automation_status": automation_status,
                    "last_sensor_seen_at": self._iso_or_none(zone.latest_sensor_seen_at),
                }
            )
        return payloads

    def _quick_alert(
        self,
        freshness_status: str,
        automation_status: str,
        comfort_status: str,
        snapshot: StoreStatusSnapshotView,
        server_time: datetime,
    ) -> dict | None:
        """freshness·automation·comfort를 우선순위로 훑어 가장 시급한 알림 하나를 고른다(없으면 None)."""
        if freshness_status == "no_data":
            return {
                "level": "warning",
                "title": "센서 데이터가 없습니다",
                "message": "아직 수신된 센서 데이터가 없습니다.",
            }
        if freshness_status == "stale":
            age_minutes = (
                int((server_time - snapshot.latest_sensor_seen_at).total_seconds() // 60)
                if snapshot.latest_sensor_seen_at
                else 0
            )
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

    def _savings_estimate(self, store_id: str) -> dict:
        """절감 추정 응답 조각을 조립한다.

        수치 산출은 SavingsEstimateService가 정본이다. 여기서는 저장소가 준 입력과
        화면에 실릴 표시 문구(method/basis)를 서비스에 넘기고, 결과를 응답 키로 옮겨 담는다.
        """
        # 매장 없음은 저장소가 도메인 에러로 확정한다. 여기 도달했으면 위에서 이미 매장을
        # 확인한 뒤이므로, 에러가 나는 건 요청 도중 매장이 사라진 경우뿐이다(그땐 404가 정직하다).
        inputs = self.insights_queries.get_dashboard_savings_estimate_inputs(store_id, "today")

        estimate = self.savings_estimate_service.estimate(
            inputs,
            period="today",
            method="control_log_based",
            basis="자동제어 전 같은 시간대 기준 대비",
            insufficient_method="insufficient_data",
            insufficient_basis="전력량계 실측 데이터가 없어 추정하지 않았습니다",
        )

        return {
            "period": estimate.period,
            "estimated_kwh": estimate.estimated_kwh,
            "avoided_runtime_min": estimate.avoided_runtime_min,
            "rated_power_kw": estimate.assumed_power_kw,
            "ac_count": estimate.ac_count,
            "confidence": estimate.confidence,
            "method": estimate.method,
            "basis": estimate.basis,
            "is_metered": estimate.is_metered,
        }

    def _iso_or_none(self, value: datetime | None) -> str | None:
        """datetime을 ISO 문자열로 변환하고, None이면 None을 반환한다."""
        if value is None:
            return None
        return value.isoformat()
