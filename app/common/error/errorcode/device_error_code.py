"""디바이스 도메인 에러 카탈로그.

목적: 허브/노드/에어컨/디바이스 명령 조작 중 발생하는 실패 상황을 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정해, 던지는 쪽과
  HTTP로 변환하는 쪽이 같은 코드 이름을 공유하도록 한다.
주요 협력자: 상위 클래스 BaseErrorCode(공통 에러코드 골격)와 stdlib http.HTTPStatus.
  domain.services.device.*(hub_service 등)와 이를 실제로 던지는 outbound 저장소가 던지고,
  응답으로 매핑하는 인바운드 어댑터가 소비한다 — 어느 저장소가 이 카탈로그 대신 여전히
  DashboardErrorCode를 던지는지는 아래 주의 참고(모든 device 저장소가 이 카탈로그를
  던지는 것은 아니다).

주의: HUB_NOT_FOUND·AIRCON_NOT_FOUND·NODE_NOT_FOUND는 기존에 DashboardErrorCode가 동명으로
  중복 소유하던 코드였다 — 채널 이름이 붙은 에러코드를 저장소·도메인서비스가 던지면 안쪽이
  바깥 채널의 어휘를 아는 셈이 되므로, 중복을 걷어내고 이 카탈로그 하나로 모았다(D-통일).
  (HTTPStatus, 메시지) 값은 바이트 단위로 유지해 클라이언트가 보는 응답(code/status/message)이
  바뀌지 않는다(기존 wire 스냅샷 고정).
  매장 존재 판정(STORE_NOT_FOUND)은 device 저장소·도메인서비스만의 것이 아니라 여러
  application/domain 호출자가 공유하는 실패라 이 카탈로그에 두지 않는다 —
  `errorcode.store_error_code.StoreErrorCode` 하나로만 모았다(D-통일, 어느 저장소가
  여전히 DashboardErrorCode를 던지는지 등 자세한 경위는 store_error_code.py 참고).

  에어컨 이름 중복(DASHBOARD_AIRCON_NAME_TAKEN)과 수동제어 대상 부재
  (DASHBOARD_AIRCON_NOT_FOUND)는 DashboardErrorCode 채널 이름이 붙은 응답 계약이라
  이 카탈로그로 옮기지 않는다 — 이름이 바뀌면 클라이언트가 보는 code가 바뀐다.

  HUB_ALREADY_REGISTERED·HUB_NOT_UNREGISTERED·NODE_ALREADY_PAIRED·NODE_TYPE_MISMATCH·
  NODE_NOT_IN_STORE·PAIR_EMPTY_REQUEST·PAIR_DUPLICATE_NODE_TYPE는 DashboardErrorCode에서
  옮겨왔다(D-auth) — hub_service·pairing_service(둘 다 도메인 서비스)가 던지던 것이라
  도메인이 채널(Dashboard) 어휘를 몰라야 한다는 원칙에 맞춰 소유를 이관했다. 이름 자체에는
  채널 접두가 없었으므로(HUB_*·NODE_*·PAIR_*) 이름은 그대로 두고 카탈로그만 옮겼다 — 이름을
  바꾸면 error_handler.py가 응답 code로 싣는 값이 바뀌어 API 계약이 깨진다.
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
    # 404: 에어컨 row 자체가 없음(사전검증-쓰기 사이 TOCTOU 포함).
    AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "에어컨을 찾을 수 없습니다")
    # 404: 작업서 대상 노드 row가 없음(검증-INSERT 사이 TOCTOU 포함).
    NODE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "노드를 찾을 수 없습니다")
    HUB_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 매장에 등록된 허브입니다")
    HUB_NOT_UNREGISTERED = (HTTPStatus.NOT_FOUND, "미등록 허브 목록에 없는 허브입니다")
    NODE_ALREADY_PAIRED = (HTTPStatus.CONFLICT, "다른 에어컨에 이미 배정된 노드입니다")
    NODE_TYPE_MISMATCH = (HTTPStatus.BAD_REQUEST, "노드 타입이 일치하지 않습니다")
    NODE_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 노드가 아닙니다")
    PAIR_EMPTY_REQUEST = (HTTPStatus.BAD_REQUEST, "페어링할 노드가 없습니다")
    # 한 배치 요청에 같은 node_type이 2개 이상 담긴 경우. '타입 불일치'(NODE_TYPE_MISMATCH)가
    # 아니라 '중복'이 원인이므로 별도 코드로 구분한다 — FE가 원인을 정확히 안내할 수 있게.
    PAIR_DUPLICATE_NODE_TYPE = (
        HTTPStatus.BAD_REQUEST,
        "같은 타입의 노드를 한 요청에 중복으로 페어링할 수 없습니다",
    )
