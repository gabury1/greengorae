"""모바일 홈(매장 현황) 조회 유스케이스 — 스냅샷·존별 리딩을 모아 홈 화면 응답을 조립한다."""

from collections.abc import Callable
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel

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


AutomationStatus = Literal["paused", "inactive", "running"]
FreshnessStatus = Literal["fresh", "delayed", "stale", "no_data"]
ComfortStatus = Literal["unknown", "warm", "cold", "comfortable"]
AlertLevel = Literal["info", "warning"]


class StoreBriefResult(BaseModel):
    """홈 화면 머리의 매장 식별. `StoreHomeResult` 의 중첩."""

    id: str
    name: str


class AutomationResult(BaseModel):
    """자동제어 상태. `StoreHomeResult` 의 중첩."""

    status: AutomationStatus
    # `paused` 중지 요청 반영됨 · `inactive` 매장이 ACTIVE 가 아니거나 활성 정책 없음 · `running` 도는 중.
    label: str  # 화면에 그대로 뿌리는 한국어 문구.
    pause_reflected_at: Optional[str] = None  # ISO-8601. `paused` 일 때만 값이 있다.


class SensorStatusResult(BaseModel):
    """헤드라인 온습도 — 가장 최근 수신된 존(에어컨-페어링)의 값. `StoreHomeResult` 의 중첩."""

    temperature_c: Optional[float] = None  # 섭씨. 살아 있는 존이 하나도 없으면 없다.
    humidity_percent: Optional[float] = None  # 0~100. 없는 조건은 온도와 같다.
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. 매장 전체 기준(허브 경로 포함).


class ComfortResult(BaseModel):
    """대표 정책(목표 범위) 기준 쾌적도. `StoreHomeResult` 의 중첩."""

    status: ComfortStatus
    # `unknown` 온도나 정책이 없음 · `warm` 상한 초과 · `cold` 하한 미만 · `comfortable` 범위 안.
    message: str  # 화면에 그대로 뿌리는 한국어 문구.


class ControlResult(BaseModel):
    """마지막 제어 반영 시각. `StoreHomeResult` 의 중첩."""

    last_applied_at: Optional[str] = None  # ISO-8601. 한 번도 제어가 안 걸렸으면 없다.


class FreshnessResult(BaseModel):
    """센서 수신 신선도 배너. `StoreHomeResult` 의 중첩."""

    status: FreshnessStatus
    # `fresh` 5분 이내 · `delayed` 15분 이내 · `stale` 그 밖 · `no_data` 수신 이력 없음.
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. `no_data` 면 없다.
    server_time: str  # ISO-8601. 클라이언트가 경과를 자기 시계 없이 계산하도록 함께 보낸다.
    message: Optional[str] = None  # `fresh` 면 없다 — 띄울 배너가 없다는 뜻이다.


class SavingsEstimateResult(BaseModel):
    """절감 추정. 수치 산출의 정본은 `SavingsEstimateService` 다. `StoreHomeResult` 의 중첩."""

    period: str  # 지금은 `today` 하나만 쓴다.
    estimated_kwh: Optional[float] = None  # 추정 절감 전력량. 근거가 부족하면 없다.
    avoided_runtime_min: Optional[int] = None  # 줄인 것으로 본 가동 분. 없는 조건은 위와 같다.
    rated_power_kw: Optional[float] = None  # 계산에 쓴 정격 전력. 기기에 안 적혀 있으면 없다.
    ac_count: int  # 계산에 든 에어컨 대수.
    confidence: str  # 추정 신뢰도 등급 — 서비스가 정한다.
    method: str  # `control_log_based` · `insufficient_data`.
    basis: str  # 무엇과 비교한 값인지 화면에 그대로 뿌리는 문구.
    is_metered: bool  # 참이면 전력량계 실측 기반, 거짓이면 추정.


class QuickAlertResult(BaseModel):
    """가장 시급한 알림 하나. `StoreHomeResult` 의 중첩 — 띄울 것이 없으면 그 자리가 없다."""

    level: AlertLevel  # `warning` 조치가 필요 · `info` 알려만 준다.
    title: str
    message: str


class ZoneResult(BaseModel):
    """에어컨(존) 하나의 상태 타일. `StoreHomeResult` 의 중첩."""

    id: str
    name: str
    temperature_c: Optional[float] = None  # 섭씨. 리딩이 끊겼으면(10분 컷) 없다.
    humidity_percent: Optional[float] = None  # 0~100. 없는 조건은 온도와 같다.
    co2_ppm: Optional[float] = None  # v1 센서가 안 재므로 **항상** 없다.
    comfort_status: ComfortStatus  # 매장 대표 정책으로 이 존 온도를 판정한다(존별 정책 미지원).
    automation_status: AutomationStatus  # 매장 대표값을 모든 존이 공유한다(존별 자동제어 미지원).
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. 끊긴 존도 이 값은 그대로 낸다.


class StoreHomeResult(BaseModel):
    """application · Result — 모바일 홈 화면의 응답 본문.

    `GetStoreStatusSnapshotUsecase` 의 반환이며 그대로 응답 본문이 된다. 조회 투영 둘
    (`StoreStatusSnapshotView`·`StoreZoneSnapshotView`)과 절감 서비스 결과에서 필요한
    것만 골라 옮겨 담는다 — 통과물을 통째로 품지 않는다.
    """

    store: StoreBriefResult
    automation: AutomationResult
    sensor_status: SensorStatusResult
    comfort: ComfortResult
    control: ControlResult
    freshness: FreshnessResult
    savings_estimate: SavingsEstimateResult
    quick_alert: Optional[QuickAlertResult] = None  # 띄울 알림이 없으면 없다.
    zones: list[ZoneResult]
    server_time: str  # ISO-8601. 화면이 모든 경과 계산의 기준으로 쓴다.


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

    def execute(self, session: MobileSession) -> StoreHomeResult:
        """모바일 홈 화면 한 장을 만든다.

        1. `StoreQueries.get_store_status_snapshot` 으로 매장 대표 스냅샷을 읽는다.
        2. 없으면 `MOBILE_SETTINGS_NOT_FOUND` 로 승격한다.
        3. `StoreQueries.list_store_zone_snapshots` 로 에어컨별 최신 리딩을 읽는다.
        4. 시각을 **한 번만** 읽어 아래 판정 전부에 같은 값을 내린다.
        5. 화면 규칙 넷을 판정한다 — 자동제어·신선도·쾌적도, 그리고 그 셋을 받아 알림 하나.
        6. `InsightsQueries` + `SavingsEstimateService` 로 절감 조각을 만든다.
        7. `StoreHomeResult` 로 옮겨 담는다 — 투영을 그대로 흘리지 않는다.

        ⚠️ 조회 셋이 각자 트랜잭션을 연다(스냅샷·존·절감). 한 응답 안에서 서로 다른
        순간을 볼 수 있다 — 쟀고, 안 고쳤다(`InsightsQueries` 가 다른 어댑터라 세션
        공유가 선행 조건이다).
        """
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
            freshness.status,
            automation.status,
            comfort.status,
            snapshot,
            server_time,
        )

        return StoreHomeResult(
            store=StoreBriefResult(id=snapshot.store_id, name=snapshot.store_name),
            automation=automation,
            sensor_status=SensorStatusResult(
                temperature_c=rep_temperature_c,
                humidity_percent=rep_humidity_percent,
                last_sensor_seen_at=self._iso_or_none(snapshot.latest_sensor_seen_at),
            ),
            comfort=comfort,
            control=ControlResult(last_applied_at=self._iso_or_none(snapshot.last_applied_at)),
            freshness=freshness,
            savings_estimate=self._savings_estimate(session.store_id),
            quick_alert=quick_alert,
            zones=self._zones(zone_snapshots, snapshot, automation.status, server_time),
            server_time=server_time.isoformat(),
        )

    def _automation(self, snapshot: StoreStatusSnapshotView) -> AutomationResult:
        """자동제어 상태(paused/inactive/running)와 라벨을 판정한다.

        ⚠️ `store_status != "ACTIVE"` 는 `Store.is_controllable()` 의 원시값 사본이다.
        판정 자리를 어디로 할지는 은수 판단 대기(08 문서 D3) — 스냅샷이 집계 View 라
        엔티티를 못 세우는 것이 그 판단의 핵심이다.
        """
        if snapshot.pause_reflected_at is not None:
            return AutomationResult(
                status="paused",
                label="자동제어 중지 요청 반영",
                pause_reflected_at=snapshot.pause_reflected_at.isoformat(),
            )
        if snapshot.store_status != "ACTIVE" or not snapshot.active_policy_exists:
            return AutomationResult(status="inactive", label="자동제어 비활성")
        return AutomationResult(status="running", label="자동제어 중")

    def _freshness(self, snapshot: StoreStatusSnapshotView, server_time: datetime) -> FreshnessResult:
        """마지막 센서 수신 경과로 freshness(fresh/delayed/stale/no_data)를 판정한다."""
        if snapshot.latest_sensor_seen_at is None:
            return FreshnessResult(
                status="no_data",
                server_time=server_time.isoformat(),
                message="센서 데이터가 없습니다",
            )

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

        return FreshnessResult(
            status=status,
            last_sensor_seen_at=snapshot.latest_sensor_seen_at.isoformat(),
            server_time=server_time.isoformat(),
            message=message,
        )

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

    def _comfort(self, temperature: float | None, snapshot: StoreStatusSnapshotView) -> ComfortResult:
        """comfort 상태와 사용자 안내 메시지를 조립한다."""
        status = self._comfort_status(temperature, snapshot)
        messages = {
            "unknown": "쾌적 상태를 판단할 데이터가 부족합니다",
            "warm": "설정한 목표 온도보다 높습니다",
            "cold": "설정한 목표 온도보다 낮습니다",
            "comfortable": "쾌적함을 유지하며 운영 중입니다",
        }
        return ComfortResult(status=status, message=messages[status])

    def _comfort_status(
        self,
        temperature: float | None,
        snapshot: StoreStatusSnapshotView,
    ) -> ComfortStatus:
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
        automation_status: AutomationStatus,
        server_time: datetime,
    ) -> list[ZoneResult]:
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
                ZoneResult(
                    id=zone.aircon_id,
                    name=zone.aircon_name,
                    temperature_c=temperature_c,
                    humidity_percent=None if stale else zone.latest_humidity_percent,
                    comfort_status=self._comfort_status(temperature_c, snapshot),
                    automation_status=automation_status,
                    last_sensor_seen_at=self._iso_or_none(zone.latest_sensor_seen_at),
                )
            )
        return payloads

    def _quick_alert(
        self,
        freshness_status: FreshnessStatus,
        automation_status: AutomationStatus,
        comfort_status: ComfortStatus,
        snapshot: StoreStatusSnapshotView,
        server_time: datetime,
    ) -> Optional[QuickAlertResult]:
        """freshness·automation·comfort를 우선순위로 훑어 가장 시급한 알림 하나를 고른다(없으면 None)."""
        if freshness_status == "no_data":
            return QuickAlertResult(
                level="warning",
                title="센서 데이터가 없습니다",
                message="아직 수신된 센서 데이터가 없습니다.",
            )
        if freshness_status == "stale":
            age_minutes = (
                int((server_time - snapshot.latest_sensor_seen_at).total_seconds() // 60)
                if snapshot.latest_sensor_seen_at
                else 0
            )
            return QuickAlertResult(
                level="warning",
                title="센서 수신이 지연되고 있습니다",
                message=f"마지막 센서 수신이 {age_minutes}분 전입니다.",
            )
        if automation_status == "paused":
            return QuickAlertResult(
                level="info",
                title="자동제어 중지 요청이 반영됐습니다",
                message="자동제어 중지 요청이 시스템에 반영됐습니다.",
            )
        if comfort_status == "warm":
            return QuickAlertResult(
                level="warning",
                title="매장이 설정 범위보다 덥습니다",
                message="현재 온도가 목표 온도 범위를 초과했습니다.",
            )
        if comfort_status == "cold":
            return QuickAlertResult(
                level="warning",
                title="매장이 설정 범위보다 춥습니다",
                message="현재 온도가 목표 온도 범위보다 낮습니다.",
            )
        return None

    def _savings_estimate(self, store_id: str) -> SavingsEstimateResult:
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

        return SavingsEstimateResult(
            period=estimate.period,
            estimated_kwh=estimate.estimated_kwh,
            avoided_runtime_min=estimate.avoided_runtime_min,
            rated_power_kw=estimate.assumed_power_kw,
            ac_count=estimate.ac_count,
            confidence=estimate.confidence,
            method=estimate.method,
            basis=estimate.basis,
            is_metered=estimate.is_metered,
        )

    def _iso_or_none(self, value: datetime | None) -> str | None:
        """datetime을 ISO 문자열로 변환하고, None이면 None을 반환한다."""
        if value is None:
            return None
        return value.isoformat()
