"""저장 워커 · Usecase — 큐에서 꺼낸 허브 보고 묶음 하나를 차례대로 저장한다.

이름의 「보고(Report)」는 수신 계약(`ReportBatch` · `ReportItem`)과 같은 뜻으로, 허브가 보낸 것
전부다 — 센서 보고 · hub_status · whitelist · ACK. 한 통에 종류가 섞여 오고 통은 전부 저장된
뒤에만 지우므로, 종류마다 usecase 를 나누지 않고 여기서 차례를 한 번에 진다.

부품은 Usecase 이고 규율도 같다. `app/core/application/` 은 WAS 몫만 두므로 별도 프로세스의
usecase 는 그 진입점 패키지에 산다. 어댑터를 모르는 것은 import-linter
「저장 워커 usecase 는 어댑터를 모른다」가, 시계 주입은 `test_clock_injection_convention.py` 가 잰다.
"""

from dataclasses import dataclass
from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.core.domain.services import DeviceAssignmentService, ReportService
from app.core.ports.contracts.sensor_report import SensorReport


@dataclass(frozen=True)
class WhitelistItem:
    hub_mac: str
    report: dict
    received_at: datetime


@dataclass(frozen=True)
class AckItem:
    hub_mac: str
    cmd_id: int
    success: bool


@dataclass(frozen=True)
class IngestBatch:
    """큐 한 번에서 꺼낸 원문을 종류별로 가른 것. 가르기는 `report_parser.py:ReportParser` 가 한다."""

    hub_statuses: list[str]
    whitelists: list[WhitelistItem]
    reports: list[SensorReport]
    acks: list[AckItem]


@dataclass(frozen=True)
class StoreBatchResult:
    reports: int  # 저장으로 넘긴 보고 수
    rejected: int  # 대장이 거부한 hub_status 수
    inserted: int  # 실제로 넣은 리딩 수(대장 거부 · 값 규칙에 걸린 보고는 빠진다)


class StoreReportBatchUsecase:
    """저장 워커 유즈케이스. 부르는 쪽은 HTTP 라우터가 아니라 저장 워커의 큐 consumer 다."""

    def __init__(
        self,
        report_service: ReportService,
        device_assignment: DeviceAssignmentService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.report_service = report_service
        self.device_assignment = device_assignment
        self.clock = clock

    def execute(self, batch: IngestBatch) -> StoreBatchResult:
        """묶음 하나를 hub_status → 보고 차례로 저장한다.

        1. hub_status — `upsert_hubs` 한 번. 같은 허브가 여럿이어도 한 번만 잰다. 대장이 거부한
           허브의 사유는 도메인 서비스가 `device_announce_rejected` 로 남기고, 여기서는 센다
        2. 보고 — `process_reports` 한 번. 묶음 하나가 트랜잭션 하나다
        3. whitelist · ACK — 묶음에 실려 오지만 아직 부르지 않는다(ACK 떼기 걸음이 채운다)

        **삼키지 않는다.** DB 오류가 여기서 올라가야 consumer 가 큐에서 지우지 않고, 멈춤을
        기다릴지 한 건씩 다시 넣을지 정한다.

        Args:
            batch: 종류별로 가른 묶음.
        Returns:
            넘긴 보고 수 · 거부된 hub_status 수 · 넣은 리딩 수.
        Raises:
            저장 중 난 예외는 그대로 올라간다.
        """
        now = self.clock()

        # 1 hub_status
        rejected = 0
        if batch.hub_statuses:
            hub_macs = list(dict.fromkeys(batch.hub_statuses))
            rejected = len(hub_macs) - len(self.device_assignment.upsert_hubs(hub_macs, now=now))

        # 2 보고
        inserted = self.report_service.process_reports(batch.reports, now=now) if batch.reports else 0

        # 3 whitelist · ACK — 다음 걸음.
        return StoreBatchResult(reports=len(batch.reports), rejected=rejected, inserted=inserted)
