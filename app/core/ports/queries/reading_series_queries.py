"""실측 시계열 조회 포트(질의 계약) — 구역 하나가 창 안에서 잰 온·습도를 눈금으로 접는다.

통계 탭 그래프의 재료다. 원측정 한 줄씩 읽는 자리
(`TelemetryRepository.get_sensor_reading_logs`)와 **갈라 둔 이유는 행 수다** — 한 달 창이면
노드 하나가 올린 줄만 수만 건이고, 그것을 앱으로 보내 화면이 접게 두면 같은 평균을 기기마다
다시 낸다. 여기는 처음부터 눈금 단위로 접혀 나오므로 나가는 행 수가 **창÷해상도**로 묶인다.

**온도와 습도가 한 슬롯이다.** 통계 탭에서 둘은 칩 하나로 즉시 전환되고 같은 창·같은
해상도를 쓴다(앱·서버 합의 2026-09-14). 갈라 두면 전환할 때마다 왕복이 한 번씩 생기는데
사장님은 그 둘을 자주 오간다.

**기존 `ZoneQueries`·`ZoneScheduleQueries` 에 얹지 않는다.** 근거는 그 포트들이 적은 것과
같다 — import-linter 독립성 계약의 노드가 파일 단위라, 축을 얹으면 계약 노드 하나가 두
축을 함께 뜻하게 되고 둘 중 하나가 남의 어댑터를 import 해도 교차로 안 잡힌다. 여기서는
그 어긋남이 더 크다: 이 조회의 재료 표는 `sensor_readings` 이고 존 갈래의 표가 아니다.

- 구현체는 `PostgresReadingSeriesQueries`(outbound 어댑터).
- 반환 read model 은 `app.core.ports.contracts.telemetry` 에 있다 — 재료가 같은 표라
  원측정 투영과 한 파일에 산다.

**인자가 전부 키워드 전용이다.** 형제 조회 포트(`ZoneScheduleQueries`)와 같은 철자다 —
다섯 중 넷이 조회 결과를 바꾸는 축이고 `start`·`end` 는 타입까지 같아서, 위치로 세면
둘을 바꿔 부르는 것이 문법적으로 가능해진다.
"""

from datetime import datetime, timedelta
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.telemetry import ZoneReadingBucketView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ReadingSeriesQueries(Protocol):
    def find_zone_reading_buckets(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
        bucket: timedelta,
    ) -> list[ZoneReadingBucketView]:
        """그 구역이 `[start, end)` 동안 잰 온·습도를 `bucket` 눈금으로 접어 낸다.

        **빈 눈금도 배열에 남는다.** 잰 값이 없는 구간은 두 칸이 `None` 인 표본으로 나오고,
        빠지지 않는다 — 화면이 시간축을 표본 차례로 세우기 때문이다(그 View docstring).
        그래서 이 슬롯이 돌려주는 길이는 저장된 행 수와 무관하고 창과 해상도만으로 정해진다.

        **눈금의 원점이 `start` 다.** 벽시계 정각 같은 고정 원점을 쓰면 창 왼쪽 끝에 반만
        찬 눈금이 생겨 그 표본만 다른 폭의 평균이 된다. 창 시작을 원점으로 삼으면 모든
        눈금이 같은 폭이고, 표본 수도 창 길이를 해상도로 나눈 수 하나로 정해진다 — 그 수가
        창구의 상한 판정이 쓰는 값이다.

        **창의 경계가 서로 다르다.** 시작은 **포함**(`measured_at >= start`)하고 끝은
        **배제**한다(`< end`). 갈라야 이어 붙인 두 창이 경계의 리딩을 두 번 세지 않는다.

        **구역으로 가는 길이 두 홉이다.** 리딩은 노드에 달려 있고(`sensor_readings.node_id`)
        노드는 에어컨에(`nodes.aircon_id`), 에어컨이 구역을 가리킨다(`aircons.zone_id`).
        센서 노드만 센다 — IR 노드는 온습도를 올리지 않는다.

        Args:
            store_id: 매장 경계. **키워드 전용·기본값 없음**이다(fail-open 금지). 남의 매장
                구역이면 빈 눈금만 나온다 — 존재 판정은 이 슬롯의 일이 아니다.
            zone_id: 그래프의 주어인 구역. 배정 에어컨이 둘이면 둘의 리딩이 한 눈금에
                함께 접힌다 — 구역 대표값이라 에어컨별로 가르지 않는다.
            start: 창의 시작이자 눈금의 원점. 포함이다.
            end: 창의 끝. 배제다.
            bucket: 눈금 하나의 폭. 무엇을 허용할지는 창구가 정한다 — 이 슬롯은 받은 폭을
                그대로 쓴다.

        Returns:
            `at` 오름차순 표본 목록. 첫 표본의 `at` 이 `start` 이고, 마지막 표본은 `end`
            보다 앞선 마지막 눈금이다. `end <= start` 면 빈 목록이다.
        """
        ...
