"""ports · Repository — 센서 시계열 영속 계약."""

from datetime import datetime
from typing import Protocol

from app.core.ports.repositories.store_scope import UNSET, Unset
from app.core.domain.models import SensorReading
from app.core.ports.contracts.telemetry import SensorReadingLogView


class TelemetryRepository(Protocol):
    """센서 원격측정 쓰기 · 조회 계약."""

    def create(self, reading: SensorReading) -> SensorReading | None:
        """도메인 시계열 1건을 `public.sensor_readings` 에 기록하고 **저장된 값**을 반환한다.

        같은 (노드, 측정 시각) 행이 이미 있으면 넣지 않고 `None` 을 준다. 허브가 측정 시각을
        실어 보내면 MQTT 재전달이 같은 키를 만든다 — 그 재전달은 오류가 아니다(20261030_0001).

        **입력은 엔티티다.** 호출부(`ReportService.process_report`)가 `SensorReading.record`
        를 불러 값 규칙(습도 0~100 · `extra` 빈 dict→None)을 태우고, 그 엔티티가 들고 온
        `id`(uuid7)와 `created_at` 이 그대로 저장된다 — 식별자를 만드는 자리가 하나다.
        `zone_id` 도 엔티티가 들고 온 값(호출부가 저장 순간 푼 존)을 검증 없이 그대로 적는다 —
        존의 실재·매장 일치를 이 슬롯이 다시 묻지 않는다.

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
            (`IntegrityError`)도 그 삼킴에 걸린다. 호출부가 존을 읽은 뒤 저장 전에 그 존이
            지워지면 FK `fk_sensor_readings_zone_id_zones` 위반(`IntegrityError`)이 나고,
            역시 호출부가 삼켜 그 1건이 유실된다.
        """
        ...

    def create_many(self, readings: list[SensorReading]) -> int:
        """센서 리딩 여러 건을 `sensor_readings` 에 한 문장으로 넣고, 넣은 행 수를 준다.

        `create` 의 묶음판이다. 칸마다 적는 값은 `create` 와 같고, 다른 점은 셋이다.
          · 넣은 행을 엔티티로 다시 만들어 돌려주지 않는다. 부르는 쪽은 넣은 수만 쓴다.
          · 빈 목록이면 문장을 보내지 않고 0 을 준다.
          · 같은 (노드, 측정 시각) 행이 이미 있으면 그 행은 넣지 않고 넘어간다. 큐가 같은 통을
            다시 준 경우다.

        주변 `UnitOfWork` 에 합류한다(`create` 와 같다).

        Args:
            readings: 넣을 리딩. 비어 있어도 된다.
        Returns:
            실제로 넣은 행 수. 겹쳐서 넘어간 행은 세지 않으므로, 넘긴 수에서 빼면 넘어간 수다.
        Raises:
            IntegrityError: 한 행이라도 PK · FK 를 어기면 문장 전체가 실패한다. 어느 행인지는
                알려 주지 않는다. 한 건씩 다시 넣을지는 부르는 쪽(저장 워커)이 정한다.
        """
        ...

    def find_sensor_readings(
        self,
        store_id: str,
        limit: int = 100,
        after: tuple[datetime, str] | Unset = UNSET,
    ) -> list[SensorReadingLogView]:
        """매장의 센서 측정값을 최신순으로 준다.

        매장은 리딩이 저장 순간 적은 존으로 정한다(`sensor_readings.zone_id → zones.store_id`).
        존 없이 저장된 리딩은 나오지 않고, 노드를 다른 매장으로 옮겨도 옛 리딩은 옛 매장에
        남는다. 매장 최근값 조회(store queries)는 아직 허브의 지금 소속으로 매장을 판정하므로
        같은 매장을 물어도 이 슬롯과 대상 리딩이 다를 수 있다.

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
