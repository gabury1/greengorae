"""센서 리포트 처리 서비스.

목적: MQTT로 수신한 센서 리포트를 받아 DB에 영속화하는 인바운드 처리를 조율한다.
핵심 책임:
  - 허브/노드 자동등록(upsert) 위임 → 최초 수신 시 디바이스 레코드 생성.
  - 측정값이 있으면 도메인 시계열 public.sensor_readings에 저장.
    IR 헬스 리포트(온도 없음)는 시계열 스킵.
  - 수신 원본은 **구조화 로그(로키)로만 남는다** — 2026-08-03 에 `runtime.sensor_reports`
    테이블과 그 조회 슬롯을 걷었다. 걷은 근거는 세 층 실측이었다: 컨테이너 stdout 7일에서
    `GET /` 63,738건 중 `/devices/reports` 0건 · `greengorae-dashboard` 레포에 참조 없음 ·
    앱 안 다른 소비자 없음. 그 자리를 정본으로 다시 세우는 것은 백로그 I 다.
주요 협력자: TelemetryRepository(driven 포트, 시계열 저장), DeviceRegistrationService(동레이어
  서비스, 허브/노드 upsert), SensorReport(수신 계약). 실제 인프라는 전부 포트 뒤에 있다.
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
    """센서 리포트 도메인 서비스. MQTT 리포트 수신 → 자동등록 → 시계열 적재."""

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
            0. 수신 원본을 구조화 로그로 남긴다 (로키 — DB 원장은 2026-08-03 에 걷었다)
            1. 허브/노드 자동등록 (upsert — 없으면 생성, 있으면 last_seen 갱신)
            2. public.sensor_readings 저장 (대시보드/알고리즘이 읽는 도메인 테이블)
               — 측정값(temperature) 있는 리포트만. IR 헬스 리포트는 스킵.
               — 자동등록 실패로 node UUID를 모르면 스킵 (원본은 0의 로그에 남는다).
        """
        _reading = {
            "hub_id": report.hub_id,
            "node_id": report.node_id,
        }
        # 필드별 None 가드: 센서마다 실을 수 있는 측정치가 달라 있는 값만 페이로드에 넣는다.
        #
        # ⚠️ **이 페이로드가 이제 수신 원본의 유일한 사본이다**(2026-08-03). 전에는 같은
        # 리포트가 `runtime.sensor_reports` 에도 통째로 들어갔고 여기엔 일부만 실었는데,
        # 그 테이블을 걷으면서 여기 없는 필드는 **어디에도 안 남는다.** 그래서 계약의
        # 계측 필드를 전부 싣는다 — 새 필드가 `SensorReport` 에 생기면 여기도 늘려라.
        # 세는 명령(레포 루트에서): `grep -Hn "Optional" app/core/ports/contracts/sensor_report.py`
        if report.temperature is not None:
            _reading["temperature_c"] = report.temperature
        if report.humidity is not None:
            _reading["humidity_pct"] = report.humidity
        if report.lux is not None:
            _reading["lux"] = report.lux
        if report.battery_voltage is not None:
            _reading["battery_voltage"] = report.battery_voltage
        # ⚠️ 전 판본은 BLE 값을 `rssi` 라는 이름으로 실었다. WiFi 도 함께 싣게 되면서 그
        # 이름이 거짓이 되므로 갈랐다 — 그 키를 프로그램으로 쿼리하는 곳이 없음을 확인하고
        # 골랐다(`greengorae-dashboard` 레포 · `tm-loki-logs` 스킬 프리셋 · `docs/` 실측
        # 2026-08-03. `docs/database/*` 의 `rssi` 는 DB 컬럼이라 이 키와 무관하다).
        if report.ble_rssi is not None:
            _reading["ble_rssi"] = report.ble_rssi
        if report.wifi_rssi is not None:
            _reading["wifi_rssi"] = report.wifi_rssi
        if report.free_heap is not None:
            _reading["free_heap"] = report.free_heap
        if report.uptime_ms is not None:
            _reading["uptime_ms"] = report.uptime_ms
        if report.seq is not None:
            _reading["seq"] = report.seq
        if report.reset_anomaly is not None:
            _reading["reset_anomaly"] = report.reset_anomaly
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
            # 자동등록 실패는 치명적이지 않음 — 원본은 위 로그로 남고, node만 미상 처리.
            logger.warning("device auto-registration failed: %s", e)
        # 2. 도메인 시계열 저장 (public)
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
                # 포트가 엔티티를 그대로 받으므로(C 슬롯 `create`) 원시값으로 되돌리는
                # 변환은 없다. 전에는 다섯 스칼라로 풀어 넘겨 엔티티가 만든 `id`·
                # `created_at` 이 버려졌다.
                reading = SensorReading.record(
                    node_id=node.id,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    extra=extra,
                    measured_at=report.timestamp,
                    now=now,
                )
                # 반환되는 "저장된 엔티티"를 쓰는 자리는 오늘 없다 — 이 경로는 적재만
                # 하고 끝난다. 계약이 반환하는 이유는 정본 C 슬롯이라서다(포트 참조).
                self.repo.create(reading)
            except Exception:
                # public 쓰기 실패를 삼킨다: 시계열 유실이 리포트 수신 파이프라인 전체를
                # 멈추게 하면 안 된다.
                # ⚠️ **삼킴의 대가가 2026-08-03 에 커졌다.** 전에는 "원본이 runtime 에 이미
                # 저장됐다"가 근거였는데 그 테이블을 걷었다. 이제 되찾을 원장은 **로키뿐**이고
                # 보존이 30일이다(백로그 H). 즉 30일이 지나면 이 삼킴은 되찾을 수 없는
                # 유실이다. 여기 새 실패 모드를 더할 때 그 값이 이 유실을 넘는지 다시 재라.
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
