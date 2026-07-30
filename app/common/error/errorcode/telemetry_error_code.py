"""텔레메트리 도메인 에러 카탈로그.

목적: 센서 시계열 기록 중 발생하는 실패를 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정한다.
주요 협력자: 상위 클래스 BaseErrorCode.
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
