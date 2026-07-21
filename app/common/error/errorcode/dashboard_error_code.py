# ══════════════════ 헥사고날 레이어 ══════════════════
# 소속: Common · 크로스커팅   [폴더: error/errorcode]
# 왜 이 레이어인가: 대시보드 유스케이스 전반이 실패를 표현할 때 쓰는 에러코드 카탈로그를
#   '정의'만 한다 — HTTP 상태 + 사용자용 한글 메시지 쌍. 도메인 규칙도, 조율도, I/O도 없고
#   오직 "어떤 실패가 어떤 HTTP로 번역되는가"라는 표를 여러 레이어(유스케이스·인바운드
#   어댑터)가 공유한다. 특정 레이어에 속하지 않고 횡단하므로 크로스커팅.
# 의존 규칙: Common은 어느 레이어에도 끌려가면 안 되고(도메인/애플리케이션/어댑터를 import 금지),
#   자기보다 안쪽의 순수 유틸(같은 common의 BaseErrorCode)과 표준 라이브러리만 참조.
# 경계 점검: ✅ import는 stdlib(http.HTTPStatus)와 common 내부 BaseErrorCode 둘뿐 —
#   domain/application/adapters 어느 쪽도 참조하지 않아 크로스커팅 순수성을 지킨다.
# ═══════════════════════════════════════════════════════
"""대시보드(greengorae-dashboard) 관련 실패의 에러코드 카탈로그.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해, 유스케이스나
  인바운드 어댑터가 예외를 던질 때 참조할 단일 출처(single source of truth)를 제공.
- BaseErrorCode를 상속해 공통 에러 표현/직렬화 규약을 그대로 따른다.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 에러의 표준 HTTP 상태 매핑.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class DashboardErrorCode(BaseErrorCode):
    DASHBOARD_NOT_IMPLEMENTED = (HTTPStatus.NOT_IMPLEMENTED, "Dashboard API 구현이 아직 연결되지 않았습니다")
    DASHBOARD_STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 매장을 찾을 수 없습니다")
    DASHBOARD_AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 에어컨 제어 대상을 찾을 수 없습니다")
    DASHBOARD_INVALID_PERIOD = (HTTPStatus.BAD_REQUEST, "지원하지 않는 Dashboard 조회 기간입니다")
    DASHBOARD_INVALID_CONTROL_PAYLOAD = (HTTPStatus.BAD_REQUEST, "유효하지 않은 Dashboard 제어 payload입니다")
    DASHBOARD_UNAUTHORIZED = (HTTPStatus.UNAUTHORIZED, "Dashboard 인증이 필요합니다")
    DASHBOARD_FORBIDDEN = (HTTPStatus.FORBIDDEN, "Dashboard 접근 권한이 없습니다")
    DASHBOARD_AUTH_NOT_CONFIGURED = (HTTPStatus.INTERNAL_SERVER_ERROR, "Dashboard 인증 설정이 없습니다")
    STORE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "매장을 찾을 수 없습니다")
    AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "에어컨을 찾을 수 없습니다")
    HUB_NOT_FOUND = (HTTPStatus.NOT_FOUND, "허브를 찾을 수 없습니다")
    NODE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "노드를 찾을 수 없습니다")
    DASHBOARD_AIRCON_NAME_TAKEN = (HTTPStatus.CONFLICT, "이미 매장에서 사용 중인 에어컨 이름입니다")
    HUB_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 매장에 등록된 허브입니다")
    STORE_NOT_CONNECTABLE = (HTTPStatus.CONFLICT, "연결 키를 발급할 수 없는 매장 상태입니다")
    INVITATION_RATE_LIMITED = (HTTPStatus.TOO_MANY_REQUESTS, "잠시 후 다시 연결 키를 발급해주세요")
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
    OVERRIDE_NOT_FOUND = (HTTPStatus.NOT_FOUND, "오버라이드를 찾을 수 없습니다")
    OVERRIDE_ALREADY_TERMINAL = (HTTPStatus.UNPROCESSABLE_ENTITY, "이미 완료 또는 취소된 오버라이드입니다")
    OVERRIDE_OUTSIDE_BUSINESS_HOURS = (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "영업 외 시간에는 setpoint 오버라이드를 생성할 수 없습니다",
    )
    # HACK: 대시보드 전격 수정 전까지 임시 다리. FE(greengorae-dashboard)가 열분석 버튼
    # 제거하면 이 probe 410 처리 전부 삭제 — kind Literal도 off/on/setpoint로 되돌릴 것.
    # WHY 410 GONE: 404(없음)가 아니라 "한때 있었으나 영구 폐기됨"을 FE에 명확히 신호해
    # 재시도·캐시가 아니라 UI 제거를 유도하기 위함.
    OVERRIDE_PROBE_DISCONTINUED = (HTTPStatus.GONE, "열분석(probe) 기능이 종료되었습니다")
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
    DASHBOARD_USER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "회원을 찾을 수 없습니다")
    DASHBOARD_USER_EMAIL_TAKEN = (HTTPStatus.CONFLICT, "이미 사용 중인 회원 이메일입니다")
    DASHBOARD_INVALID_USER_PAYLOAD = (HTTPStatus.UNPROCESSABLE_ENTITY, "유효하지 않은 회원 요청입니다")
    DASHBOARD_MEMBERSHIP_NOT_FOUND = (HTTPStatus.NOT_FOUND, "멤버십을 찾을 수 없습니다")
    DASHBOARD_MEMBERSHIP_CONFLICT = (HTTPStatus.CONFLICT, "멤버십 상태 전이를 완료할 수 없습니다")
    # 활성 멤버십이 있는데 역할만 바꾸려 할 때: 중복 멤버십 생성 대신 수정/이전 경로로 유도.
    DASHBOARD_ACTIVE_MEMBERSHIP_ROLE_CONFLICT = (
        HTTPStatus.CONFLICT,
        "이미 활성 멤버십이 있습니다. 역할 변경은 멤버십 수정 또는 owner 이전을 사용하세요",
    )
    DASHBOARD_MEMBER_ALREADY_ACTIVE_IN_STORE = (
        HTTPStatus.CONFLICT,
        "회원은 이미 다른 매장에 활성 멤버십이 있습니다",
    )
    # 매장에 owner가 0명이 되는 상황 방지 — 마지막 owner 제거/강등 차단(불변식 보호).
    DASHBOARD_LAST_OWNER_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "매장의 마지막 owner는 제거하거나 강등할 수 없습니다",
    )
    DASHBOARD_OWNER_TRANSFER_CONFLICT = (HTTPStatus.CONFLICT, "owner 이전을 완료할 수 없습니다")
    # 관리자가 실수로 자신의 접근권을 끊어 잠기는(self-lockout) 것을 막는 안전장치.
    DASHBOARD_SELF_LOCKOUT_FORBIDDEN = (
        HTTPStatus.FORBIDDEN,
        "자기 자신의 Dashboard 관리자 접근을 끊을 수 없습니다",
    )
    # 회원 데이터 물리 삭제 자체를 정책상 금지(감사·복구 위해 soft-delete만 허용) → 405.
    DASHBOARD_HARD_DELETE_FORBIDDEN = (HTTPStatus.METHOD_NOT_ALLOWED, "회원 물리 삭제는 허용되지 않습니다")
