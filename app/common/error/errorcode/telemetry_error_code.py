"""common · Exception — telemetry 도메인(센서 시계열) 실패의 에러코드 카탈로그."""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class TelemetryErrorCode(BaseErrorCode):
    # 저장 제약 `ck_sensor_readings_humidity`(0~100)와 짝이다. 판정을 엔티티로
    # 올려도 DB 제약은 남겨 둔다 — 이 코드를 우회한 쓰기까지 막는 최후 방벽이다.
    SENSOR_READING_HUMIDITY_OUT_OF_RANGE = (
        HTTPStatus.BAD_REQUEST,
        "습도는 0~100 범위여야 합니다",
    )
