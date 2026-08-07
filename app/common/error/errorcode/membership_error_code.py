"""common · Exception — membership(사람↔매장 관계) 도메인 실패의 에러코드 카탈로그.

매장 연결 키(초대) 발급·소비와 멤버십의 존재·유일성·상태전이 불변식이 어긋났을 때의 실패를
(HTTPStatus, 한글 메시지) 쌍으로 열거한다. 어느 채널(대시보드·모바일)이 호출했는지와
무관하다 — 같은 관계 업무면 같은 실패가 난다. HTTP로의 실제 번역은 인바운드 어댑터의 예외
핸들러 몫이다.

- 여기 소유하는 것은 **사람과 매장의 관계**가 성립하지 않는 것이다 — 관계를 여는 열쇠(초대)가
  못 쓰는 상태이거나, 관계 자체(멤버십)가 없거나 갈 수 없는 곳으로 가려 하거나, 관계를 끊으면
  매장이 owner 0명이 되는 경우.
- 회원 자신의 실패(회원 없음·이메일 중복·회원 상태전이)는 `member_error_code.MemberErrorCode`
  가, 매장 존재 판정(`STORE_NOT_FOUND`)은 `store_error_code.StoreErrorCode` 가 든다.
- 접두사를 붙이지 않는다. 전 카탈로그를 통틀어 멤버 이름 충돌이 0이고,
  `tests/unit/test_error_code_catalog.py` 의 A 검사가 그것을 래칫으로 지킨다.
- NOTE **멤버 이름이 곧 wire 계약이다** — `error_handler.py` 가 enum 멤버 이름을 응답 `code` 에
  그대로 싣는다. 개명은 API 계약 변경이라 소비자와 함께 옮겨야 한다.
- NOTE **초대 소비 경로에 실사용자가 없다**(프로덕션 `store_invitations` 마지막 소비
  2026-07-10, 7/13 PoC 철수 이후 매장 0 — 실측). 이 카탈로그의 이름을 소비자 없이 개명할 수
  있는 근거가 그 실측 하나뿐이므로, 다음 개명 전에 그 창이 아직 열려 있는지부터 다시 재야 한다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MembershipErrorCode(BaseErrorCode):
    # ── 연결 키(초대) ────────────────────────────────────────────────────────
    # 대조 실패는 전부 여기로 접는다 — 키가 없는 것과 형식이 틀린 것을 가르지 않는다.
    # 가르면 존재 여부가 응답으로 새어 키를 긁을 수 있다.
    INVITE_INVALID = (HTTPStatus.BAD_REQUEST, "유효하지 않은 초대코드입니다")
    INVITE_EXPIRED = (HTTPStatus.BAD_REQUEST, "만료된 초대코드입니다")
    INVITE_REVOKED = (HTTPStatus.BAD_REQUEST, "취소된 초대코드입니다")
    INVITE_ALREADY_USED = (HTTPStatus.CONFLICT, "이미 사용된 초대코드입니다")
    # 같은 매장 owner 연결 키를 쿨다운 안에 재발급 시도.
    INVITE_RATE_LIMITED = (HTTPStatus.TOO_MANY_REQUESTS, "잠시 후 다시 연결 키를 발급해주세요")
    # 매장 상태가 ACTIVE/ONBOARDING이 아니라 연결 키를 발급할 수 없음.
    STORE_NOT_CONNECTABLE = (HTTPStatus.CONFLICT, "연결 키를 발급할 수 없는 매장 상태입니다")

    # ── 멤버십 ───────────────────────────────────────────────────────────────
    MEMBERSHIP_NOT_FOUND = (HTTPStatus.NOT_FOUND, "멤버십을 찾을 수 없습니다")
    MEMBERSHIP_CONFLICT = (HTTPStatus.CONFLICT, "멤버십 상태 전이를 완료할 수 없습니다")
    # 활성 멤버십이 있는데 역할만 바꾸려 할 때: 중복 멤버십 생성 대신 수정/이전 경로로 유도.
    ACTIVE_MEMBERSHIP_ROLE_CONFLICT = (
        HTTPStatus.CONFLICT,
        "이미 활성 멤버십이 있습니다. 역할 변경은 멤버십 수정 또는 owner 이전을 사용하세요",
    )
    # 매장에 owner가 0명이 되는 상황 방지 — 마지막 owner 제거/강등 차단(불변식 보호).
    LAST_OWNER_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "매장의 마지막 owner는 제거하거나 강등할 수 없습니다",
    )
