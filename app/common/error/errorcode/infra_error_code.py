"""common · Exception — 인프라 가용성 실패의 에러코드 카탈로그.

업무 규칙이 아니라 **바깥 자원이 없어서** 요청을 못 받는 상황(MQTT 미연결·DB 미준비)과,
어디에도 안 걸린 예상 밖 예외의 마지막 자리를 (HTTPStatus, 한국어 메시지) 쌍으로 든다.
도메인 카탈로그와 갈리는 축은 "요청이 잘못됐나 vs 우리 쪽이 못 받는 상태인가"다.

- 503 둘은 **재시도하면 될 수도 있는 실패**다. 4xx 처럼 요청을 고쳐도 안 풀린다.
- NOTE `INTERNAL_ERROR` 는 **던지는 자리가 없다.** 포괄 500 응답의 `code` 문자열을
  `error_handler.py` 가 리터럴로 싣기 때문이다. 그래도 그 리터럴이 곧 wire 계약이라 이름은
  둘이 같은 값이어야 한다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class InfraErrorCode(BaseErrorCode):
    MQTT_NOT_CONNECTED = (HTTPStatus.SERVICE_UNAVAILABLE, "MQTT 브로커에 연결되지 않았습니다")
    DB_NOT_READY = (HTTPStatus.SERVICE_UNAVAILABLE, "데이터베이스가 준비되지 않았습니다")
    INTERNAL_ERROR = (HTTPStatus.INTERNAL_SERVER_ERROR, "내부 서버 오류가 발생했습니다")
