"""센서 리포트 처리 서비스.

목적: MQTT로 수신한 센서 리포트를 받아 DB에 영속화하는 인바운드 처리를 조율한다.
핵심 책임:
  - 허브/노드 자동등록(upsert) 위임 → 최초 수신 시 디바이스 레코드 생성.
  - 수신 원본을 runtime.sensor_reports에, 측정값이 있으면 도메인 시계열
    public.sensor_readings에 저장. IR 헬스 리포트(온도 없음)는 시계열 스킵.
  - 수신 이력 조회 제공.
주요 협력자: TelemetryRepository(driven 포트, 저장·조회), DeviceRegistrationService(동레이어
  서비스, 허브/노드 upsert), SensorReport(도메인 값객체). 실제 인프라는 전부 포트 뒤에 있다.
"""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING

from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.ports.contracts.sensor_report import SensorReport
from app.core.ports.repositories.telemetry_repository import TelemetryRepository

if TYPE_CHECKING:
    from app.core.domain.services.device.device_registration_service import DeviceRegistrationService

logger = logging.getLogger(__name__)


class ReportService:
    """센서 리포트 도메인 서비스. MQTT 리포트 저장 및 조회를 담당한다."""

    def __init__(
        self,
        repo: TelemetryRepository,
        device_registration: DeviceRegistrationService,
    ):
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
        # 필드별 None 가드: 센서마다 실을 수 있는 측정치가 달라 있는 값만 페이로드에 넣는다.
        if report.temperature is not None:
            _reading["temperature_c"] = report.temperature
        if report.humidity is not None:
            _reading["humidity_pct"] = report.humidity
        if report.ble_rssi is not None:
            _reading["rssi"] = report.ble_rssi
        # 온도 유무로 이벤트명 분기: IR 생존신호는 센서리딩이 아니라 노드 상태라 의미 분리.
        _event = "sensor_reading" if report.temperature is not None else "node_status"
        logger.info(
            "센서 수신",
            extra={
                "_obs": {
                    "event": _event,
                    "log_group": "telemetry",
                    "payload": _reading,
                }
            },
        )
        # 1. 디바이스 자동등록 (MQTT 최초 수신 시 DB에 허브/노드 레코드 생성)
        #    시각은 이 execute 에서 **한 번만** 읽어 아래까지 내린다(clock 규약 §2).
        #    전에는 자동등록이 시각을 안 받고 센서리딩만 따로 벽시계를 읽었다.
        now = datetime.now(timezone.utc)
        node = None
        try:
            self._device_registration.upsert_hub(report.hub_id, now=now)
            node = self._device_registration.upsert_node(
                report.hub_id,
                report.node_id,
                report.node_type,
                now=now,
            )
        except Exception as e:
            # 자동등록 실패는 치명적이지 않음 — 원본은 아래 runtime 저장으로 보존, node만 미상 처리.
            logger.warning("device auto-registration failed: %s", e)
        # 2. 수신 원본 저장 (runtime)
        self.repo.save_report(report)
        # 3. 도메인 시계열 저장 (public)
        #    node UUID를 알고(자동등록 성공) 온도가 있을 때만 — 대시보드/알고리즘이 읽는 정규 테이블.
        if node is not None and report.temperature is not None:
            extra = {}
            if report.lux is not None:
                extra["illuminance_lux"] = report.lux
            if report.seq is not None:
                extra["seq"] = report.seq
            if report.reset_anomaly is not None:
                extra["reset_anomaly"] = report.reset_anomaly
            try:
                # 값 규칙(습도 범위·extra 정규화)은 엔티티가 진다 — 여기서는 조립만 한다.
                # 원시값으로 되돌려 넘기는 이유는 저장소 포트 시그니처를 아직 안 바꿨기
                # 때문이다(배선 전환에서 포트가 엔티티를 직접 받게 되면 이 변환은 걷는다).
                reading = SensorReading.record(
                    node_id=node.id,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    extra=extra,
                    measured_at=report.timestamp,
                    now=now,
                )
                self.repo.save_sensor_reading(
                    node_id=reading.node_id,
                    temperature=float(reading.temperature),
                    humidity=float(reading.humidity) if reading.humidity is not None else None,
                    extra=reading.extra,
                    measured_at=reading.measured_at,
                )
            except Exception:
                # public 쓰기 실패를 삼킨다: 원본(runtime)은 이미 저장됐고, 시계열 유실이
                # 리포트 수신 파이프라인 전체를 멈추게 하면 안 된다. 감사 로그만 남긴다.
                logger.exception(
                    "public sensor_readings write failed",
                    extra={
                        "_obs": {
                            "event": "sensor_readings_save_failed",
                            "log_group": "telemetry",
                            "payload": {
                                "node_id": report.node_id,
                                "hub_id": report.hub_id,
                                "temperature_c": report.temperature,
                            },
                        }
                    },
                )

    def get_history(self, limit: int = 100):
        """최근 센서 리포트 이력을 조회한다."""
        return self.repo.get_reports(limit)
