"""TelemetryRepository 포트 — 센서 원격측정·명령 로그(runtime 3테이블) 영속 계약.

목적: 센서 리포트 원본(runtime.sensor_reports)·도메인 시계열(sensor_readings) 쓰기와
      명령 로그(runtime.command_logs) 쓰기·조회·ACK 정착을 God 저장소(SensorRepository)에서
      떼어내, telemetry가 자기 계약으로 소유하는 독립 driven 포트로 둔다.
주요 협력자:
  · 구현체 PostgresTelemetryRepository (outbound 어댑터).
  · ReportService — MQTT 리포트 저장·조회 도메인 서비스.
  · CommandService — cmd_id 채번·명령 로그 발급·ACK 정착 도메인 서비스
    (device_commands ACK 갱신은 별도 계약이라 DeviceCommandRepository가 진다).
  · GetSensorReadingLogsUsecase — 대시보드 센서 측정 로그 조회.

⚠️ **이 포트는 MQTT 고빈도 경로다.** `create` 를 부르는 곳은
`ReportService.process_report` 이고, 그 호출은 `try/except Exception` 안에 있어
예외가 `logger.exception` 으로 **삼켜진다**(이벤트 `sensor_readings_save_failed`) —
실패가 곧 센서 리딩 유실인데 파이프라인은 계속 돈다. 그 성질은 의도된 것이고
(원본은 같은 함수가 앞서 부른 `save_report` 로 runtime 에 이미 남는다) 바뀌지 않았다.
그래서 여기 슬롯에 새 실패 모드를 더할 때는 그 값이 유실 위험을 넘는지 따로 재야 한다 —
`create` 의 `RETURNING` 비용 실측은 어댑터 주석에 있다.
⚠️ **이 삼킴은 `create` 자리에만 있다.** 같은 포트의 `issue`/`settle` 은
`CommandService` 가 부르고 거기엔 이 try 가 없다 — "이 포트의 쓰기는 다 삼켜진다"로
읽지 마라. 호출부를 세는 명령: `grep -rn "TelemetryRepository" app --include=*.py`
(주입 지점을 세고, 각 서비스 안에서 슬롯 호출을 다시 본다).

**세 슬롯이 배치표 §8 의 정본 이름으로 서 있다** — `create`(C) · `issue`(원자) ·
`settle`(원자). `save_report` 만 옛 이름 그대로다. 근거는 그 슬롯 docstring 에 있다.
"""

from datetime import datetime
from typing import Literal, Protocol

from app.core.domain.models import CommandLog, SensorReading, SensorReportRecord
from app.core.ports.contracts.dashboard import SensorReadingLogView
from app.core.ports.contracts.sensor_report import SensorReport


# `settle` 이 찍을 수 있는 종료 상태. `runtime.command_logs` 의 status CHECK
# (`ck_runtime_command_logs_status`)는 넷을 허용하지만 이 슬롯이 갈 수 있는 곳은 둘뿐이다 —
# `pending` 은 시작값이고 `timeout` 은 `issue` 의 스윕이 찍는다. 구 계약의
# `success: bool` 이 이 둘을 가르던 것을 어휘로 세운다(배치표 "없애는 이름":
# `ack(…, success: bool)` → `settle(…, outcome=)`). 타입으로 막아 두면 어댑터가
# "그 외"를 런타임에 해석할 일이 안 생긴다.
# ⚠️ 전 판본은 여기서 `WorkOrderCloseOutcome` 을 같은 모양의 선례로 인용했는데, 그 타입은
# 2026-08-02 에 사라졌다 — 작업서 종료가 저장소 원자에서 정본 U + 엔티티 전이로 접히면서
# "어디로 닫나"를 고르는 인자 자체가 없어졌다(콜백이 그 자리다). 인용을 걷는다.
# ⚠️ StrEnum 이 아니라 `Literal[str]` 이다. `CommandLog.status` 가 맨 `str` 이고
# (`domain/models/record.py`) 이 판에서 그 타입을 바꾸는 것은 범위 밖이라, 어휘를
# 엔티티로 올리는 것은 항목 9(`runtime.*` 승격, 미해결②)의 몫이다.
CommandLogOutcome = Literal["success", "fail"]


class TelemetryRepository(Protocol):
    """센서 원격측정 쓰기·조회 + 명령 로그 발급·조회·ACK 정착 계약."""

    def save_report(self, report: SensorReport) -> None:
        """수신 원본 1건을 `runtime.sensor_reports` 에 append 한다.

        ⚠️ **이 슬롯만 정본 이름으로 안 옮겼다 — 배치표 §8 에 자리가 없다.** 근거 셋:

        ① **엔티티가 없다.** 입력 `SensorReport` 는 도메인 엔티티가 아니라
           `ports/contracts/sensor_report.py` 의 수신 계약(DTO)이고, 같은 테이블의
           읽기 슬롯(`get_reports`)이 돌려주는 것은 **다른 타입**(`SensorReportRecord`)
           이다. 정본 C 는 `create(E) -> E` 라 입력·출력이 같은 엔티티여야 하는데
           여기엔 그 E 가 없다. 만들려면 `SensorReport` 를 엔티티로 승격해야 하고
           그것이 ②다.
        ② 그 승격은 **미해결②**(`runtime.*` 를 6슬롯 밖 4번째 갈래 "append-only 로그
           포트"로 둘 것인가, 은수 판단)에 걸려 있다 — 작업표 항목 9 가 ⛔ 인 이유가
           이것이고, 배치표 §8 이 `sensor_readings`·`comfort_feedback`·`work_orders` 만
           올리고 이 슬롯을 안 적은 것도 같은 이유다.
        ③ 같은 `runtime` 스키마인데 `command_logs` 쪽 두 슬롯은 옮겼다 — 그쪽엔
           엔티티(`CommandLog`)가 있고 배치표가 원자 이름(`issue`·`settle`)을 적어
           줬기 때문이다. **스키마가 아니라 엔티티 유무가 갈랐다.**

        즉 "안 옮겼다"가 아니라 **"옮길 자리가 아직 정해지지 않았다"** 이다. 미해결②가
        풀리면 항목 9 가 이 슬롯을 가져간다.
        """
        ...

    def create(self, reading: SensorReading) -> SensorReading:
        """도메인 시계열 1건을 `public.sensor_readings` 에 기록하고 **저장된 값**을 반환한다.

        **입력은 엔티티다.** 전에는
        `(node_id, temperature, humidity, extra, measured_at)` 다섯 스칼라를 받고
        `-> None` 이었다. 호출부(`ReportService.process_report`)는 그때도
        `SensorReading.record` 를 불러 값 규칙(습도 0~100 · `extra` 빈 dict→None)을
        태운 뒤 **원시값으로 되돌려** 넘겼는데, 그 왕복에서 엔티티가 만든
        `id`(uuid7)와 `created_at` 이 버려졌다 — 어댑터가 `uuid7()` 을 **한 번 더**
        불러 자기 식별자를 만들었고, 저장된 id 와 엔티티의 id 가 같다는 보장이 계약
        어디에도 없었다(파일럿 `Aircon.register` · `WorkOrder.schedule` 와 같은 병).
        지금 저장되는 것은 엔티티의 `id` 다.

        ⚠️ **`created_at` 도 엔티티 값을 쓴다 — 이 컬럼은 DB 시계가 아니다.**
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
              ⚠️ 소비자가 하나라도 생기면(이 컬럼을 정렬 키·커서로 쓰거나 wire 로
              내보내면) 그 순간 (c) 가 실해가 된다. 그 전에 위 쓰기들을 한 시계로 모아라.
        ⚠️ (a)(b) 의 근거는 **검사기가 아니라 grep 한 번**이다(`stores.updated_at` 과
        같은 등급 — clock 규약 §3 의 첫 번째 구별). 세는 명령:
        `grep -rn "sensor_readings\\|SensorReadingRow" app scripts migrations tests`.
        (c) 의 입력인 **쓰기 경로 목록과 범주**는 grep 이 아니라 래칫이 진다 —
        `tests/unit/test_clock_injection_convention.py` 의
        `_TIMESTAMP_WRITERS["sensor_readings"]`. 새 쓰기가 생기면 거기가 빨개진다.
        `server_default now()` 는 그대로 둔다 — 앱을 안 거치는 쓰기의 백스톱이다.

        ⚠️ **고빈도 경로다.** 반환값을 쓰는 호출자는 오늘 0이고(`process_report` 는
        버린다), `RETURNING` 은 그 자체로 비용이다 — 실측치와 그 값을 산 근거는
        어댑터 `create` 주석에 있다.

        ⚠️ **엔티티가 `id` 를 들고 오면서 새 실패 경로가 하나 생겼다 — 닫지 않았다.**
        전에는 어댑터가 매 호출 `uuid7()` 을 새로 만들어 PK 가 **절대** 충돌하지 않았다.
        지금은 같은 엔티티를 두 번 넘기면 `pk_sensor_readings` 를 위반한다 — 그 PK 는
        `(measured_at, id)` 복합 UNIQUE 이고 실재한다(재는 명령:
        `psql -c "\\d public.sensor_readings"` · 선언은
        `migrations/versions/20260606_0001_mvp_schema.py`). 유일 호출부가 예외를 삼키므로
        500 은 안 나지만 **그 리딩이 조용히 유실**된다.
        오늘 그 경로가 도달 가능한지: `ReportService.process_report` 는 리포트 1건마다
        `SensorReading.record` 를 새로 불러 새 uuid7 을 받으므로 **재시도 루프가 없는 한
        같은 엔티티를 두 번 넘기지 않는다.** 즉 오늘은 도달 불가로 보이지만, 그것은
        호출부의 성질이지 이 계약이 막아 주는 것이 아니다 — 재시도를 붙이는 사람이
        읽어야 할 줄이라 여기 적는다. 세는 명령: `grep -rn "repo\\.create(" app`.
        ⚠️ 전 판은 여기에 `.create(` 를 훑고 그 결과를 `telemetry` 로 다시 거르는 명령을
        적었는데, 그 명령이 돌려주는 줄은 이 주석 자신뿐이었다 — 실 호출부
        (`report_service.py` 의 `ReportService.process_report`)는 경로에도 내용에도
        `telemetry` 가 없어 필터에 걸러진다. 재시도를 붙이려는 사람이 시킨 대로 돌리면
        "부르는 프로덕션 경로가 0" 이라고 읽는다. **개수 대신 세는 명령을 적는 이유가
        "다음 사람이 다시 잴 수 있게" 인데, 틀린 답을 자신 있게 내는 명령은 개수보다
        나쁘다.** 그래서 그 명령 문자열을 여기 그대로 남기지 않는다 —
        `tests/unit/test_counting_commands_are_alive.py` 가 `app/` 안의 세는 명령을
        실제로 돌려 0건·자기참조를 그 자리에서 빨갛게 만드는데, 반례로 인용한 명령도
        똑같이 돌아가 버린다(인용과 지시를 텍스트만 보고 가를 수 없다).

        Raises:
            그대로 올린다 — 호출부가 삼킨다(모듈 docstring 참조). 위 PK 위반
            (`IntegrityError`)도 그 삼킴에 걸린다.
        """
        ...

    def get_reports(self, limit: int = 100) -> list[SensorReportRecord]: ...

    def issue(self, log: CommandLog) -> None:
        """명령 로그 1건을 발급한다 — 죽은 pending 스윕 + INSERT 를 **한 트랜잭션**으로.

        ⚠️ **2026-08-02 판정: 접지 않는다. `CommandLog` 는 엔티티가 아니라 로그다.**
        한때 "전이 메서드가 없어서 못 접는다"로 분류했는데, 그건 원인이 아니라 결과였다.
        이 테이블의 모양이 도메인이 아니라 **선(MQTT)** 쪽이다:
          · `hub_id` 가 `hubs.id`(UUID)가 아니라 **MAC 문자열**이고 FK 가 없다
          · `payload` 가 JSONB 가 아니라 **직렬화된 문자열**이다
          · 스키마가 `public` 이 아니라 `runtime` 이다
        즉 "우리가 선에 뭘 실었나"의 append-only 원장이다. 로그에 도메인 판정을 붙일
        이유가 없고, 동시성을 CAS 로 지는 것이 로그에는 맞는 모양이다.

        ⚠️ **`device_commands` 와 중복이 아니다 — 층이 다르고 범위도 다르다.**
        `device_commands` 는 대시보드 수동 제어 **한 경로**만 담고(`manual_control_usecase`),
        이 테이블은 MQTT 로 나간 **전부**를 담는다(test·set_interval·set_protocol·
        reset_node·reset_hub·hub_status·device_router·수동제어). 그 증거가 엔티티 쪽에도
        있다 — `DeviceCommand.decision_id` 는 필드가 있는데 `device_commands` 에 **컬럼이
        없다**. 자동 제어가 그 테이블을 안 타서다.

        ⚠️ **백로그에 두 테이블 일원화 계획이 있다**(은수 2026-08-02). 그래서 여기에
        엔티티를 세우지 않는다 — 합쳐질 물건에 도메인 모델을 붙이면 합치기가 더 어려워진다
        (`ControlPolicy` 를 안 세운 것과 같은 판단). 일원화가 정해지면 이 문단부터 읽어라.

        ⚠️ 두 문장을 나누면 안 되는 근거는 여전히 유효하다(트랜잭션이 하나여야 한다).
        `cmd_id` 는 1~65535 순환 채번이라 한 바퀴 돌면 같은 번호가 재사용되는데,
        ack 를 영영 못 받은 옛 pending 이 부분 UNIQUE
        (`uq_runtime_command_logs_pending_ack_key`)를 점유하고 있으면 재사용 번호
        INSERT 가 충돌해 **발행이 전멸한다**(2026-07-04 라이브: 6/10부터 155건 잔존 실증).
        `UnitOfWork` 가 그 묶음을 지므로 **트랜잭션이 이유가 되지는 않는다** — 위 TTL 판정만
        정해지면 접힌다.

        `created_at` 은 **엔티티가 들고 온 앱 시계 값**을 쓴다(호출부
        `CommandService.send_command` 가 채운다) — 이 자리는 원래부터 그랬다.
        """
        ...

    def get_max_cmd_id(self) -> int:
        """runtime.command_logs의 마지막 cmd_id (재시작 시 채번 이어가기용)."""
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

        구 이름은 `update_command_ack(hub_id, cmd_id, success: bool)`. 바뀐 것 셋:
        ① 이름(`settle`) ② `success: bool` → `outcome=`(위 `CommandLogOutcome`)
        ③ 반환 `-> None` → `-> int`(영향 행 수). **UPDATE 문장 자체는 단문 그대로다.**

        ⚠️ **`find` → `update` 로 쪼갤 수 없다.** 술어가 곧 CAS 다 —
        `(hub_id, cmd_id, status='pending')` 로 잠그지 않고 찍는다. 같은
        `(hub_id, cmd_id)` 의 pending 은 `issue` 의 스윕이 `timeout` 으로 밀어내므로,
        행 id 로 읽고 나중에 쓰면 **이미 밀려난 옛 행**을 닫는다.

        **0행은 실패가 아니다(0행 무음).** 대상 pending 이 없는 ACK(중복 ACK · 이미
        timeout 된 명령)는 정상 흐름이고 예외를 던지지 않는다 — 그래서 U 슬롯이 아니라
        원자다(U 는 대상 행을 반드시 잠그므로 부재가 곧 404 다). 반환하는 `int` 는
        **호출자가 판정에 쓰라는 값이 아니라** 그 무음이 몇 행이었는지 보이게 하는
        것이다. 오늘 이 값을 읽는 호출자는 0이다.

        ⚠️ **`acked_at` 이 이 판에서 DB 시계(`func.now()`) → 앱 시계(`now`)로 옮겼다.**
        clock 규약 §4 판정:
          (a) 이 컬럼을 `func.now()` 와 비교하는 SQL 이 없다. (`device_commands.acked_at`
              은 `postgres_store_queries` 의 `last_applied_at` 에 쓰이지만 **다른
              테이블**이다 — 이 슬롯이 만지는 것은 `runtime.command_logs` 다.)
          (b) 정렬·커서 키가 아니다 — `get_command_logs` 는 `order_by(id desc)` 다.
          (c) 이 컬럼을 찍는 다른 쓰기가 없다. `dev_seed` 는 `device_commands` 만
              건드리고 `runtime.command_logs` 에는 손대지 않는다.
        오히려 **같은 행의 `created_at` 이 이미 앱 시계**라(`issue` 참조), 두 시각이
        한 행 안에서 갈려 있던 것을 이 변경이 합친다. 세는 명령:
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

    def get_command_logs(self, hub_id: str, limit: int = 50) -> list[CommandLog]: ...

    def list_dashboard_sensor_reading_logs(
        self,
        store_id: str,
        limit: int = 100,
        cursor: str | None = None,  # 커서 기반 페이지네이션 — None이면 최신부터
    ) -> list[SensorReadingLogView]:
        """매장의 센서 측정 로그를 최신순으로 반환한다.

        Raises:
            AppException(StoreErrorCode.DASHBOARD_STORE_NOT_FOUND): store_id의
                매장이 존재하지 않을 때.
        """
        ...
