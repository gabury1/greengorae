"""member 도메인(회원 생성·매장 초대·멤버십 생성) 실패의 에러코드 카탈로그.

목적: postgres_member_repository가 강제하는 매장 연결 키(초대) 발급/폐기 판정 실패를
      (HTTPStatus, 한글 메시지) 쌍으로 열거한다. 이 코드는 member 도메인이 소유하며,
      어느 채널(대시보드/모바일)이 호출했는지와 무관하다 — 채널 이름이 붙은 에러코드를
      저장소가 던지면 안쪽이 바깥 채널의 어휘를 아는 셈이 되므로, 이 카탈로그로 분리했다
      (D29). HTTP로의 실제 번역은 여전히 인바운드 어댑터의 예외 핸들러 몫이다.

핵심 책임:
- 각 실패 상황을 (HTTPStatus, 한글 메시지) 쌍으로 한 곳에 열거해 단일 출처를 제공.

주요 협력자:
- app.common.error.error_code.BaseErrorCode — 에러코드 기반 클래스(값 구조·동작 계약).
- http.HTTPStatus — 각 실패의 표준 HTTP 상태 매핑.

주의: 값(HTTPStatus·메시지)은 기존에 DashboardErrorCode가 들고 있던 동명 코드와
      바이트 단위로 동일하게 맞췄다 — 클라이언트가 보는 응답(code/status/message)이
      바뀌면 안 되기 때문(기존 wire 스냅샷 고정). 매장 존재 판정(STORE_NOT_FOUND)은
      여기 두지 않는다 — application/domain 여러 호출자가 공유하는 실패라
      `errorcode.store_error_code.StoreErrorCode` 하나로 모았다(D-통일, 자세한 경위는
      store_error_code.py 참고). 여기서 소유하는 건 이 도메인에서만 나는 실패인
      STORE_NOT_CONNECTABLE·INVITATION_RATE_LIMITED뿐이다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class MemberErrorCode(BaseErrorCode):
    # 매장 상태가 ACTIVE/ONBOARDING이 아니라 연결 키를 발급할 수 없음.
    STORE_NOT_CONNECTABLE = (HTTPStatus.CONFLICT, "연결 키를 발급할 수 없는 매장 상태입니다")
    # 같은 매장 owner 연결 키를 쿨다운 안에 재발급 시도.
    INVITATION_RATE_LIMITED = (HTTPStatus.TOO_MANY_REQUESTS, "잠시 후 다시 연결 키를 발급해주세요")
