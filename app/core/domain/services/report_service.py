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
            2. runtime.sensor_reports 저장 (수신 원본)
            3. public.sensor_readings 저장 (대시보드/알고리즘이 읽는 도메인 테이블)
               — 측정값(temperature) 있는 리포트만. IR 헬스 리포트는 스킵.
               — 자동등록 실패로 node UUID를 모르면 스킵 (runtime엔 남는다).
        """
        _reading = {
            "hub_id": report.hub_id,
            "node_id": report.node_id,
        }
        if report.temperature is not None:
            _reading["temperature_c"] = report.temperature
        if report.humidity is not None:
            _reading["humidity_pct"] = report.humidity
        if report.ble_rssi is not None:
            _reading["rssi"] = report.ble_rssi
        # IR 노드는 아래 public 기록(temperature 게이트)을 타지 않아 extra에 안 남는다.
        # 로그가 유일한 보존처라 여기 싣는다 — seq 갭=수신유실(RF), seq 리셋=전원차단,
        # reset_anomaly=brownout 의심. 셋을 못 가르면 급사 원인을 원격에서 못 좁힌다.
        if report.seq is not None:
            _reading["seq"] = report.seq
        if report.reset_anomaly is not None:
            _reading["reset_anomaly"] = report.reset_anomaly
        # 온도 유무로 이벤트명 분기: IR 생존신호는 센서리딩이 아니라 노드 상태라 의미 분리.
        _event = "sensor_reading" if report.temperature is not None else "node_status"
        logger.info("센서 수신", extra={"_obs": {
            "event": _event, "log_group": "telemetry",
            "payload": _reading,
        }})
        # 1. 디바이스 자동등록 (MQTT 최초 수신 시 DB에 허브/노드 레코드 생성)
        node = None
        if self._device_registration:
            try:
                self._device_registration.upsert_hub(report.hub_id)
                node = self._device_registration.upsert_node(report.hub_id, report.node_id, report.node_type)
            except Exception as e:
                logger.warning("device auto-registration failed: %s", e)
        # 2. 수신 원본 저장 (runtime)
        self.repo.save_report(report)
        # 3. 도메인 시계열 저장 (public)
        if node is not None and report.temperature is not None:
            extra = {}
            if report.lux is not None:
                extra["illuminance_lux"] = report.lux
            if report.seq is not None:
                extra["seq"] = report.seq
            if report.reset_anomaly is not None:
                extra["reset_anomaly"] = report.reset_anomaly
            try:
                self.repo.save_sensor_reading(
                    node_id=node.id,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    extra=extra or None,
                    measured_at=report.timestamp,
                )
            except Exception:
                logger.exception("public sensor_readings write failed", extra={"_obs": {
                    "event": "sensor_readings_save_failed", "log_group": "telemetry",
                    "payload": {
                        "node_id": report.node_id,
                        "hub_id": report.hub_id,
                        "temperature_c": report.temperature,
                    },
                }})

    def get_history(self, limit: int = 100):
        """최근 센서 리포트 이력을 조회한다."""
        return self.repo.get_reports(limit)

    def get_latest_hub(self):
        """가장 최근 허브 리포트를 반환한다."""
        return self.repo.get_latest_report()

    def get_latest_sensors(self):
        """노드별 최신 센서 데이터를 반환한다."""
        return self.repo.get_latest_by_node()
