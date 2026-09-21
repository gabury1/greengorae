"""ports · View — 센서 시계열 조회 투영. 둘이 산다: 원측정 한 줄과 버킷 평균 한 표본."""

from datetime import datetime
from typing import Optional

from pydantic import BaseModel


class SensorReadingLogView(BaseModel):
    id: str
    node_id: str
    temperature_c: float
    humidity_percent: Optional[float] = None
    measured_at: str
    extra: Optional[dict] = None


class ZoneReadingBucketView(BaseModel):
    """한 구역이 한 버킷 동안 잰 평균 온·습도 — 통계 탭 그래프의 표본 하나.

    구역을 주어로 삼지만 `zone_id` 를 안 든다. 창구가 구역 하나로 좁혀 묻고 그 축을 봉투가
    한 번 들기 때문이다 — 표본마다 같은 값을 되풀이할 이유가 없다(`ZoneScheduleEntryResult`
    와 같은 자리·같은 근거).

    **두 칸이 비는 것이 정상이다.** 그 버킷에 잰 값이 하나도 없으면 둘 다 `None` 이고,
    습도만 없는 센서가 섞이면 온도만 찬다. 빈 버킷을 배열에서 빼지 않는 것은 화면이
    시간축을 표본 차례로 세우기 때문이다 — 빼면 눈금이 밀리고, `None` 으로 남기면 화면이
    그 구간을 끊어 그린다.
    """

    # 버킷의 **시작** 시각이다. 눈금이 창 시작에서 눈금만큼씩 떨어진 자리라(그 포트 계약)
    # 끝 시각을 함께 싣지 않는다 — 간격은 창구가 이미 알고 있다.
    at: datetime

    # 그 버킷에 든 리딩들의 산술 평균. 반올림하지 않은 값이다 — 자리수를 정하는 것은
    # 화면 어휘라 Result 가 진다(`ZoneReadingSampleResult.of`).
    temperature_c: Optional[float] = None
    # 습도는 저장부터 nullable 이라(`sensor_readings.humidity`) 온도가 있어도 빌 수 있다.
    humidity_percent: Optional[float] = None
