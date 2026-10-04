"""실측 시계열 조회 포트(질의 계약) — 구역 하나가 창 안에서 잰 온·습도를 눈금으로 접는다."""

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
        그래서 이 슬롯이 돌려주는 길이는 저장된 행 수와 무관하고 창과 눈금만으로 정해진다.

        **눈금의 원점이 `start` 다.** 벽시계 정각 같은 고정 원점을 쓰면 창 왼쪽 끝에 반만
        찬 눈금이 생겨 그 표본만 다른 폭의 평균이 된다. 창 시작을 원점으로 삼으면 모든
        눈금이 같은 폭이고, 표본 수도 창 길이를 눈금으로 나눈 수 하나로 정해진다 — 그 수가
        창구의 상한 판정이 쓰는 값이다.

        **창의 경계가 서로 다르다.** 시작은 **포함**(`measured_at >= start`)하고 끝은
        **배제**한다(`< end`). 갈라야 이어 붙인 두 창이 경계의 리딩을 두 번 세지 않는다.

        **구역은 리딩이 저장 순간 적은 존이다**(`sensor_readings.zone_id`). 노드를 다른 구역·
        매장으로 옮겨도 옛 리딩은 옛 구역에 남고 새 구역에는 안 나온다 — 노드가 지금 붙은
        에어컨으로 다시 풀지 않는다. 존 없이 저장된 리딩은 어느 구역에도 안 나온다.
        센서 노드만 센다 — IR 노드는 온습도를 올리지 않는다.

        Args:
            store_id: 매장 경계. **키워드 전용·기본값 없음**이다(fail-open 금지). 남의 매장
                구역이면 빈 눈금만 나온다 — 존재 판정은 이 슬롯의 일이 아니다.
            zone_id: 그래프의 주어인 구역. 그 구역으로 적힌 리딩이 노드·에어컨과 무관하게
                한 눈금에 함께 접힌다 — 구역 대표값이라 에어컨별로 가르지 않는다.
            start: 창의 시작이자 눈금의 원점. 포함이다.
            end: 창의 끝. 배제다.
            bucket: 눈금 하나의 폭. 무엇을 허용할지는 창구가 정한다 — 이 슬롯은 받은 폭을
                그대로 쓴다.

        Returns:
            `at` 오름차순 표본 목록. 첫 표본의 `at` 이 `start` 이고, 마지막 표본은 `end`
            보다 앞선 마지막 눈금이다. `end <= start` 면 빈 목록이다.
        """
        ...
