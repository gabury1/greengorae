"""common · Exception — ops 도메인(작업서·설치 오더) 실패의 에러코드 카탈로그.

작업서의 존재·종착 여부·장치 소속·값 규칙이 어긋났을 때의 실패를 (HTTPStatus, 한국어
메시지) 쌍으로 모은다. `WorkOrder` 엔티티가 직접 던지므로 소비자가 대시보드 하나가 아니다 —
`test_channel_catalog_isolation` 이 domain/persistence 의 채널 카탈로그 import 를 막으니
이 실패들은 채널이 아니라 도메인 카탈로그에 산다.

- NOTE **멤버 이름이 곧 응답 `code` 값이다** — `error_handler.py` 가 enum 멤버 이름을 그대로
  싣는다. `WORK_ORDER_` 접두가 채널 어휘처럼 보여도 개명은 API 계약 변경이고, 소유를
  옮기는 것과는 다른 일이다.
- NOTE 던지는 자리가 없는 멤버가 하나 있다(`WORK_ORDER_DEVICE_NOT_IN_STORE`). 그 자리의
  주석에 다시 재는 명령을 적어 뒀다.
"""

from http import HTTPStatus

from app.common.error.error_code import BaseErrorCode


class OpsErrorCode(BaseErrorCode):
    WORK_ORDER_NOT_FOUND = (HTTPStatus.NOT_FOUND, "설치 작업을 찾을 수 없습니다")
    WORK_ORDER_ALREADY_CLOSED = (HTTPStatus.CONFLICT, "이미 완료 또는 취소된 설치 작업입니다")
    WORK_ORDER_EMPTY_DEVICES = (HTTPStatus.UNPROCESSABLE_ENTITY, "설치할 장치가 없습니다")
    # NOTE **던지는 자리가 없다.** 매장 밖 장치는 노드·허브 경로 모두 404 로 접히기
    # 때문이다(cross-tenant 404). 응용층 검증과 어댑터 쓰기 술어가 같은 판정을 하는데
    # 그쪽 답이 `NODE_NOT_FOUND`(404)라, 여기서 422 를 내면 같은 요청이 경합 여부에 따라
    # 422 와 404 로 뒤집힌다.
    #
    # **그래도 지우지 않는다.** 이 이름은 응답 `code` 로 나가는 wire 계약 표면이고, 대시보드
    # FE 가 아직 이 값으로 분기한다(`greengorae-dashboard/src/lib/api/status.ts` — 422 매핑).
    # 지우려면 그쪽과 함께 걷어야 한다.
    #
    # 던지는 자리가 생겼는지 다시 재는 명령:
    #     grep -rn "WORK_ORDER_DEVICE_NOT_IN_STORE" app/ --include=*.py
    # 정의 줄과 이 주석 밖에 다른 자리가 나오면 위 문단이 낡았다.
    WORK_ORDER_DEVICE_NOT_IN_STORE = (HTTPStatus.UNPROCESSABLE_ENTITY, "해당 매장 소속이 아닌 장치입니다")
    # 설치자 이름·전화번호·메모 값 규칙. 저장 제약(`ck_work_orders_installer_name` 등)과 짝.
    WORK_ORDER_FIELD_INVALID = (HTTPStatus.BAD_REQUEST, "설치 작업 정보가 유효하지 않습니다")
