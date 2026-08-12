"""ports · View — 센서 시계열 조회 투영.

경계: `저장소 → 응용`. `TelemetryRepository.get_sensor_reading_logs` 가 만들고
`SensorReadingLogResult` 가 받아 화면 모양으로 옮긴다.

들어오는 방향(노드가 보고하는 계측)은 `sensor_report.py` 소관이다 — **같은 데이터의
반대 방향이라 타입도 파일도 따로다.** 이쪽은 저장된 뒤 다시 읽는 모양이고, 그쪽은
아직 저장되지 않은 수신 페이로드다.

- 순수 투영이다. 검증기를 두지 않는다 — 저장된 옛 값을 그대로 받아야 한다.
- 시각은 이미 문자열로 직렬화된 상태로 담긴다(응답 표현에 가까운 투영이라서).
"""

from typing import Optional

from pydantic import BaseModel


class SensorReadingLogView(BaseModel):
    id: str
    node_id: str
    temperature_c: float
    humidity_percent: Optional[float] = None
    measured_at: str
    extra: Optional[dict] = None
