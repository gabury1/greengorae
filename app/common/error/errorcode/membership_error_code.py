"""membership(사람↔매장 관계) 도메인 실패의 에러코드 카탈로그.

목적: 매장 연결 키(초대) 발급·소비와 멤버십의 존재·유일성·상태전이 불변식이 어긋났을 때의
실패를 (HTTPStatus, 한글 메시지) 쌍으로 열거한다. 어느 채널(대시보드/모바일)이 호출했는지와
무관하다 — 같은 관계 업무면 같은 실패가 난다. HTTP로의 실제 번역은 인바운드 어댑터의 예외
핸들러 몫이다.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해 단일 출처를 제공.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 실패의 표준 HTTP 상태 매핑.

여기 소유하는 실패의 성질: **사람과 매장의 관계**가 성립하지 않는 것 — 관계를 여는 열쇠
(초대)가 못 쓰는 상태이거나, 관계 자체(멤버십)가 없거나 갈 수 없는 곳으로 가려 하거나,
관계를 끊으면 매장이 owner 0명이 되는 경우. 회원 자신의 실패(회원 없음·이메일 중복·회원
상태전이)는 여기가 아니라 `member_error_code.MemberErrorCode` 가, 매장 존재 판정
(`STORE_NOT_FOUND`)은 `store_error_code.StoreErrorCode` 가 소유한다.

NOTE **2026-08-06 에 신설했다**(은수 결정). 이 코드들은 `AuthErrorCode`(초대 4종)와
`MemberErrorCode`(멤버십 6종) 두 곳에 흩어져 있었다. 판정 기준은 "던지는 자리가 어느
갈래인가" 였고, 옮긴 10종은 전부 `application/membership/` ·
`domain/models/member/{membership,store_invitation}.py` ·
`domain/services/membership/` · 멤버십/초대 저장소에서 난다 — 인증(누구인가)이 아니라
관계(어느 매장의 무엇인가)의 실패다.

접두사는 붙이지 않는다. 전 카탈로그를 통틀어 멤버 이름 충돌이 0이고
(`tests/unit/test_error_code_catalog.py` 의 A 검사가 그것을 래칫으로 지킨다), 최근 갈래
(`DeviceErrorCode` 의 신규분·`OpsErrorCode`·`InfraErrorCode`)가 이미 접두 없이 산다.

⚠️ **멤버 이름이 곧 wire 계약이다** — `error_handler.py` 가 enum 멤버 이름을 응답 `code` 에
그대로 싣는다. 그래서 이번 이동에 딸린 개명 두 건(`AUTH_INVITE_*` → `INVITE_*`,
`INVITATION_RATE_LIMITED` → `INVITE_RATE_LIMITED`)은 계약 변경이다. 지금 친 이유는 초대
소비 경로에 실사용자가 없어서다(프로덕션 `store_invitations` 마지막 소비 2026-07-10,
7/13 PoC 철수 이후 매장 0). 다음 개명은 그 창이 다시 열렸는지부터 재야 한다.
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
