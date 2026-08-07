"""common · Exception — telemetry 도메인(센서 시계열) 실패의 에러코드 카탈로그.

허브가 올린 센서 측정값이 값 규칙을 어겨 기록할 수 없을 때의 실패를 (HTTPStatus, 한국어
메시지) 쌍으로 모은다. HTTP 로의 실제 번역은 인바운드 어댑터의 예외 핸들러 몫이다.

- 여기 실린 실패의 진입 경로는 MQTT 리포트라 사람이 보는 응답으로는 잘 안 나간다. 그래도
  상태·메시지 계약은 다른 카탈로그와 같은 모양으로 든다.
- 멤버가 DB 제약과 짝이다. 제약을 손대면 그 코드를 내는 자리도 함께 봐야 한다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class TelemetryErrorCode(BaseErrorCode):
    # 저장 제약 `ck_sensor_readings_humidity`(0~100)와 짝이다. 판정을 엔티티로
    # 올려도 DB 제약은 남겨 둔다 — 이 코드를 우회한 쓰기까지 막는 최후 방벽이다.
    SENSOR_READING_HUMIDITY_OUT_OF_RANGE = (
        HTTPStatus.BAD_REQUEST,
        "습도는 0~100 범위여야 합니다",
    )
