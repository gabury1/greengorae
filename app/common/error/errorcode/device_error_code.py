# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅 (에러 카탈로그)   [폴더: error/errorcode]
# 왜 이 레이어인가: 디바이스/허브/노드 관련 실패를 (HTTP상태, 사용자 메시지)
#   쌍으로 열거하는 에러코드 상수 정의일 뿐, 비즈니스 규칙도 유스케이스 조율도
#   I/O도 없다. 여러 레이어(유스케이스가 raise, 인바운드 어댑터가 HTTP로 매핑)가
#   공통으로 참조하는 횡단 관심사라 특정 레이어에 속하지 않는 Common이다.
# 의존 규칙: 크로스커팅은 어느 레이어에서도 import될 수 있으나, 스스로는
#   특정 레이어(domain/application/adapters)에 역으로 의존하면 안 된다(순수 상수·계약만).
# 경계 점검: ✅ 의존은 stdlib(http.HTTPStatus)와 같은 Common 내 BaseErrorCode뿐 —
#   도메인·애플리케이션·어댑터 어느 쪽도 참조하지 않아 횡단 상수로서 경계를 지킨다.
# ═══════════════════════════════════════════════════════
"""디바이스 도메인 에러 카탈로그.

목적: 허브/노드/디바이스 조작 중 발생하는 실패 상황을 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정해, 던지는 쪽과
  HTTP로 변환하는 쪽이 같은 코드 이름을 공유하도록 한다.
주요 협력자: 상위 클래스 BaseErrorCode(공통 에러코드 골격)와 stdlib http.HTTPStatus.
  실제로 이 코드를 raise하는 유스케이스와, 응답으로 매핑하는 인바운드 어댑터가 소비자다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DeviceErrorCode(BaseErrorCode):
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    DEVICE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "디바이스를 찾을 수 없습니다")
    UNSUPPORTED_PROTOCOL = (HTTPStatus.BAD_REQUEST, "지원하지 않는 프로토콜입니다")
    # 400: 리포트 주기 값 자체가 허용 범위를 벗어난 클라이언트 입력 오류(서버 장애 아님)
    INTERVAL_OUT_OF_RANGE = (HTTPStatus.BAD_REQUEST, "리포트 주기가 허용 범위를 벗어났습니다")
    # 504: 허브가 살아있으나 시한 내 응답이 없음 — 게이트웨이(허브) 경유 타임아웃이라 500이 아닌 504
    HUB_TIMEOUT = (HTTPStatus.GATEWAY_TIMEOUT, "허브 응답 타임아웃")
    # 404: 노드-허브 매핑이 없는 경우. "미연결" 상태를 리소스 부재(404)로 표현
    NODE_NOT_CONNECTED = (HTTPStatus.NOT_FOUND, "허브에 연결된 노드가 아닙니다")
