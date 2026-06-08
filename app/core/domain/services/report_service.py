from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.ports.models import SensorReport
from app.core.ports.repository import SensorRepository

if TYPE_CHECKING:
    from app.core.domain.services.device_registration_service import DeviceRegistrationService

logger = logging.getLogger(__name__)


class ReportService:
    """센서 리포트 도메인 서비스. MQTT 리포트 저장 및 조회를 담당한다."""

    def __init__(self, repo: SensorRepository, device_registration: DeviceRegistrationService | None = None):
        self.repo = repo
        self._device_registration = device_registration

    def process_report(self, report: SensorReport):
        """MQTT에서 수신한 센서 리포트를 DB에 저장한다.

        실행 흐름:
            1. 허브/노드 자동등록 (upsert — 없으면 생성, 있으면 last_seen 갱신)
            2. 센서 데이터 저장
        """
        # 1. 디바이스 자동등록 (MQTT 최초 수신 시 DB에 허브/노드 레코드 생성)
        if self._device_registration:
            try:
                self._device_registration.upsert_hub(report.hub_id)
                self._device_registration.upsert_node(report.hub_id, report.node_id, report.node_type)
            except Exception as e:
                logger.warning("device auto-registration failed: %s", e)
        # 2. 센서 데이터 저장
        self.repo.save_report(report)

    def get_history(self, limit: int = 100):
        """최근 센서 리포트 이력을 조회한다."""
        return self.repo.get_reports(limit)

    def get_latest_hub(self):
        """가장 최근 허브 리포트를 반환한다."""
        return self.repo.get_latest_report()

    def get_latest_sensors(self):
        """노드별 최신 센서 데이터를 반환한다."""
        return self.repo.get_latest_by_node()
