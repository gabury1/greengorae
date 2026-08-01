"""PostgresTelemetryRepository — TelemetryRepository 포트의 Postgres 구현.

센서 원격측정 3테이블(sensor_readings·runtime.sensor_reports·runtime.command_logs)의
쓰기·조회만 진다. 업무 판정은 하지 않는다 — 규칙은 usecase/도메인 서비스가 이미 적용한
뒤 이 저장소를 부르므로, 여기서는 변환과 왕복만 한다.

- 질의는 SQLAlchemy Core `select()`/`insert()`/`update()` 표현식(ORM 엔티티
  `__table__`)으로 짠다 — 손으로 쓴 질의문 없음. `runtime.sensor_reports`·
  `runtime.command_logs`는 `orm/telemetry.py`가 이미 `__table_args__ = {"schema":
  "runtime"}`로 선언해 두어, `__table__`을 쓰면 스키마가 저절로 따라온다.
- Row 매핑은 postgres_device_command_repository.py와 이 파일이 함께 쓰는 row_converters를 그대로 import한다
  (사본 금지 — 저장소마다 타임존 처리가 갈리는 것을 막기 위함, row_converters.py 상단 경고 참조).
- 슬롯 이름은 배치표 §8 정본이다 — C `create`(sensor_readings) · 원자 `issue`/`settle`
  (runtime.command_logs). `save_report`(runtime.sensor_reports)만 옛 이름이고, 그 근거는
  포트 docstring 에 있다(엔티티가 없어 C 계약을 못 만족 · 미해결②).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import Text, cast, exists, func, insert, select, update
from sqlalchemy.engine import Engine, RowMapping

from app.common.error import AppException, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.device import HubRow, NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.telemetry import (
    CommandLogRow,
    SensorReadingRow,
    SensorReportRow,
)
from app.core.adapters.outbound.persistence.row_converters import (
    _float,
    _float_or_none,
    _iso_or_none,
    _to_utc,
)
from app.core.domain.models import CommandLog, SensorReading, SensorReportRecord
from app.core.ports.contracts.dashboard import SensorReadingLogView
from app.core.ports.contracts.sensor_report import SensorReport
from app.core.ports.repositories.telemetry_repository import (
    CommandLogOutcome,
    TelemetryRepository,
)


class PostgresTelemetryRepository(TelemetryRepository):
    def __init__(self, engine: Engine):
        # 엔진은 container.py가 프로세스 단일 인스턴스로 만들어 주입한다 — 자원은
        # 컨테이너가 소유한다(부품 공통 규칙 §② 조립하기 전에 — Container).
        self.engine = engine

    def create(self, reading: SensorReading) -> SensorReading:
        """C 슬롯 — 엔티티를 받아 저장하고 RETURNING 행으로 다시 세워 돌려준다.

        ⚠️ **고빈도 경로에 `RETURNING` 을 얹었다. 비용을 실측했다.**
        per-op 교차(한 op 단위로 arm 을 번갈아 돌려 드리프트를 상쇄, arm 당 n=1500,
        같은 실 DB·같은 노드, warmup 200)로 두 arm 을 비교했다 —
        A = 지금 코드(RETURNING + 엔티티 재구성), B = 구 계약과 같은 모양(맨 INSERT).
        독립 2회: **+556µs/op (+13.7%)**, **+624µs/op (+15.4%)** (median 기준,
        B 의 median 이 4.0~4.1ms 인 박스다). 리포트 주기 30초
        (`common/config.py` 의 오프라인 임계가 "실펌웨어 30s×3"으로 그 값을 못박는다)
        → 노드당 0.0333건/s 이므로 환산하면 **노드당 약 20µs/s** 다.

        **"쟀다"와 "안 쟀다"를 구별해 적는다.**
        · 잰 것: 위 두 수치. 재현 스크립트는 레포에 남기지 않았다(일회성 벤치라
          `scripts/` 에 들이지 않았다) — 다시 재려면 같은 모양으로 다시 짜야 한다.
        · **안 잰 것**: 프로덕션 부하에서의 영향. 위는 유휴 상태의 한 프로세스가
          직렬로 때린 수치이고 커넥션 경합·WAL 압력은 안 봤다.
        · ⚠️ **절대값은 이 박스 것이다.** 비율(+14~15%)이 옮겨 다니는 부분이고
          µs 값은 아니다. 다른 박스에서 잰 수치를 이 줄과 맞춰 보려 하지 마라.

        그 비용을 산 것: ① 저장되는 `id` 가 엔티티의 것이 된다(전에는 여기서
        `uuid7()` 을 한 번 더 불러 엔티티가 만든 식별자를 버렸다 — 두 식별자가 같다는
        보장이 계약에 없었다) ② `created_at` 이 앱 시계로 통일된다(포트 docstring 의
        (a)(b)(c) 판정) ③ 반환이 **저장된 값**이라 정본이 하나가 된다.

        **엔티티 재구성은 트랜잭션 밖**이다(피드백 저장소와 같은 모양) — 안에서 하면
        pydantic 검증 실패가 커밋을 되돌려, 실제로는 잘 들어간 행을 유실로 만든다.
        지금은 반대로 **행은 남고 예외만 호출부로 올라간다**. 호출부는 그 예외를
        삼키므로(`ReportService.process_report`) 그 경우 로그의 "write failed" 가
        사실과 어긋날 수 있다 — 좁혔지만 안 닫혔다. 남은 창은 이 한 줄이다.
        """
        sensor_readings = SensorReadingRow.__table__
        with self.engine.begin() as conn:
            row = (
                conn.execute(
                    insert(sensor_readings)
                    .values(
                        # 식별자는 엔티티가 들고 온다(`SensorReading.record` 의 uuid7).
                        id=reading.id,
                        node_id=reading.node_id,
                        temperature=reading.temperature,
                        humidity=reading.humidity,
                        # extra는 JSONB 컬럼(orm/telemetry.py) — dict를 그대로 넘기면 드라이버가
                        # json 직렬화를 진다(구 코드의 수동 json.dumps + cast(jsonb)와 동일 결과).
                        extra=reading.extra,
                        # `_to_utc` 는 여기서 순수 정규화다 — 엔티티가 `measured_at` 을
                        # aware 로 강제하므로(`_reject_naive_measured_at`) `None`/naive
                        # 분기는 도달 불가다. 구 코드의 `or datetime.now(...)` 죽은
                        # 분기는 그래서 걷었다(그때도 `_to_utc` 가 항상 truthy 를 냈다).
                        measured_at=_to_utc(reading.measured_at),
                        # `created_at` 도 엔티티 값이다 — DB 시계가 아니다. 근거(clock
                        # 규약 §4 (a)(b)(c) 판정)는 포트 docstring 에 있다. `server_default
                        # now()` 는 앱을 안 거치는 쓰기(dev_seed·seed-live.sh)의 백스톱으로
                        # 남긴다. 이 `.values()` 키 집합은 산문이 아니라 래칫이 스키마와
                        # 맞댄다 — `tests/unit/test_orm_conventions.py` 의
                        # `_CANON_CRUD_ADAPTERS` C 슬롯(`test_insert_names_every_column`).
                        created_at=_to_utc(reading.created_at),
                    )
                    .returning(*sensor_readings.c)
                )
                .mappings()
                .one()
            )
        return SensorReading(**row)

    def save_report(self, report: SensorReport) -> None:
        sensor_reports = SensorReportRow.__table__
        timestamp = _to_utc(report.timestamp)
        with self.engine.begin() as conn:
            conn.execute(
                insert(sensor_reports).values(
                    hub_id=report.hub_id,
                    node_id=report.node_id,
                    node_type=report.node_type,
                    temperature=report.temperature,
                    humidity=report.humidity,
                    lux=report.lux,
                    battery_voltage=report.battery_voltage,
                    ble_rssi=report.ble_rssi,
                    wifi_rssi=report.wifi_rssi,
                    free_heap=report.free_heap,
                    uptime_ms=report.uptime_ms,
                    timestamp=timestamp,
                )
            )

    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]:
        sensor_reports = SensorReportRow.__table__
        with self.engine.connect() as conn:
            rows = (
                conn.execute(select(sensor_reports).order_by(sensor_reports.c.id.desc()).limit(limit))
                .mappings()
                .all()
            )
        result = [self._report_record(row) for row in rows]
        result.reverse()
        return result

    def get_max_cmd_id(self) -> int:
        command_logs = CommandLogRow.__table__
        with self.engine.connect() as conn:
            return conn.execute(select(func.coalesce(func.max(command_logs.c.cmd_id), 0))).scalar_one()

    def issue(self, log: CommandLog) -> None:
        # 구 이름 `save_command_log` 의 개명이다 — 아래 두 문장은 **한 글자도 안 바뀌었다**
        # (경쟁 조건·사고 이력의 기록이라 원문을 보존한다).
        #
        # cmd_id는 1~65535 순환 채번 — 한 바퀴 돌면 같은 번호가 재사용된다.
        # ack를 영영 못 받은 옛 pending이 부분 UNIQUE (hub_id, cmd_id)를 점유하면
        # 재사용 번호 INSERT가 충돌해 발행이 전멸 → 죽은 pending(ack TTL 한참 경과)을
        # timeout으로 밀어내고 새 명령을 기록한다. (2026-07-04 라이브: 6/10부터 155건 잔존 실증)
        #
        # D-telemetry 판정(잔류·원자성): "죽은 pending을 timeout으로 밀어내고 같은
        # (hub_id, cmd_id)로 새 명령을 넣는다"는 UPDATE 다음 INSERT 두 문장이
        # `engine.begin()` 트랜잭션 하나로 묶여 있다. 도메인으로 "먼저 죽은 pending
        # 조회 → 판정 → timeout 처리 → INSERT" 왕복으로 쪼개면, 그 사이에 같은
        # (hub_id, cmd_id) 재사용 INSERT가 동시에 들어와 부분 UNIQUE 충돌이 다시
        # 발행 전멸로 이어질 수 있다(위 155건 잔존 실측이 그 사고 재현 조건).
        command_logs = CommandLogRow.__table__
        with self.engine.begin() as conn:
            conn.execute(
                update(command_logs)
                .where(
                    command_logs.c.hub_id == log.hub_id,
                    command_logs.c.cmd_id == log.cmd_id,
                    command_logs.c.status == "pending",
                )
                .values(status="timeout")
            )
            conn.execute(
                insert(command_logs).values(
                    cmd_id=log.cmd_id,
                    hub_id=log.hub_id,
                    target=log.target,
                    type=log.type,
                    payload=log.payload,
                    status=log.status,
                    created_at=_to_utc(log.created_at),
                )
            )

    def settle(
        self,
        *,
        hub_id: str,
        cmd_id: int,
        outcome: CommandLogOutcome,
        now: datetime,
    ) -> int:
        """원자 `settle` — 부분 유니크 pending 슬롯 CAS. **단문 그대로다.**

        구 `update_command_ack` 에서 바뀐 것은 셋이고 전부 문장 밖이다:
        이름 · `success: bool` → `outcome=` · 반환 `-> None` → `-> int`(0행 무음을
        보이게 한다. 오늘 이 값을 읽는 호출자는 0이다).
        문장 안에서 바뀐 것은 하나다 — `acked_at` 이 `func.now()`(DB 시계)에서
        인자 `now`(앱 시계)로 옮겼다. 판정 (a)(b)(c) 는 포트 docstring 에 있고,
        같은 행의 `created_at` 이 이미 앱 시계라 이 변경이 둘을 합친다.

        WHERE 의 세 술어가 곧 CAS 다 — 읽고 나서 쓰지 않는다. `issue` 의 스윕이 같은
        슬롯의 pending 을 `timeout` 으로 밀어내므로, 행 id 로 잠그면 이미 밀려난 옛
        행을 닫는다.
        """
        command_logs = CommandLogRow.__table__
        with self.engine.begin() as conn:
            result = conn.execute(
                update(command_logs)
                .where(
                    command_logs.c.hub_id == hub_id,
                    command_logs.c.cmd_id == cmd_id,
                    command_logs.c.status == "pending",
                )
                .values(status=outcome, acked_at=_to_utc(now))
            )
            # 0행은 실패가 아니다(중복 ACK · 이미 timeout 된 명령) — 예외를 만들지 않는다.
            return result.rowcount

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]:
        command_logs = CommandLogRow.__table__
        with self.engine.connect() as conn:
            rows = (
                conn.execute(
                    select(command_logs)
                    .where(command_logs.c.hub_id == hub_id)
                    .order_by(command_logs.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )
        return [
            CommandLog(
                id=row["id"],
                cmd_id=row["cmd_id"],
                hub_id=row["hub_id"],
                target=row["target"],
                type=row["type"],
                payload=row["payload"] or "",
                status=row["status"],
                created_at=_iso_or_none(row["created_at"]),
                acked_at=_iso_or_none(row["acked_at"]),
            )
            for row in rows
        ]

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,
    ) -> list[SensorReadingLogView]:
        # D-telemetry 발견(버그, 은수 판단 대기 — 판정 아님): `cursor` 인자가 시그니처엔
        # 있지만 아래 쿼리 어디에서도 쓰이지 않는다. 호출부
        # `get_sensor_reading_logs_usecase.py`는 자기 docstring에서 "커서 페이지네이션으로
        # 조회"라 밝히고 실제로 `cursor`를 그대로 이 메서드에 전달하는데, 여기서 조용히
        # 버려진다 — 매 호출이 항상 최신 `limit`건만 반환해 두 번째 페이지 요청도 첫
        # 페이지와 같은 결과를 받는다. 동작 변경(실제 커서 필터 추가)은 응답 계약에
        # 영향을 줄 수 있어 이번 작업 범위에서 고치지 않는다 — 사실만 남긴다.
        stores = StoreRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        hubs = HubRow.__table__
        with self.engine.connect() as conn:
            store_exists = conn.execute(select(exists().where(stores.c.id == store_id))).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다.
                #
                # D-telemetry 판정(해당없음 — 이미 포트 계약대로): usecase docstring
                # ("매장이 없으면 도메인 에러를 던진다")을 그대로 이행한다. 옮길 곳이 없다.
                raise AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND)

            rows = (
                conn.execute(
                    select(
                        cast(sensor_readings.c.id, Text).label("id"),
                        cast(sensor_readings.c.node_id, Text).label("node_id"),
                        sensor_readings.c.temperature,
                        sensor_readings.c.humidity,
                        sensor_readings.c.measured_at,
                        sensor_readings.c.extra,
                    )
                    .select_from(
                        sensor_readings.join(nodes, nodes.c.id == sensor_readings.c.node_id).join(
                            # B-a: 매장 귀속은 허브 소속 기준 — aircon 페어링 경로면
                            # 언페어된(aircon_id null) 노드의 로그가 사라진다 (제품 결정: 유지)
                            #
                            # D-telemetry 판정(잔류·질의조건): 이 join 조건(hub_id 경유
                            # 매장 귀속) + 아래 node_type 필터를 빼고 도메인에서 매장 것만
                            # 고르려면 sensor_readings 전체(시계열 대량 축적, orm/telemetry.py
                            # 의 PK가 (measured_at, id) 복합)를 끌어와 매장별로
                            # 앱에서 걸러야 한다 — 행 폭증.
                            # ⚠️ 이 줄은 전에 그 테이블을 "hypertable" 이라 적었다. **아니다** —
                            # `migrations/versions/20260606_0001_mvp_schema.py:281` 이
                            # TimescaleDB hypertable 제거를 명시하고(Supabase PG17 미지원),
                            # 실측으로도 `timescaledb` 확장이 안 깔려 있다. 결론(행 폭증이라
                            # 술어를 SQL 에 둔다)은 그대로고 근거만 정정했다. 재는 명령:
                            # `psql -c "select count(*) from pg_extension where extname='timescaledb'"`
                            hubs,
                            (hubs.c.id == nodes.c.hub_id) & (hubs.c.store_id == store_id),
                        )
                    )
                    .where(nodes.c.node_type == "SENSOR_NODE")
                    .order_by(sensor_readings.c.measured_at.desc(), sensor_readings.c.id.desc())
                    .limit(limit)
                )
                .mappings()
                .all()
            )

        return [
            SensorReadingLogView(
                id=row["id"],
                node_id=row["node_id"],
                temperature_c=_float(row["temperature"]),
                humidity_percent=_float_or_none(row["humidity"]),
                measured_at=_iso_or_none(row["measured_at"]) or "",
                extra=row["extra"],
            )
            for row in rows
        ]

    @staticmethod
    def _report_record(row: RowMapping) -> SensorReportRecord:
        return SensorReportRecord(
            id=row["id"],
            hub_id=row["hub_id"],
            node_id=row["node_id"],
            node_type=row["node_type"],
            temperature=_float_or_none(row["temperature"]),
            humidity=_float_or_none(row["humidity"]),
            lux=_float_or_none(row["lux"]),
            battery_voltage=_float_or_none(row["battery_voltage"]),
            ble_rssi=row["ble_rssi"],
            wifi_rssi=row["wifi_rssi"],
            free_heap=row["free_heap"],
            uptime_ms=row["uptime_ms"],
            timestamp=_iso_or_none(row["timestamp"]) or "",
        )
