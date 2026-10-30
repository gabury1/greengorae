"""PostgresTelemetryRepository — TelemetryRepository 포트의 Postgres 구현."""

from __future__ import annotations

from datetime import datetime
from uuid import UUID

from sqlalchemy import Text, cast, exists, func, insert, literal, select, true, tuple_, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.engine import Engine
from sqlalchemy.orm import sessionmaker

from app.common.error import AppException, StoreErrorCode
from app.core.adapters.outbound.persistence.orm.device import NodeRow
from app.core.adapters.outbound.persistence.orm.store import StoreRow
from app.core.adapters.outbound.persistence.orm.telemetry import (
    CommandLogRow,
    SensorReadingRow,
)
from app.core.adapters.outbound.persistence.orm.zone import ZoneRow
from app.core.adapters.outbound.persistence.support.row_converters import (
    _float,
    _float_or_none,
    _iso_or_none,
    _to_utc,
)
from app.core.adapters.outbound.persistence.write_tx import write_tx
from app.core.domain.models import CommandLog, SensorReading
from app.core.ports.contracts.telemetry import SensorReadingLogView
from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.ports.repositories.telemetry_repository import (
    CommandLogOutcome,
    TelemetryRepository,
)


class PostgresTelemetryRepository(TelemetryRepository):
    def __init__(self, engine: Engine):
        self.engine = engine
        # `create` 만 세션으로 쓴다 — 주변 `UnitOfWork` 에 합류하려면 `write_tx` 가 필요하다.
        # 합류는 열린 세션(ContextVar)을 빌리는 것이라 팩토리가 컨테이너의 것과 달라도 된다.
        self.session_factory = sessionmaker(engine)

    def create(self, reading: SensorReading) -> SensorReading:
        """C 슬롯 — 엔티티를 받아 저장하고 RETURNING 행으로 다시 세워 돌려준다.

        NOTE **고빈도 경로에 `RETURNING` 을 얹었다. 비용을 실측했다.**
        per-op 교차(한 op 단위로 arm 을 번갈아 돌려 드리프트를 상쇄, arm 당 n=1500,
        같은 실 DB·같은 노드, warmup 200)로 두 arm 을 비교했다 —
        A = 지금 코드(RETURNING + 엔티티 재구성), B = `RETURNING` 없는 맨 INSERT.
        독립 2회: **+556µs/op (+13.7%)**, **+624µs/op (+15.4%)** (median 기준,
        B 의 median 이 4.0~4.1ms 인 박스다). 리포트 주기 30초
        (`common/config.py` 의 오프라인 임계가 "실펌웨어 30s×3"으로 그 값을 못박는다)
        → 노드당 0.0333건/s 이므로 환산하면 **노드당 약 20µs/s** 다.

        **"쟀다"와 "안 쟀다"를 구별해 적는다.**
        · 잰 것: 위 두 수치. 재현 스크립트는 레포에 남기지 않았다(일회성 벤치라
          `scripts/` 에 들이지 않았다) — 다시 재려면 같은 모양으로 다시 짜야 한다.
        · **안 잰 것**: 프로덕션 부하에서의 영향. 위는 유휴 상태의 한 프로세스가
          직렬로 때린 수치이고 커넥션 경합·WAL 압력은 안 봤다.
        · NOTE **절대값은 이 박스 것이다.** 비율(+14~15%)이 옮겨 다니는 부분이고
          µs 값은 아니다. 다른 박스에서 잰 수치를 이 줄과 맞춰 보려 하지 마라.

        그 비용을 산 것: ① 저장되는 `id` 가 엔티티의 것이다 — 식별자를 만드는 자리가
        하나다 ② `created_at` 이 앱 시계로 선다(포트 docstring 의 (a)(b)(c) 판정)
        ③ 반환이 **저장된 값**이라 정본이 하나다.

        **주변 `UnitOfWork` 가 있으면 합류한다**(`write_tx`) — 보고 한 건의 허브 · 노드
        갱신과 이 INSERT 가 한 트랜잭션이라, 여기가 실패하면 그 갱신도 함께 되감긴다.
        없으면 이 슬롯 하나가 트랜잭션이다.

        **엔티티 재구성은 이 슬롯의 쓰기 블록 밖**이다(피드백 저장소와 같은 모양). 경계 없이
        부르면 검증이 실패해도 **행은 남고 예외만 호출부로 올라간다**. 보고 경로는 경계
        안에서 부르므로 그 예외가 경계까지 올라가 행도 함께 되감기고, 로그의
        "write failed" 가 사실과 맞는다.
        """
        sensor_readings = SensorReadingRow.__table__
        with write_tx(self.session_factory) as session:
            row = (
                session.execute(
                    insert(sensor_readings)
                    .values(
                        # 식별자는 엔티티가 들고 온다(`SensorReading.record` 의 uuid7).
                        id=reading.id,
                        node_id=reading.node_id,
                        zone_id=reading.zone_id,
                        temperature=reading.temperature,
                        humidity=reading.humidity,
                        # extra는 JSONB 컬럼(orm/telemetry.py) — dict를 그대로 넘기면 드라이버가
                        # json 직렬화를 진다.
                        extra=reading.extra,
                        # `_to_utc` 는 여기서 순수 정규화다 — 엔티티가 `measured_at` 을
                        # aware 로 강제하므로(`_reject_naive_measured_at`) `None`/naive
                        # 분기는 도달 불가다.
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

    def create_many(self, readings: list[SensorReading]) -> int:
        if not readings:
            return 0
        sensor_readings = SensorReadingRow.__table__
        # 칸마다 적는 값은 `create` 와 같다(근거는 거기 주석). 여러 행 VALUES 한 문장이다.
        # NOTE 넣은 수는 `RETURNING id` 의 행 수로 센다. 여러 행 VALUES 에서 드라이버의
        #      `rowcount` 는 -1 이 온다(실측 2026-10-30, psycopg 3). `id` 만 돌려받으므로
        #      `create` 의 `RETURNING *` + 엔티티 재구성 비용은 없다.
        # 같은 (노드, 측정 시각)은 버린다 — 큐가 같은 통을 다시 준 것이다(20261030_0001).
        # 버린 행은 RETURNING 에 안 나오므로, 넘긴 수 − 반환값이 버린 수다.
        rows = [
            {
                "id": reading.id,
                "node_id": reading.node_id,
                "zone_id": reading.zone_id,
                "temperature": reading.temperature,
                "humidity": reading.humidity,
                "extra": reading.extra,
                "measured_at": _to_utc(reading.measured_at),
                "created_at": _to_utc(reading.created_at),
            }
            for reading in readings
        ]
        with write_tx(self.session_factory) as session:
            statement = (
                pg_insert(sensor_readings)
                .values(rows)
                .on_conflict_do_nothing(index_elements=["node_id", "measured_at"])
                .returning(sensor_readings.c.id)
            )
            inserted = session.execute(statement).all()
        return len(inserted)

    def get_max_cmd_id(self) -> int:
        command_logs = CommandLogRow.__table__
        with self.engine.connect() as conn:
            return conn.execute(select(func.coalesce(func.max(command_logs.c.cmd_id), 0))).scalar_one()

    def issue(self, log: CommandLog) -> None:
        # cmd_id는 1~65535 순환 채번 — 한 바퀴 돌면 같은 번호가 재사용된다.
        # ack를 영영 못 받은 옛 pending이 부분 UNIQUE (hub_id, cmd_id)를 점유하면
        # 재사용 번호 INSERT가 충돌해 발행이 전멸 → 죽은 pending(ack TTL 한참 경과)을
        # timeout으로 밀어내고 새 명령을 기록한다. (2026-07-04 라이브: 6/10부터 155건 잔존 실증)
        #
        # 그 UPDATE 다음 INSERT 두 문장은 `engine.begin()` 트랜잭션 하나로 묶여 있다.
        # "먼저 죽은 pending 조회 → 판정 → timeout 처리 → INSERT" 왕복으로 쪼개면, 그
        # 사이에 같은 (hub_id, cmd_id) 재사용 INSERT가 동시에 들어와 부분 UNIQUE 충돌이
        # 다시 발행 전멸로 이어질 수 있다(위 155건 잔존 실측이 그 사고 재현 조건).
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

        반환 `int` 는 0행 무음을 보이게 한다(오늘 이 값을 읽는 호출자는 0이다).
        `acked_at` 은 인자 `now`(앱 시계)다 — 판정 (a)(b)(c) 는 포트 docstring 에 있고,
        같은 행의 `created_at` 도 앱 시계라 한 행의 두 시각이 같은 시계로 선다.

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

    def find_sensor_readings(
        self,
        store_id: str,
        limit: int = 100,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[SensorReadingLogView]:
        # 대시보드는 `next_cursor` 를 읽지도 보내지도 않는다(`{ items: … }` 로만 받는다,
        # 실측) — 오늘 실제로 도는 것은 커서 없는 첫 페이지뿐이다.
        stores = StoreRow.__table__
        sensor_readings = SensorReadingRow.__table__
        nodes = NodeRow.__table__
        zones = ZoneRow.__table__
        with self.engine.connect() as conn:
            store_exists = conn.execute(select(exists().where(stores.c.id == store_id))).scalar_one()

            if not store_exists:
                # '매장 없음'을 반환값(None)에 실으면 호출자마다 디코딩 가드가 필요해지고,
                # 소비처가 그 신호를 서로 다르게(에러/무시) 다뤄 계약이 흐려진다. 여기서 확정한다 —
                # 포트·usecase docstring("매장이 없으면 도메인 에러를 던진다")의 이행이다.
                raise AppException(StoreErrorCode.STORE_NOT_FOUND)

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
                            # 매장 귀속은 리딩이 저장 순간 적은 존의 매장이다 — 노드를 옮겨도
                            # 옛 리딩은 옛 매장에 남는다. 노드가 지금 붙은 허브로 풀면 옮긴
                            # 노드의 과거가 새 매장으로 따라간다. 존 없이 저장된 리딩(에어컨에
                            # 안 물린 노드의 것)은 매장을 알 길이 없어 inner join 에서 빠진다.
                            #
                            # 이 join 조건 + 아래 node_type 필터를 빼고 도메인에서 매장 것만
                            # 고르려면 sensor_readings 전체(시계열 대량 축적, orm/telemetry.py
                            # 의 PK가 (measured_at, id) 복합)를 끌어와 매장별로 앱에서 걸러야
                            # 한다 — 행 폭증. 그래서 술어를 SQL 에 둔다.
                            # NOTE 이 테이블은 hypertable 이 **아니다** —
                            # `migrations/versions/20260606_0001_mvp_schema.py:281` 이
                            # TimescaleDB hypertable 제거를 명시하고(Supabase PG17 미지원),
                            # 실측으로도 `timescaledb` 확장이 안 깔려 있다. 재는 명령:
                            # `psql -c "select count(*) from pg_extension where extname='timescaledb'"`
                            zones,
                            (zones.c.id == sensor_readings.c.zone_id) & (zones.c.store_id == store_id),
                        )
                    )
                    .where(nodes.c.node_type == "SENSOR_NODE")
                    # keyset — 지점보다 **과거**인 행만. 정렬이 둘 다 DESC 라 단일 튜플
                    # 비교로 성립한다.
                    .where(
                        tuple_(sensor_readings.c.measured_at, sensor_readings.c.id)
                        < tuple_(literal(after[0]), literal(UUID(after[1])))
                        if after is not UNSET
                        else true()
                    )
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
