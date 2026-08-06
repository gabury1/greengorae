"""ops(작업서) 도메인 에러 카탈로그.

목적: 작업서(설치 오더) 조작 중 발생하는 실패를 단일 출처로 열거한다.
핵심책임: 각 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 고정한다.

전에는 `DashboardErrorCode` 에 있었다 — "소비자가 dashboard usecase 하나뿐이라서"가
그 이유였는데(그 파일 docstring 참조), `WorkOrder` 엔티티가 이 실패를 직접 던지게
되면서 소비자가 도메인 자신으로 늘었다. `test_channel_catalog_isolation` 이
domain/persistence 가 채널 카탈로그를 import 하는 것을 막으므로 여기로 옮긴다.

멤버 이름은 그대로 유지했다 — 이름이 응답 `code` 값이라(error_handler.py가 enum
멤버 이름을 그대로 싣는다) 바꾸면 API 계약이 깨진다. 소유(어느 클래스가 갖는가)를
옮기는 것과 이름을 바꾸는 것은 다르다(`DeviceErrorCode` 의 `DASHBOARD_*` 흡수와
같은 선례).
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class OpsErrorCode(BaseErrorCode):
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    # ⚠️ **던지는 자리가 없다**(2026-08-06 — 은수 결정으로 노드 경로를 404 로 접었다).
    #
    # 전에는 `CreateWorkOrderUsecase` 가 "노드의 소속 허브가 이 매장 것이 아니다"에 이 코드를
    # 냈다. 그런데 같은 판정이 어댑터 쓰기 술어에도 있고 그쪽 답은 `NODE_NOT_FOUND`(404)라,
    # **같은 요청이 경합 여부에 따라 422 와 404 로 뒤집혔다** — 응용층 검증과 쓰기 사이에
    # 노드의 허브가 옮겨가면 어댑터가 잡았기 때문이다. 허브 경로는 2026-07-31 에 이미
    # 404 로 접혀 있었고(cross-tenant 404), 노드만 안 접혀 있던 것을 맞췄다.
    #
    # **그래도 지우지 않는다.** 이 이름은 응답 `code` 로 나가는 wire 계약 표면이고, 대시보드
    # FE 가 아직 이 값으로 분기한다(`greengorae-dashboard/src/lib/api/status.ts` — 422 매핑).
    # 지우려면 그쪽과 함께 걷어야 한다(`6cde4ca` 가 그 전례 — 접두 개명 때 프론트 2줄 동반).
    #
    # 던지는 자리가 생겼는지 다시 재는 명령:
    #     grep -rn "WORK_ORDER_DEVICE_NOT_IN_STORE" app/ --include=*.py
    # 정의 줄과 이 주석 밖에 다른 자리가 나오면 위 문단이 낡았다.
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
    # 설치자 이름·전화번호·메모 값 규칙. 저장 제약(`ck_work_orders_installer_name` 등)과 짝.
    WORK_ORDER_FIELD_INVALID = (HTTPStatus.BAD_REQUEST, "설치 작업 정보가 유효하지 않습니다")
