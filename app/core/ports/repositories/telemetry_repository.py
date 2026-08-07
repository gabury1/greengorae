"""TelemetryRepository 포트 — 센서 시계열·명령 로그 영속 계약.

도메인 시계열(public.sensor_readings) 쓰기·조회와 명령 로그(runtime.command_logs)
쓰기·조회·ACK 정착을 telemetry 가 자기 계약으로 소유하는 독립 driven 포트다. 몸통은
비어 있다 — 실제 SQL 은 구현 어댑터가 진다. 슬롯 이름은 배치표 §8 정본이다:
쓰기 `create`(C) · `issue`(원자) · `settle`(원자), 조회 `get_max_cmd_id` ·
`get_command_logs` · `find_sensor_readings`.

주요 협력자:
  · 구현체 PostgresTelemetryRepository (outbound 어댑터).
  · ReportService — MQTT 리포트 수신 → 자동등록 → 시계열 적재 도메인 서비스.
  · CommandService — cmd_id 채번·명령 로그 발급·ACK 정착 도메인 서비스
    (device_commands ACK 갱신은 별도 계약이라 DeviceCommandRepository가 진다).
  · GetSensorReadingLogsUsecase — 대시보드 센서 측정값 조회(커서 페이지네이션).

NOTE **수신 원본 원장은 이 포트에 없다.** 허브가 보낸 리포트 원본은 구조화 로그(로키)로만
남고, 이 포트에는 그것을 쓰거나 읽는 슬롯이 없다. 근거는 읽는 소비자가 없다는 세 층 교차
실측이다 — 컨테이너 stdout 7일에서 `GET /` 63,738건 중 `/devices/reports` 0건 ·
`greengorae-dashboard` 레포의 API 경로 52개에 참조 없음 · 앱 안 다른 소비자 없음.
노드·허브 상태 추적 원장을 **정본으로 세우는 것**은 백로그 I 다.

NOTE **이 포트는 MQTT 고빈도 경로다.** `create` 를 부르는 곳은
`ReportService.process_report` 이고, 그 호출은 `try/except Exception` 안에 있어
예외가 `logger.exception` 으로 **삼켜진다**(이벤트 `sensor_readings_save_failed`) —
실패가 곧 센서 리딩 유실인데 파이프라인은 계속 돈다. 그 성질은 의도된 것이지만
**대가가 크다**: 되찾을 곳은 로키뿐이고 보존이 30일이다(백로그 H) — 그 뒤로는
되찾을 수 없는 유실이다. 여기 새 실패 모드를 더할 때 그 값이 이 유실을 넘는지 따로 재라.
`create` 의 `RETURNING` 비용 실측은 어댑터 주석에 있다.
NOTE **이 삼킴은 `create` 자리에만 있다.** 같은 포트의 `issue`/`settle` 은
`CommandService` 가 부르고 거기엔 이 try 가 없다 — "이 포트의 쓰기는 다 삼켜진다"로
읽지 마라. 호출부를 세는 명령: `grep -rn "TelemetryRepository" app --include=*.py`
(주입 지점을 세고, 각 서비스 안에서 슬롯 호출을 다시 본다).
"""

from datetime import datetime
from typing import Literal, Protocol

from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models import CommandLog, SensorReading
from app.core.ports.contracts.dashboard import SensorReadingLogView


# `settle` 이 찍을 수 있는 종료 상태. `runtime.command_logs` 의 status CHECK
# (`ck_runtime_command_logs_status`)는 넷을 허용하지만 이 슬롯이 갈 수 있는 곳은 둘뿐이다 —
# `pending` 은 시작값이고 `timeout` 은 `issue` 의 스윕이 찍는다. 타입으로 막아 두면
# 어댑터가 "그 외"를 런타임에 해석할 일이 안 생긴다.
# NOTE StrEnum 이 아니라 `Literal[str]` 이다. `CommandLog.status` 가 맨 `str` 이라
# (`domain/models/record.py`) 어휘를 엔티티로 올리는 것은 항목 9(`runtime.*` 승격,
# 미해결②)의 몫이다.
CommandLogOutcome = Literal["success", "fail"]


class TelemetryRepository(Protocol):
    """센서 원격측정 쓰기·조회 + 명령 로그 발급·조회·ACK 정착 계약."""

    def create(self, reading: SensorReading) -> SensorReading:
        """도메인 시계열 1건을 `public.sensor_readings` 에 기록하고 **저장된 값**을 반환한다.

        **입력은 엔티티다.** 호출부(`ReportService.process_report`)가 `SensorReading.record`
        를 불러 값 규칙(습도 0~100 · `extra` 빈 dict→None)을 태우고, 그 엔티티가 들고 온
        `id`(uuid7)와 `created_at` 이 그대로 저장된다 — 식별자를 만드는 자리가 하나다.

        NOTE **`created_at` 도 엔티티 값을 쓴다 — 이 컬럼은 DB 시계가 아니다.**
        `comfort_feedback.created_at`·`work_orders.created_at` 과 **반대**이니 그쪽을
        보고 여기도 그럴 것이라 읽지 마라. 판정(clock 규약 §4):
          (a) 이 컬럼을 `func.now()` 와 비교하는 SQL 이 없다.
          (b) 정렬·커서 키가 아니다 — `sensor_readings` 를 읽는 질의는 전부
              `order_by(measured_at desc, id desc)` 다.
          (c) **운영 범주 안에서만 통과한다 — 밖에 둘이 있다.** `dev_seed`(dev 전용)와
              `scripts/seed-live.sh`(비-Python)가 `created_at` 을 안 줘
              `server_default now()`(DB 시계)를 받는다. 후자는 dev 시드가 아니라
              `docker exec … psql` 로 **라이브 DB** 에 붙는 스크립트라, 운영 DB 에도 DB
              시계로 찍힌 `sensor_readings` 행이 실재한다. 즉 이 컬럼은 한 컬럼에 두
              시계를 담는다 — `members.created_at` 과 같은 모양이고, 감수한 근거도
              같다: (b) 가 통과라 섞여도 비교할 곳이 없다.
              NOTE 소비자가 하나라도 생기면(이 컬럼을 정렬 키·커서로 쓰거나 wire 로
              내보내면) 그 순간 (c) 가 실해가 된다. 그 전에 위 쓰기들을 한 시계로 모아라.
        NOTE (a)(b) 의 근거는 **검사기가 아니라 grep 한 번**이다(`stores.updated_at` 과
        같은 등급 — clock 규약 §3 의 첫 번째 구별). 세는 명령:
        `grep -rn "sensor_readings\\|SensorReadingRow" app scripts migrations tests`.
        (c) 의 입력인 **쓰기 경로 목록과 범주**는 grep 이 아니라 래칫이 진다 —
        `tests/unit/test_clock_injection_convention.py` 의
        `_TIMESTAMP_WRITERS["sensor_readings"]`. 새 쓰기가 생기면 거기가 빨개진다.
        `server_default now()` 는 그대로 둔다 — 앱을 안 거치는 쓰기의 백스톱이다.

        NOTE **고빈도 경로다.** 반환값을 쓰는 호출자는 오늘 0이고(`process_report` 는
        버린다), `RETURNING` 은 그 자체로 비용이다 — 실측치와 그 값을 산 근거는
        어댑터 `create` 주석에 있다.

        NOTE **엔티티가 `id` 를 들고 오므로 PK 충돌 경로가 열려 있다 — 닫지 않았다.**
        같은 엔티티를 두 번 넘기면 `pk_sensor_readings` 를 위반한다 — 그 PK 는
        `(measured_at, id)` 복합 UNIQUE 이고 실재한다(재는 명령:
        `psql -c "\\d public.sensor_readings"` · 선언은
        `migrations/versions/20260606_0001_mvp_schema.py`). 유일 호출부가 예외를 삼키므로
        500 은 안 나지만 **그 리딩이 조용히 유실**된다.
        오늘 그 경로가 도달 가능한지: `ReportService.process_report` 는 리포트 1건마다
        `SensorReading.record` 를 새로 불러 새 uuid7 을 받으므로 **재시도 루프가 없는 한
        같은 엔티티를 두 번 넘기지 않는다.** 즉 오늘은 도달 불가로 보이지만, 그것은
        호출부의 성질이지 이 계약이 막아 주는 것이 아니다 — 재시도를 붙이는 사람이
        읽어야 할 줄이라 여기 적는다. 세는 명령: `grep -rn "repo\\.create(" app`.
        NOTE 이 명령을 `telemetry` 로 더 좁히지 마라 — 실 호출부(`report_service.py`)는
        경로에도 내용에도 `telemetry` 가 없어 필터에 걸러지고, 좁힌 명령은 빈 출력을 낸다.

        Raises:
            그대로 올린다 — 호출부가 삼킨다(모듈 docstring 참조). 위 PK 위반
            (`IntegrityError`)도 그 삼킴에 걸린다.
        """
        ...

    def issue(self, log: CommandLog) -> None:
        """명령 로그 1건을 발급한다 — 죽은 pending 스윕 + INSERT 를 **한 트랜잭션**으로.

        NOTE **`CommandLog` 는 엔티티가 아니라 로그다 — 정본 슬롯으로 접지 않는다.**
        이 테이블의 모양이 도메인이 아니라 **선(MQTT)** 쪽이다:
          · `hub_id` 가 `hubs.id`(UUID)가 아니라 **MAC 문자열**이고 FK 가 없다
          · `payload` 가 JSONB 가 아니라 **직렬화된 문자열**이다
          · 스키마가 `public` 이 아니라 `runtime` 이다
        즉 "우리가 선에 뭘 실었나"의 append-only 원장이다. 로그에 도메인 판정을 붙일
        이유가 없고, 동시성을 CAS 로 지는 것이 로그에는 맞는 모양이다.

        NOTE **`device_commands` 와 중복이 아니다 — 층이 다르고 범위도 다르다.**
        `device_commands` 는 대시보드 수동 제어 **한 경로**만 담고(`manual_control_usecase`),
        이 테이블은 MQTT 로 나간 **전부**를 담는다(test·set_interval·set_protocol·
        reset_node·reset_hub·hub_status·device_router·수동제어). 그 증거가 엔티티 쪽에도
        있다 — `DeviceCommand.decision_id` 는 필드가 있는데 `device_commands` 에 **컬럼이
        없다**. 자동 제어가 그 테이블을 안 타서다.

        NOTE **백로그에 두 테이블 일원화 계획이 있다.** 그래서 여기에 엔티티를 세우지
        않는다 — 합쳐질 물건에 도메인 모델을 붙이면 합치기가 더 어려워진다
        (`ControlPolicy` 를 안 세운 것과 같은 판단). 일원화가 정해지면 이 문단부터 읽어라.

        NOTE **두 문장을 나누면 안 된다 — 트랜잭션이 하나여야 한다.**
        `cmd_id` 는 1~65535 순환 채번이라 한 바퀴 돌면 같은 번호가 재사용되는데,
        ack 를 영영 못 받은 옛 pending 이 부분 UNIQUE
        (`uq_runtime_command_logs_pending_ack_key`)를 점유하고 있으면 재사용 번호
        INSERT 가 충돌해 **발행이 전멸한다**(2026-07-04 라이브: 6/10부터 155건 잔존 실증).
        `UnitOfWork` 가 그 묶음을 지므로 **트랜잭션이 이유가 되지는 않는다** — 위 TTL 판정만
        정해지면 접힌다.

        `created_at` 은 **엔티티가 들고 온 앱 시계 값**을 쓴다(호출부
        `CommandService.send_command` 가 채운다).
        """
        ...

    def get_max_cmd_id(self) -> int:
        """runtime.command_logs의 마지막 cmd_id (재시작 시 채번 이어가기용).

        NOTE **`for_update` 를 받지 않는다.** 집계(`MAX`)라 결과는 스칼라 하나고 잠글
        대상 행이 없다 — 이 값으로 판정해 곧 되쓸 행이 이 슬롯 안에 없다.
        """
        ...

    def settle(
        self,
        *,
        hub_id: str,
        cmd_id: int,
        outcome: CommandLogOutcome,
        now: datetime,
    ) -> int:
        """와이어 ACK 를 정착시킨다 — 부분 유니크 pending 슬롯 CAS(**단문 UPDATE**).

        NOTE **`find` → `update` 로 쪼갤 수 없다.** 술어가 곧 CAS 다 —
        `(hub_id, cmd_id, status='pending')` 로 잠그지 않고 찍는다. 같은
        `(hub_id, cmd_id)` 의 pending 은 `issue` 의 스윕이 `timeout` 으로 밀어내므로,
        행 id 로 읽고 나중에 쓰면 **이미 밀려난 옛 행**을 닫는다.

        **0행은 실패가 아니다(0행 무음).** 대상 pending 이 없는 ACK(중복 ACK · 이미
        timeout 된 명령)는 정상 흐름이고 예외를 던지지 않는다 — 그래서 U 슬롯이 아니라
        원자다(U 는 대상 행을 반드시 잠그므로 부재가 곧 404 다). 반환하는 `int` 는
        **호출자가 판정에 쓰라는 값이 아니라** 그 무음이 몇 행이었는지 보이게 하는
        것이다. 오늘 이 값을 읽는 호출자는 0이다.

        NOTE **`acked_at` 은 앱 시계(인자 `now`)다 — DB 시계(`func.now()`)가 아니다.**
        clock 규약 §4 판정:
          (a) 이 컬럼을 `func.now()` 와 비교하는 SQL 이 없다. (`device_commands.acked_at`
              은 `postgres_store_queries` 의 `last_applied_at` 에 쓰이지만 **다른
              테이블**이다 — 이 슬롯이 만지는 것은 `runtime.command_logs` 다.)
          (b) 정렬·커서 키가 아니다 — `get_command_logs` 는 `order_by(id desc)` 다.
          (c) 이 컬럼을 찍는 다른 쓰기가 없다. `dev_seed` 는 `device_commands` 만
              건드리고 `runtime.command_logs` 에는 손대지 않는다.
        **같은 행의 `created_at` 도 앱 시계**라(`issue` 참조), 한 행의 두 시각이 같은
        시계로 선다. 세는 명령:
        `grep -rn "command_logs" app scripts migrations tests | grep -v device_commands`.

        Args:
            hub_id: 명령을 보낸 허브의 MAC. `issue` 가 쓴 것과 같은 키여야 한다.
            cmd_id: 와이어 명령 번호(1~65535 순환).
            outcome: 정착 결과.
            now: ACK 수신 시각(앱 시계). 호출자가 읽어 내린다 — 어댑터는 시계를
                주입받지 않는다(clock 규약 §3).
        Returns:
            갱신된 행 수. 0이면 대상 pending 이 없었다는 뜻이고 실패가 아니다.
        """
        ...

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]:
        """그 허브의 명령 로그를 최신순으로 준다.

        NOTE **`for_update` 를 받지 않는다.** 목록 조회다 — 잠글 대상이 "이 행"이 아니라
        페이지 한 장이고, 읽고 버리는 자리라 이 값으로 곧 되쓰는 호출부가 없다.
        """
        ...

    def find_sensor_readings(
        self,
        store_id: str,
        limit: int = 100,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[SensorReadingLogView]:
        """매장의 센서 측정값을 최신순으로 준다.

        NOTE **`after` 는 정렬 키 한 지점이다**(`(measured_at, id)`). 그 지점보다 **과거**인
        행만 준다 — 정렬이 `measured_at DESC, id DESC` 라 튜플 `<` 가 그 방향이다.
        토큰을 푸는 일은 응용이 지고 저장소는 정렬 키만 받는다(저장소가 토큰 형식을 알
        이유가 없다).

        NOTE **`for_update` 를 받지 않는다.** 목록 조회다 — 잠글 대상이 "이 행"이 아니라
        페이지 한 장이고, 결과는 표시용이라 읽고 버리는 자리다.

        Raises:
            AppException(StoreErrorCode.STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
