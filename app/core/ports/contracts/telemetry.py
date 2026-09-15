"""ports · View — 센서 시계열 조회 투영. 둘이 산다: 원측정 한 줄과 버킷 평균 한 표본.

경계: `저장소·조회 → 응용`. `SensorReadingLogView` 는
`TelemetryRepository.get_sensor_reading_logs` 가 만들고 `SensorReadingLogResult` 가 받으며,
`ZoneReadingBucketView` 는 `ReadingSeriesQueries.find_zone_reading_buckets` 가 만들고
`ZoneReadingSampleResult` 가 받는다. 한 파일에 두는 근거는 재료가 같은 표(`sensor_readings`)
라서다 — 그 표에 칼럼이 하나 늘면 두 투영을 한 곳에서 함께 보게 된다.

들어오는 방향(노드가 보고하는 계측)은 `sensor_report.py` 소관이다 — **같은 데이터의
반대 방향이라 타입도 파일도 따로다.** 이쪽은 저장된 뒤 다시 읽는 모양이고, 그쪽은
아직 저장되지 않은 수신 페이로드다.

- 순수 투영이다. 검증기를 두지 않는다 — 저장된 옛 값을 그대로 받아야 한다.
- **시각의 타입이 둘에서 갈린다.** 원측정 한 줄은 저장된 값을 그대로 되비추는 투영이라
  이미 문자열로 직렬화된 상태로 담기고(응답 표현에 가까워서), 버킷 표본의 `at` 은 질의가
  **계산해 낸 눈금**이라 `datetime` 그대로 든다 — 문자열로 접으면 부르는 쪽이 눈금 간격을
  다시 파싱해야 알 수 있다.
"""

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

    # 버킷의 **시작** 시각이다. 눈금이 창 시작에서 해상도만큼씩 떨어진 자리라(그 포트 계약)
    # 끝 시각을 함께 싣지 않는다 — 간격은 창구가 이미 알고 있다.
    at: datetime

    # 그 버킷에 든 리딩들의 산술 평균. 반올림하지 않은 값이다 — 자리수를 정하는 것은
    # 화면 어휘라 Result 가 진다(`ZoneReadingSampleResult.of`).
    temperature_c: Optional[float] = None
    # 습도는 저장부터 nullable 이라(`sensor_readings.humidity`) 온도가 있어도 빌 수 있다.
    humidity_percent: Optional[float] = None
