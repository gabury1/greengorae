"""application · Usecase — 모바일 홈 화면 한 장을 만든다.

조회 셋(매장 스냅샷·에어컨별 리딩·절감 입력)을 모아 `MobileHomeResult` 로 낸다.

- 밟는 순서: 스냅샷 조회 → 부재 승격 → 에어컨 리딩 조회 → 시각 한 번 읽기 →
  화면 규칙 판정 넷 → 절감 조각 → Result 조립
- 규칙을 맡기는 자리: 제어 대상은 `StoreStatus.is_controllable`, 리딩 끊김은
  `SensorReading.judge_stale`, 절감 수치는 `SavingsEstimateService`. 여기 남은 판정
  넷은 화면 규칙이다("지연 배너를 언제 띄우나" — 도메인이 아니다)
- 트랜잭션 경계: 열지 않는다(읽기만)
- NOTE 조회 셋이 각자 트랜잭션을 연다 — 한 응답 안에서 서로 다른 순간을 볼 수 있다.
  쟀고 안 고쳤다: `InsightsQueries` 가 다른 어댑터라 세션 공유가 선행 조건이다
- NOTE **모바일 홈 전용이다.** 다른 채널이 이걸 부르면 안 된다 — 판정에 한국어 화면
  문구가 붙어 나온다(`"자동제어 중지 요청 반영"` · `"쾌적함을 유지하며 운영 중입니다"`).

- NOTE **판정 넷이 비공개라 밖에서 못 부른다. 지금은 그게 맞다.** 08 문서 D4 에서 가르는
  안을 검토했고 **안 가르기로 했다** — 실측으로 수요가 0이다:
  같은 판정의 사본 0 · 소비자 1(이 라우트) · 대시보드에 자동제어·쾌적 화면 없음.
  `Helper.md` §1 이 그 자리를 막는다("여러 usecase 가 나눠 쓸 때만 뽑는다. 미리 빼면
  쓰는 곳 없는 공유물이 된다").

  **가를 조건과 모양**(생기면 그때 한다):
    조건 — 다른 소비자가 실제로 이 판정을 필요로 할 때
    모양 — 판정은 **도메인 서비스**로(`Helper.md` §2 가 헬퍼에 규칙을 금지한다),
           한국어 문구는 **여기 남긴다**(화면 계약은 usecase 몫 · `Usecase.md` §2).
           어휘 셋(`AutomationStatus`·`FreshnessStatus`·`ComfortStatus`)이 이미
           `Literal` 로 서 있어 StrEnum 으로 올리기 좋다.

  수요를 다시 재는 법 — 판정에 쓰이는 입력이 이 파일 밖에서도 읽히는지 본다:
  `grep -rn "pause_reflected_at" app/core --include=*.py`
"""

from collections.abc import Callable
from datetime import datetime, timedelta
from typing import Literal, Optional

from pydantic import BaseModel

from app.common.clock import utc_now
from app.common.error import AppException, MobileErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.services.savings_estimate_service import SavingsEstimateService
from app.core.ports.contracts.store import (
    StoreStatusSnapshotView,
    StoreAirconSnapshotView,
)
from app.core.ports.queries.insights_queries import InsightsQueries
from app.core.ports.queries.store_queries import StoreQueries


# 에어컨 타일이 온도/습도를 숨기는 컷. 정본은 도메인에 있다 — 제어기와 화면이 같은 값으로
# "끊김"을 판정해야 한다.
AIRCON_READING_STALE_AFTER = SensorReading.STALE_AFTER

# freshness 배너 컷. 위 컷과 뜻이 다르다 — 저건 "이 에어컨 타일을 비울까", 이건 "매장
# 전체에 지연 배너를 띄울까"다. 화면 규칙이라 도메인으로 올리지 않는다(소비처가 이 파일뿐).
FRESHNESS_DELAYED_AFTER = timedelta(minutes=5)
FRESHNESS_STALE_AFTER = timedelta(minutes=15)


AutomationStatus = Literal["paused", "inactive", "running"]
FreshnessStatus = Literal["fresh", "delayed", "stale", "no_data"]
ComfortStatus = Literal["unknown", "warm", "cold", "comfortable"]
AlertLevel = Literal["info", "warning"]


class StoreBriefResult(BaseModel):
    """`MobileHomeResult.store` — 스냅샷 투영의 식별자·상호만 옮긴다."""

    id: str
    name: str


class AutomationResult(BaseModel):
    """`MobileHomeResult.automation` — 스냅샷의 중지 시각·매장 상태·정책 유무로 판정한 결과."""

    status: AutomationStatus
    # `paused` 중지 요청 반영됨 · `inactive` 매장이 ACTIVE 가 아니거나 활성 정책 없음 · `running` 도는 중.
    label: str  # 화면에 그대로 뿌리는 한국어 문구.
    pause_reflected_at: Optional[str] = None  # ISO-8601. `paused` 일 때만 값이 있다.


class SensorStatusResult(BaseModel):
    """`MobileHomeResult.sensor_status` — 온습도는 에어컨 투영에서, 마지막 수신 시각은 매장 스냅샷에서 온다."""

    temperature_c: Optional[float] = None  # 섭씨. 살아 있는 에어컨이 하나도 없으면 없다.
    humidity_percent: Optional[float] = None  # 0~100. 없는 조건은 온도와 같다.
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. 매장 전체 기준(허브 경로 포함).


class ComfortResult(BaseModel):
    """`MobileHomeResult.comfort` — 대표 온도와 스냅샷의 정책 범위를 견줘 판정한 결과."""

    status: ComfortStatus
    # `unknown` 온도나 정책이 없음 · `warm` 상한 초과 · `cold` 하한 미만 · `comfortable` 범위 안.
    message: str  # 화면에 그대로 뿌리는 한국어 문구.


class ControlResult(BaseModel):
    """`MobileHomeResult.control` — 스냅샷의 `last_applied_at` 하나만 옮긴다."""

    last_applied_at: Optional[str] = None  # ISO-8601. 한 번도 제어가 안 걸렸으면 없다.


class FreshnessResult(BaseModel):
    """`MobileHomeResult.freshness` — 스냅샷의 마지막 수신 시각과 서버 시각의 차로 판정한 결과."""

    status: FreshnessStatus
    # `fresh` 5분 이내 · `delayed` 15분 이내 · `stale` 그 밖 · `no_data` 수신 이력 없음.
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. `no_data` 면 없다.
    server_time: str  # ISO-8601. 클라이언트가 경과를 자기 시계 없이 계산하도록 함께 보낸다.
    message: Optional[str] = None  # `fresh` 면 없다 — 띄울 배너가 없다는 뜻이다.


class SavingsEstimateResult(BaseModel):
    """`MobileHomeResult.savings_estimate` — `SavingsEstimateService` 가 낸 추정을 옮긴다."""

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
    """`MobileHomeResult.quick_alert` — 위 판정 셋을 우선순위로 훑어 고른 하나. 없으면 그 자리가 빈다."""

    level: AlertLevel  # `warning` 조치가 필요 · `info` 알려만 준다.
    title: str
    message: str


class AirconResult(BaseModel):
    """`MobileHomeResult.aircons` 의 한 줄 — 에어컨 투영에서 옮기고, 쾌적도·자동제어는 매장 판정을 나눠 쓴다."""

    id: str
    name: str
    temperature_c: Optional[float] = None  # 섭씨. 리딩이 끊겼으면(10분 컷) 없다.
    humidity_percent: Optional[float] = None  # 0~100. 없는 조건은 온도와 같다.
    co2_ppm: Optional[float] = None  # v1 센서가 안 재므로 **항상** 없다.
    comfort_status: ComfortStatus  # 매장 대표 정책으로 이 에어컨 온도를 판정한다(에어컨별 정책 미지원).
    automation_status: AutomationStatus  # 매장 대표값을 모든 에어컨이 공유한다(에어컨별 자동제어 미지원).
    last_sensor_seen_at: Optional[str] = None  # ISO-8601. 끊긴 에어컨도 이 값은 그대로 낸다.


class MobileHomeResult(BaseModel):
    """application · Result — 모바일 홈 화면의 응답 본문.

    `GetMobileHomeUsecase` 의 반환이며 그대로 응답 본문이 된다. 조회 투영 둘
    (`StoreStatusSnapshotView`·`StoreAirconSnapshotView`)과 절감 서비스 결과에서 필요한
    것만 골라 옮겨 담는다 — 통과물을 통째로 품지 않는다.

    NOTE `aircons` 는 응답 키가 `zones` 에서 바뀐 자리다. 옛 이름의 `zone` 은 처음부터
    에어컨 1대를 가리켰고(투영 필드가 `aircon_id`·`aircon_name` 이다), 매장 안의 공간을
    뜻하는 `zone` 도메인이 따로 서면서 같은 낱말이 두 뜻을 갖는 상태가 끝났다.
    """

    store: StoreBriefResult
    automation: AutomationResult
    sensor_status: SensorStatusResult
    comfort: ComfortResult
    control: ControlResult
    freshness: FreshnessResult
    savings_estimate: SavingsEstimateResult
    quick_alert: Optional[QuickAlertResult] = None  # 띄울 알림이 없으면 없다.
    aircons: list[AirconResult]
    server_time: str  # ISO-8601. 화면이 모든 경과 계산의 기준으로 쓴다.


class GetMobileHomeUsecase:
    """모바일 홈 화면 한 장을 만든다."""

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
        # kWh 산식은 여기서 정하지 않는다 — 그 조회가 낸 재료를 이 판정에 넘겨 받는다.
        self.savings_estimate_service = savings_estimate_service
        self.clock = clock

    def execute(self, *, session: MobileSession) -> MobileHomeResult:
        """모바일 홈 화면 한 장을 만든다.

        1. `StoreQueries.get_store_status_snapshot` 으로 매장 대표 스냅샷을 읽는다.
        2. 없으면 도메인 에러로 승격한다.
        3. `StoreQueries.list_store_aircon_snapshots` 로 에어컨별 최신 리딩을 읽는다.
        4. 시각을 한 번만 읽어 아래 판정 전부에 같은 값을 내린다.
        5. 화면 규칙 넷을 판정한다 — 자동제어·신선도·쾌적도, 그리고 그 셋을 받아 알림 하나.
        6. `InsightsQueries` + `SavingsEstimateService` 로 절감 조각을 만든다.
        7. `MobileHomeResult` 로 옮겨 담는다.

        Args:
            session: 어느 매장 홈인지를 정한다. `store_id` 만 쓴다.
        Returns:
            홈 화면 한 장. `quick_alert` 은 띄울 것이 없으면 빈다.
        Raises:
            AppException: 스냅샷이 없으면 `MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND`.
        """
        # 1·2 매장 대표 스냅샷을 읽고, 없으면 이 채널의 코드로 승격한다.
        snapshot = self.store_queries.get_store_status_snapshot(session.store_id)
        if snapshot is None:
            raise AppException(MobileErrorCode.MOBILE_SETTINGS_NOT_FOUND)

        # 3 에어컨별 최신 리딩. 헤드라인 온습도와 에어컨 타일이 같은 출처를 쓰게 하는 조회다.
        aircon_snapshots = self.store_queries.list_store_aircon_snapshots(session.store_id)

        # 4 시각을 한 번만 읽어 아래 판정 전부에 같은 값을 내린다. 각자 읽으면 한 응답
        #   안에서 freshness 와 에어컨 stale 판정이 다른 시각을 기준으로 갈릴 수 있다.
        server_time = self.clock()

        # 5 화면 규칙 넷. 앞의 셋을 판정하고, 그 결과를 받아 알림 하나를 고른다.
        rep_temperature_c, rep_humidity_percent = self._representative_reading(aircon_snapshots, server_time)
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

        # 6·7 절감 조각을 만들고(세 번째 포트가 열리는 유일한 자리다) 조립해 낸다.
        return MobileHomeResult(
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
            aircons=self._aircons(aircon_snapshots, snapshot, automation.status, server_time),
            server_time=server_time.isoformat(),
        )

    def _automation(self, snapshot: StoreStatusSnapshotView) -> AutomationResult:
        """자동제어 상태와 라벨을 판정한다 — 중지 요청이 반영 상태보다 앞선다."""
        if snapshot.pause_reflected_at is not None:
            return AutomationResult(
                status="paused",
                label="자동제어 중지 요청 반영",
                pause_reflected_at=snapshot.pause_reflected_at.isoformat(),
            )
        if not snapshot.store_status.is_controllable or not snapshot.active_policy_exists:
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
        if age_seconds <= FRESHNESS_DELAYED_AFTER.total_seconds():
            status = "fresh"
            message = None
        elif age_seconds <= FRESHNESS_STALE_AFTER.total_seconds():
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
        aircon_snapshots: list[StoreAirconSnapshotView],
        server_time: datetime,
    ) -> tuple[float | None, float | None]:
        """헤드라인 온습도 — 가장 최근 수신된 에어컨의 값.

        허브 경로(미페어 센서)로 폴백하지 않는다 — 폴백하면 타일이 `--` 인데 헤드라인만
        숫자가 떠 화면이 자기모순에 빠진다.
        """
        freshest: StoreAirconSnapshotView | None = None
        for aircon in aircon_snapshots:
            if self._reading_is_stale(aircon.latest_sensor_seen_at, server_time):
                continue
            if freshest is None or aircon.latest_sensor_seen_at > freshest.latest_sensor_seen_at:
                freshest = aircon
        if freshest is None:
            return None, None
        return freshest.latest_temperature_c, freshest.latest_humidity_percent

    def _reading_is_stale(self, seen_at: datetime | None, server_time: datetime) -> bool:
        """리딩 없음 또는 마지막 수신이 컷(10분) 이상 지난 경우 stale.

        View 원시값(집계된 `latest_sensor_seen_at`)이라 엔티티를 못 세운다 —
        `SensorReading.judge_stale` 이 그 자리를 위한 것이다.
        """
        return SensorReading.judge_stale(seen_at, server_time, stale_after=AIRCON_READING_STALE_AFTER)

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

    def _aircons(
        self,
        aircon_snapshots: list[StoreAirconSnapshotView],
        snapshot: StoreStatusSnapshotView,
        automation_status: AutomationStatus,
        server_time: datetime,
    ) -> list[AirconResult]:
        """에어컨별 상태 타일을 만든다.

        끊긴 에어컨은 온도/습도를 비우되 마지막 수신 시각은 그대로 낸다 — 과거 리딩이
        현재처럼 위장되지 않게 하면서, 언제까지 살아 있었나는 사실이므로 숨기지 않는다.
        """
        payloads = []
        for aircon in aircon_snapshots:
            stale = self._reading_is_stale(aircon.latest_sensor_seen_at, server_time)
            temperature_c = None if stale else aircon.latest_temperature_c
            payloads.append(
                AirconResult(
                    id=aircon.aircon_id,
                    name=aircon.aircon_name,
                    temperature_c=temperature_c,
                    humidity_percent=None if stale else aircon.latest_humidity_percent,
                    comfort_status=self._comfort_status(temperature_c, snapshot),
                    automation_status=automation_status,
                    last_sensor_seen_at=self._iso_or_none(aircon.latest_sensor_seen_at),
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
        """절감 조각을 만든다 — 세 번째 포트를 여는 유일한 자리라 갈라 뒀다."""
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
