"""domain · Service — 들어온 센서 리포트에서 무엇을 남기고 무엇을 버릴 것인가."""

from __future__ import annotations

import logging
from datetime import datetime, timezone
from typing import TYPE_CHECKING
from uuid import UUID

from app.core.domain.models.device.aircon import Aircon
from app.core.domain.models.device.hub import Hub
from app.core.domain.models.device.node import Node
from app.core.domain.models.telemetry.sensor_reading import SensorReading
from app.core.domain.services.device.device_assignment_service import ReportedPair
from app.core.ports.contracts.sensor_report import SensorReport
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.store_scope import ANY_STORE
from app.core.ports.repositories.telemetry_repository import TelemetryRepository
from app.core.ports.unit_of_work import UnitOfWork

if TYPE_CHECKING:
    from app.core.domain.services.device.device_assignment_service import DeviceAssignmentService

logger = logging.getLogger(__name__)


class ReportService:
    """센서 리포트 도메인 서비스. MQTT 리포트 수신 → 자동등록 → 시계열 적재."""

    def __init__(
        self,
        telemetry_repository: TelemetryRepository,
        device_assignment: DeviceAssignmentService,
        aircon_repository: AirconRepository,
        unit_of_work: UnitOfWork,
    ):
        self.telemetry_repository = telemetry_repository
        self.device_assignment = device_assignment
        self.aircon_repository = aircon_repository
        self.unit_of_work = unit_of_work

    def process_report(self, report: SensorReport):
        """MQTT에서 수신한 센서 리포트를 DB에 저장한다.

        실행 흐름:
            1. 허브/노드 자동등록 (upsert — 없으면 생성, 있으면 last_seen 갱신)
            2. 지금 노드가 속한 존을 푼다 — 자동등록이 노드를 내줬을 때만
            3. 수신 원본을 구조화 로그로 남긴다 (로키 — DB 원장은 없다)
               — 허브의 매장과 2의 존을 함께 싣는다. 모르면 null.
               — 자동등록이 실패하거나 거부돼도 한 줄은 찍는다 (두 칸 null).
            4. public.sensor_readings 저장 (대시보드/알고리즘이 읽는 도메인 테이블)
               — 측정값(temperature) 있는 리포트만. IR 헬스 리포트는 스킵.
               — 자동등록 실패로 node UUID를 모르면 스킵 (원본은 3의 로그에 남는다).
               — 2의 존을 함께 적는다. 모르면 비우고 저장은 한다.

        1~4 는 트랜잭션 하나다. 4 가 DB 에서 실패하면 1 의 쓰기도 되감기고, 실패는
        삼켜 로그로 남긴다 — 수신 루프는 안 죽는다.
        """
        _reading = self._receipt_payload(report)
        # 시각은 여기서 **한 번만** 읽어 아래까지 내린다(clock 규약 §2) — 자동등록과
        # 센서리딩이 각자 벽시계를 읽으면 같은 리포트가 두 시각으로 갈린다.
        now = datetime.now(timezone.utc)
        reading = None
        # 보고 한 건 = 트랜잭션 하나. 읽기(대장 확인 둘 · 에어컨)와 쓰기(허브 · 노드 · 리딩)가
        # 한 세션 위에서 돌고 커밋은 끝에 한 번이다. 리딩 저장이 DB 에서 실패하면 그 예외가
        # 경계까지 올라가 허브 · 노드 갱신도 함께 되감긴다 — 반쯤 들어간 보고가 남지 않는다.
        # 이 블록 안에서는 네트워크를 부르지 않는다(로그는 큐에 넣기만 한다).
        try:
            with self.unit_of_work:
                # 1. 디바이스 자동등록 (MQTT 최초 수신 시 DB에 허브/노드 레코드 생성)
                hub, node = self._register(report, now=now)
                # 2. 존 풀이 — 실패를 따로 삼킨다. 리딩 저장과 묶으면 조회 실패가 저장까지 막는다.
                #    매장도 노드까지 받아들인 보고에만 싣는다. 허브는 지났어도 노드가 거부된
                #    보고는 그 매장의 기록이 아니다.
                store_id = hub.store_id if hub is not None and node is not None else None
                zone_id = self._zone_of(hub, node, report) if node is not None else None
                _reading["store_id"] = str(store_id) if store_id is not None else None
                _reading["zone_id"] = str(zone_id) if zone_id is not None else None
                # 3. 수신 로그 — 자동등록과 존 풀이 뒤라 매장·존을 싣는다. 둘 다 예외를
                #    삼키므로 이 줄은 등록이 실패하거나 거부돼도 보고마다 정확히 한 번 찍힌다.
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
                # 4. 도메인 시계열 저장 (public)
                #    node UUID를 알고(자동등록 성공) 온도가 있을 때만 — 대시보드/알고리즘이
                #    읽는 정규 테이블.
                if node is not None and report.temperature is not None:
                    reading = self._reading_of(report, node_id=node.id, zone_id=zone_id, now=now)
                if reading is not None:
                    # 반환되는 "저장된 엔티티"를 쓰는 자리는 오늘 없다 — 이 경로는 적재만
                    # 하고 끝난다. 계약이 반환하는 이유는 정본 C 슬롯이라서다(포트 참조).
                    self.telemetry_repository.create(reading)
        except Exception:
            # public 쓰기 실패를 삼킨다: 시계열 유실이 리포트 수신 파이프라인 전체를
            # 멈추게 하면 안 된다. 경계가 이미 되감았으므로 이 보고의 허브 · 노드 갱신도
            # 남지 않았다.
            # NOTE **삼킴의 대가를 재고 있어라.** 되찾을 원장은 **로키뿐**이고 보존이
            # 30일이다(백로그 H). 즉 30일이 지나면 이 삼킴은 되찾을 수 없는 유실이다.
            # 여기 새 실패 모드를 더할 때 그 값이 이 유실을 넘는지 다시 재라.
            if reading is not None:
                self._log_save_failed(report)
            else:
                # 리딩을 쓰려던 보고가 아니다 — 자동등록 쪽 DB 실패가 경계에서 되감긴 것이다.
                # 사유는 `_register` 의 warning 이 이미 남겼다.
                logger.warning("report transaction rolled back", exc_info=True)

    def process_reports(self, reports: list[SensorReport], *, now: datetime) -> int:
        """`process_report` 의 묶음판 — 묶음 하나 · 트랜잭션 하나 · 문장 다섯. 넣은 리딩 수를 준다.

        판정과 로그는 단건과 같다. 보고마다 수신 로그 한 줄(`sensor_reading` · `node_status`)을
        남기고, 대장 거부 · 소속 어긋남인 보고는 리딩 없이 지나가며, 값 규칙(습도 범위 등)에
        걸린 리딩은 `sensor_readings_save_failed` 를 남기고 뺀다.

        **DB 오류는 삼키지 않는다.** 단건은 보고 하나를 버리고 계속하지만, 묶음에서 삼키면 DB 가
        멈춘 동안 받은 통이 지워진다. 트랜잭션이 되감기고 예외가 부르는 쪽(저장 워커)으로 간다 —
        멈춤을 기다릴지 한 건씩 다시 넣을지는 거기서 정한다.

        시각은 부르는 쪽이 한 번 읽어 넘긴다(clock 규약 §2).
        """
        if not reports:
            return 0
        pairs = [ReportedPair(report.hub_id, report.node_id, report.node_type) for report in reports]
        with self.unit_of_work:
            registered = self.device_assignment.upsert_many(pairs, now=now)
            aircons = self._aircons_of([result for result in registered.values() if result is not None])
            readings: list[SensorReading] = []
            for report, pair in zip(reports, pairs, strict=True):
                result = registered[pair]
                if result is None:
                    # 단건 `_register` 가 삼키며 남기는 줄과 같은 자리다. 사유는 대장 관문 · 소속 판정이 이미 남겼다.
                    logger.warning(
                        "device auto-registration failed: hub=%s node=%s", pair.hub_mac, pair.node_mac
                    )
                    hub, node = None, None
                else:
                    hub, node = result
                zone_id = self._zone_from(hub, node, aircons)
                payload = self._receipt_payload(report)
                store_id = hub.store_id if hub is not None and node is not None else None
                payload["store_id"] = str(store_id) if store_id is not None else None
                payload["zone_id"] = str(zone_id) if zone_id is not None else None
                logger.info(
                    "센서 수신",
                    extra={
                        "_obs": {
                            "event": "sensor_reading" if report.temperature is not None else "node_status",
                            "log_group": "telemetry",
                            "payload": payload,
                        }
                    },
                )
                if node is not None and report.temperature is not None:
                    reading = self._reading_of(report, node_id=node.id, zone_id=zone_id, now=now)
                    if reading is not None:
                        readings.append(reading)
            if not readings:
                return 0
            inserted = self.telemetry_repository.create_many(readings)
            dropped = len(readings) - inserted
            if dropped > 0:
                # 이미 있는 (노드, 측정 시각)이라 저장소가 버렸다 — 큐가 같은 통을 다시 준 것이다.
                logger.info(
                    "이미 저장된 리딩을 버렸다",
                    extra={
                        "_obs": {
                            "event": "sensor_readings_duplicates_dropped",
                            "log_group": "telemetry",
                            "payload": {"handed": len(readings), "inserted": inserted, "dropped": dropped},
                        }
                    },
                )
            return inserted

    def _aircons_of(self, registered: list[tuple[Hub, Node]]) -> dict[UUID, Aircon]:
        """묶음에 걸린 에어컨을 한 번에 읽는다. 매장에 붙은 허브 · 에어컨에 붙은 노드만 존이 있다."""
        aircon_ids = sorted(
            {
                node.aircon_id
                for hub, node in registered
                if hub.store_id is not None and node.aircon_id is not None
            }
        )
        if not aircon_ids:
            return {}
        return {
            aircon.id: aircon
            for aircon in self.aircon_repository.find_all(store_id=ANY_STORE, ids=aircon_ids)
        }

    @staticmethod
    def _zone_from(hub: Hub | None, node: Node | None, aircons: dict[UUID, Aircon]) -> UUID | None:
        """단건 `_zone_of` 와 같은 판정 — 에어컨이 허브와 같은 매장일 때만 그 존이다."""
        if hub is None or node is None or hub.store_id is None or node.aircon_id is None:
            return None
        aircon = aircons.get(node.aircon_id)
        if aircon is None or aircon.store_id != hub.store_id:
            return None
        return aircon.zone_id

    def _register(self, report: SensorReport, *, now: datetime) -> tuple[Hub | None, Node | None]:
        """보고한 허브 · 노드를 존재 보장한다. 실패하거나 거부되면 둘 다 `None` 이다."""
        try:
            return self.device_assignment.upsert_hub_and_node(
                report.hub_id,
                report.node_id,
                report.node_type,
                now=now,
            )
        except Exception as e:
            # 자동등록 실패는 치명적이지 않음 — 원본은 수신 로그로 남고, node만 미상 처리.
            # NOTE **대장 게이트의 거부도 여기로 온다**(등록 안 된·폐기된 MAC). 그건 고장이
            # 아니라 정상 판정이라 이 warning 만으로는 사유를 못 가린다 — 사유와 MAC 은
            # 도메인 서비스가 `device_announce_rejected` 구조화 로그로 따로 남긴다.
            # 거부는 쓰기 바깥의 판정이라 경계를 되감지 않는다 — 대장을 지난 허브의 갱신은
            # 그대로 커밋된다.
            logger.warning("device auto-registration failed: %s", e)
            return None, None

    def _reading_of(
        self, report: SensorReport, *, node_id: UUID, zone_id: UUID | None, now: datetime
    ) -> SensorReading | None:
        """저장할 리딩 엔티티. 값 규칙에 걸리면 `None` — 실패 로그를 남기고 저장만 건너뛴다.

        값이 틀린 것은 DB 실패가 아니다. 그래서 경계를 되감지 않는다 — 허브 · 노드 갱신은
        남는다.
        """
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
            # 변환은 없다. 스칼라로 풀어 넘기면 엔티티가 만든 `id`·`created_at` 이
            # 버려진다.
            return SensorReading.record(
                node_id=node_id,
                temperature=report.temperature,
                humidity=report.humidity,
                extra=extra,
                measured_at=report.timestamp,
                now=now,
                zone_id=zone_id,
            )
        except Exception:
            self._log_save_failed(report)
            return None

    @staticmethod
    def _receipt_payload(report: SensorReport) -> dict:
        """수신 로그 한 줄의 페이로드 — 단건과 묶음이 같은 것을 싣는다(`store_id` · `zone_id` 는 부르는 쪽이 더한다)."""
        _reading = {
            "hub_id": report.hub_id,
            "node_id": report.node_id,
        }
        # 필드별 None 가드: 센서마다 실을 수 있는 측정치가 달라 있는 값만 페이로드에 넣는다.
        #
        # NOTE **이 페이로드가 수신 원본의 유일한 사본이다.** 여기 없는 필드는 **어디에도
        # 안 남는다.** 그래서 계약의 계측 필드를 전부 싣는다 — 새 필드가 `SensorReport` 에
        # 생기면 여기도 늘려라.
        # 세는 명령(레포 루트에서): `grep -Hn "Optional" app/core/ports/contracts/sensor_report.py`
        if report.temperature is not None:
            _reading["temperature_c"] = report.temperature
        if report.humidity is not None:
            _reading["humidity_pct"] = report.humidity
        if report.lux is not None:
            _reading["lux"] = report.lux
        if report.battery_voltage is not None:
            _reading["battery_voltage"] = report.battery_voltage
        # NOTE BLE 와 WiFi 를 `ble_rssi`/`wifi_rssi` 로 갈라 싣는다. 둘을 `rssi` 한 이름에
        # 합치면 그 이름이 거짓이 된다. 이 키들은 로그 페이로드 키라서 `docs/database/*` 의
        # `rssi` 컬럼과는 무관하다 — 이름을 다시 손댈 때 그 둘을 같은 것으로 세지 마라.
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
        return _reading

    @staticmethod
    def _log_save_failed(report: SensorReport) -> None:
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

    def _zone_of(self, hub: Hub | None, node: Node, report: SensorReport) -> UUID | None:
        """지금 이 노드가 속한 존. 모르면 None — 그래도 리딩은 저장하고 수신 로그도 찍는다.

        리딩이 없는 IR 생존신호도 푼다 — 수신 로그가 존을 싣기 때문이다.

        노드에는 존이 없다. 노드가 물린 에어컨의 존이 곧 노드의 존이다.
        에어컨은 **보고한 허브의 매장** 안에서 찾는다. 저장되는 리딩의 노드는 언제나 그
        허브에 붙어 있고(`announce` 가 소속이 어긋나면 노드를 안 내준다), 페어링된 노드의
        에어컨은 허브와 같은 매장에 있다(`claim_slot` 이 허브 매장 = 에어컨 매장을 건다).
        그래서 이 경계로 걸어도 놓치는 에어컨이 없다. 허브가 매장에 안 붙어 있으면 경계가
        없으니 전역으로 찾지 않고 존을 비운다.

        조회가 실패하면 존을 비우고 warning 을 남긴다 — 귀속을 못 적는 것이 리딩을 잃는
        것보다 싸다. 리딩 저장 실패는 로키 보존(30일)이 지나면 되찾을 수 없다.

        NOTE 이 조회는 보고의 트랜잭션 안에서 돈다. 실패가 DB 쪽이면(커넥션 끊김 등) 그
        트랜잭션이 이미 깨져 뒤의 리딩 저장도 실패하고 보고 전체가 되감긴다 — 존을 비우고
        저장하는 갈래는 DB 밖의 실패에만 남는다.

        NOTE 존을 읽은 뒤 저장 전에 그 존이 지워지면 INSERT 가 FK 에 걸려 그 한 건은
        저장 실패로 삼켜진다. 관리자가 존을 지우는 순간만의 좁은 창이라 받아들였다 —
        FK 위반 때 존을 비워 다시 저장하는 길은 실패 모드를 하나 더 늘린다.
        """
        try:
            if hub is None or hub.store_id is None or node.aircon_id is None:
                return None
            aircon = self.aircon_repository.find(store_id=hub.store_id, aircon_id=node.aircon_id)
            return aircon.zone_id if aircon is not None else None
        except Exception:
            logger.warning(
                "sensor reading zone lookup failed",
                exc_info=True,
                extra={
                    "_obs": {
                        "event": "sensor_reading_zone_lookup_failed",
                        "log_group": "telemetry",
                        "payload": {
                            "node_id": report.node_id,
                            "hub_id": report.hub_id,
                        },
                    }
                },
            )
            return None
