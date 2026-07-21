# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Application · Use Case   [폴더: domain/services]
# 왜 이 레이어인가: 순수 도메인 규칙을 담기보다, MQTT로 들어온 센서 리포트 처리라는
#   유스케이스를 '조율'한다 — 디바이스 자동등록 서비스를 부르고, SensorRepository 포트로
#   원본(runtime)·시계열(public)을 저장하며, 온도 유무로 이벤트를 분기·로깅한다. 저장·I/O가
#   본질(부작용 있음)이고 규칙은 얇으므로 폴더명(domain/services)과 달리 실질은 Use Case다.
# 의존 규칙: 안쪽만 참조 — ports·domain만 import, adapters/fastapi/sqlalchemy 직접 import 금지.
#   실제 I/O는 반드시 포트(SensorRepository) 경유, 구체 구현을 직접 알면 안 됨.
# 경계 점검: ✅ import는 app.core.domain.models(SensorReport)·ports.repository(SensorRepository)와
#   동레이어 domain.services(DeviceRegistrationService, TYPE_CHECKING) + stdlib logging뿐.
#   어댑터/ORM/HTTP 직접 참조 없음. 저장은 전부 self.repo(포트)로만 나가므로 의존 화살표 안쪽 유지.
# ═══════════════════════════════════════════════════════
"""센서 리포트 처리 유스케이스.

목적: MQTT로 수신한 센서 리포트를 받아 DB에 영속화하는 인바운드 유스케이스를 조율한다.
핵심 책임:
  - 허브/노드 자동등록(upsert) 위임 → 최초 수신 시 디바이스 레코드 생성.
  - 수신 원본을 runtime.sensor_reports에, 측정값이 있으면 도메인 시계열
    public.sensor_readings에 저장. IR 헬스 리포트(온도 없음)는 시계열 스킵.
  - 조회 유스케이스(이력/최신 허브/노드별 최신) 제공.
주요 협력자: SensorRepository(driven 포트, 저장·조회), DeviceRegistrationService(동레이어
  서비스, 허브/노드 upsert), SensorReport(도메인 값객체). 실제 인프라는 전부 포트 뒤에 있다.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING

from app.core.domain.models import SensorReport
from app.core.ports.repository import SensorRepository

if TYPE_CHECKING:
    from app.core.domain.services.device_registration_service import DeviceRegistrationService

logger = logging.getLogger(__name__)


class ReportService:
    """센서 리포트 도메인 서비스. MQTT 리포트 저장 및 조회를 담당한다."""

    def __init__(self, repo: SensorRepository, device_registration: DeviceRegistrationService | None = None):
        # device_registration은 선택 의존 — 없으면 자동등록을 건너뛰고 저장만 수행(테스트/부분배선 허용).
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
        node = None
        if self._device_registration:
            try:
                self._device_registration.upsert_hub(report.hub_id)
                node = self._device_registration.upsert_node(report.hub_id, report.node_id, report.node_type)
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
                self.repo.save_sensor_reading(
                    node_id=node.id,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    extra=extra or None,  # 빈 dict면 None으로 — 부가필드 없음을 명시.
                    measured_at=report.timestamp,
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

    def get_latest_hub(self):
        """가장 최근 허브 리포트를 반환한다."""
        return self.repo.get_latest_report()

    def get_latest_sensors(self):
        """노드별 최신 센서 데이터를 반환한다."""
        return self.repo.get_latest_by_node()
