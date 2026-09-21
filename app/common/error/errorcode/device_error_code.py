"""common · Exception — device 도메인(허브·노드·에어컨·장치명령) 실패의 에러코드 카탈로그.

허브/노드/에어컨의 존재·페어링·이름 유일성·제어 대상 가용성처럼 device 도메인이 소유하는
업무 규칙의 실패를 (HTTPStatus, 한국어 메시지) 쌍으로 모은다. 어느 채널이 호출했는지와
무관하다 — 같은 device 업무면 같은 실패가 난다. HTTP 로의 실제 번역은 인바운드 어댑터의
예외 핸들러 몫이다.

- 매장 존재 판정(`STORE_NOT_FOUND`)은 여기 없다. device 만의 실패가 아니라 여러
  application/domain 호출자가 공유하므로 `store_error_code.StoreErrorCode` 하나로 모았다.
- NOTE **`DASHBOARD_` 접두가 붙은 이름이 남아 있다.** 이름이 곧 응답 `code` 값이라
  (`error_handler.py` 가 enum 멤버 이름을 그대로 싣는다) 접두를 떼는 것은 API 계약
  변경이고, 이 카탈로그가 그 멤버를 소유하는 것과는 별개 판단이다.
- 상당수 멤버가 DB 제약과 짝이다(`ck_device_commands_*`·`uq_nodes_active_aircon_type`).
  제약을 손대면 그 코드를 내는 자리도 함께 봐야 한다.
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
    # 409: 같은 MAC 이 기기 대장(`devices`)에 이미 있다. 저장 제약 `pk_devices` 와 짝이고,
    # 판정은 `DeviceRegistrationService.register` 가 INSERT 앞에서 진다.
    # **기존 코드를 재활용하지 않는다**(설계 결정 Q1). 바로 아래 `HUB_ALREADY_REGISTERED` 는
    # 이름이 비슷하지만 뜻이 다르다 — 저쪽은 **배치**(허브가 이미 어느 매장에 붙어 있다),
    # 이쪽은 **대장**(그 물건이 이미 등록돼 있다)이다. 둘을 겹쳐 쓰면 창고에 물건을
    # 올리려던 사람에게 "매장에 등록됐다"고 답하게 된다.
    DEVICE_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 대장에 등록된 기기입니다")
    # 400: 대장 수정 요청의 본문이 비었다. **거절하는 쪽을 골랐다**(설계 결정 D7) — 레포에
    # 두 선례가 공존하는데(`update_aircon` 통과 / `update_membership` 거절) 대장은 사람이
    # 손으로 치는 창구라 빈 요청이 오타·연결 사고의 신호다. 조용히 200 을 주면 그 신호가
    # 사라진다.
    INVALID_DEVICE_PAYLOAD = (HTTPStatus.BAD_REQUEST, "수정할 기기 정보가 없습니다")
    # 400: 용도 전환(`device_type`)을 메모 수정과 같은 요청에 섞어 보냈다. 전환은 배치
    # 줄까지 건드리는데 PATCH 의 부분 수정 의미상 그 파장이 안 보인다 — 단독 전송을
    # 강제해 사람이 "지금 전환을 시킨다"를 알고 누르게 한다(설계 제약 C6).
    DEVICE_TYPE_CHANGE_NOT_ALONE = (
        HTTPStatus.BAD_REQUEST,
        "기기 종류 변경은 다른 항목과 함께 보낼 수 없습니다",
    )
    # 400: 허브가 얽힌 용도 전환. `hubs`/`nodes` 는 테이블이 다르고 `hubs.device_kind` 가
    # 상수 생성 컬럼이라 UPDATE 로 못 옮긴다 — 필요하면 삭제 후 재등록이다(C6).
    # 판정은 `Device.change_type` 이 진다.
    DEVICE_TYPE_CHANGE_FORBIDDEN = (
        HTTPStatus.BAD_REQUEST,
        "허브와 노드 사이로는 기기 종류를 바꿀 수 없습니다",
    )
    # 409: 다른 물건이 이미 그 일련번호를 쓰고 있다. 저장 제약 `uq_devices_serial_no` 와
    # 짝이고, 판정은 수정 유즈케이스가 UPDATE 앞에서 진다.
    DEVICE_SERIAL_NO_TAKEN = (HTTPStatus.CONFLICT, "이미 다른 기기가 쓰고 있는 일련번호입니다")
    # 404: 스스로 보고해 온 MAC 이 기기 대장(`devices`)에 없다 — `announce` 게이트의 거부다.
    # **`DEVICE_NOT_FOUND` 를 재활용하지 않는다.** 글자로는 같은 사실(대장 줄이 없다)이지만
    # 주어가 다르다 — 저쪽은 *사람이 지목한* 대장 줄이 없다는 말이고(수정·삭제 창구),
    # 이쪽은 *기기가 스스로* 문을 두드렸는데 모르는 물건이라는 말이다. 둘을 한 코드로
    # 접으면 "모르는 기기가 매장에 꽂혔다"를 로그·알림에서 셀 수 없게 된다.
    DEVICE_NOT_REGISTERED = (HTTPStatus.NOT_FOUND, "대장에 등록되지 않은 기기입니다")
    # 409: 폐기 표시(`devices.retired_at`)가 찍힌 물건이 다시 보고해 왔다. 존재만 보고
    # 통과시키면 폐기한 기기가 전원만 꽂으면 조용히 살아난다(설계 결정 Q3).
    # 대장에 줄은 **있으므로** 위 코드와 갈린다 — 사람이 할 다음 행동이 다르다
    # (등록 vs 되살림).
    DEVICE_RETIRED = (HTTPStatus.CONFLICT, "폐기된 기기입니다")
    # 409: 대장이 적어 둔 종류와 기기가 자기신고한 종류가 다르다. 저장 제약이 이미 이것을
    # 막는다(복합 FK `fk_nodes_mac_address_node_type_devices` · `fk_hubs_..._device_kind_...`)
    # — 이 코드가 있는 이유는 그 거절을 **번역 없이 흘리지 않기 위해서**다. 무번역
    # `IntegrityError` 는 유일한 호출부(`ReportService`)가 삼켜 사유가 어디에도 안 남는다.
    # 위 둘과 갈리는 근거도 같다 — 사람이 할 다음 행동이 다르다(등록 / 되살림 / **용도 전환**).
    DEVICE_TYPE_MISMATCH = (HTTPStatus.CONFLICT, "대장에 적힌 종류와 다른 기기입니다")
    # 409: 배치 줄(`hubs`/`nodes`)이 있는 물건을 지우거나 폐기하려 했다(설계 결정 Q3).
    # 폐기를 되돌릴 수 있게 만들어 놨는데(`DELETE /{mac}/retire`) 배치까지 지우면 그
    # 되돌림이 반쪽이 된다 — 오폭 한 번에 "어느 매장 어느 허브였나"가 사라진다.
    # 어느 매장·허브인지는 `AppException.detail` 이 실어 다음 행동을 알린다.
    DEVICE_DEPLOYED = (HTTPStatus.CONFLICT, "매장에 배치돼 있는 기기입니다")
    HUB_ALREADY_REGISTERED = (HTTPStatus.CONFLICT, "이미 매장에 등록된 허브입니다")
    HUB_NOT_UNREGISTERED = (HTTPStatus.NOT_FOUND, "미등록 허브 목록에 없는 허브입니다")
    NODE_ALREADY_PAIRED = (HTTPStatus.CONFLICT, "다른 에어컨에 이미 배정된 노드입니다")
    # 409: 허브 화이트리스트 배치(`NodePlacementService.attach`)가 그 MAC 을 **다른 매장**의
    # 허브 밑에서 찾았다. 한 노드가 동시에 두 허브 밑에 있을 수 없다(허브 화이트리스트
    # 설계 §3 D4). `NODE_ALREADY_PAIRED`(에어컨 페어링)와는 축이 다르다 — 저쪽은
    # "노드-에어컨", 이쪽은 "노드-허브" 소속이다.
    # NOTE **최종 검수 지적(중간, 3번, 2026-09-21) — 위 "옮기려면 먼저 그 허브에서
    # 떼야 한다"는 옛 주석이었고 지금은 틀렸다.** 최종 검수 결정 C(2026-09-21)로
    # **같은 매장**의 다른 허브에 있으면(또는 어느 매장에도 안 속했으면, 지적 2번)
    # 이 코드 대신 배치가 노드를 그 자리에서 옮긴다 — 떼는 절차가 필요 없다. 이 코드는
    # 이제 **다른 매장** 충돌에만 난다. 그때 사람이 할 다음 행동은 "떼기"가 아니라
    # "그 매장에서 먼저 정리하기"다 — `AppException.detail` 이 그 안내와 허브·매장
    # 이름을 싣는다(`node_placement_service._cross_store_conflict_detail`, 이 파일
    # 밖으로 안 나가는 헬퍼 — 부르는 자리는 `NodePlacementService.attach` 의 `decide`).
    NODE_PLACED_ON_OTHER_HUB = (HTTPStatus.CONFLICT, "다른 허브에 이미 배치된 노드입니다")
    # 409: 허브가 보고한(또는 기본) capacity 한도를 넘겨 배치하려 했다 — 그 허브의
    # 폐기 안 된 노드 수가 이미 한도(`HubWhitelistService.limit_for`)에 닿았다
    # (허브 화이트리스트 설계 §3 D7). 관리자가 다른 노드를 먼저 빼야 한다.
    HUB_NODE_LIMIT_EXCEEDED = (HTTPStatus.CONFLICT, "허브에 배치할 수 있는 노드 수를 초과했습니다")
    # 409: 되돌리기(unplace)가 **한 번이라도 보고한 적 있는** 노드를 대상으로 왔다. 배치
    # 실수를 되돌리는 창구라 미보고 행에만 되고, 이미 보고한 행은 지우면 그 노드가 쌓은
    # 리딩·명령 이력의 매장 귀속이 사라진다(허브 화이트리스트 설계 §3 D4). 이미 보고한
    # 노드를 다른 허브로 옮기는 것은 이번 판의 범위 밖이다.
    NODE_ALREADY_REPORTED = (HTTPStatus.CONFLICT, "이미 보고한 적 있는 노드는 뗄 수 없습니다")
    # 409: 노드가 보고해 온 MAC 이 대장·게이트는 통과했지만, 배치 줄(`nodes`)의 주인이
    # **이미 다른 허브**다. `NodeRepository.announce` 가 이 경우 소속을 안 바꾸고 `None`을
    # 돌려주고(허브 화이트리스트 설계 §3 D8), `DeviceAssignmentService.upsert_node` 가 그
    # `None` 을 이 코드로 번역한다. `NODE_PLACED_ON_OTHER_HUB`(관리자가 배치를 시도할
    # 때)와 다른 코드인 이유는 창구가 다르기 때문이다 — 저쪽은 사람이 누른 배치 요청의
    # 거부, 이쪽은 기기가 스스로 보낸 보고가 조용히 버려진 것의 사후 신호다.
    NODE_HUB_MISMATCH = (HTTPStatus.CONFLICT, "다른 허브가 이미 주인인 노드입니다")
    # 409: `NodeRepository.attach` 의 `INSERT ... ON CONFLICT (mac_address) DO NOTHING` 이
    # 0행일 때 — 같은 MAC 을 두 트랜잭션이 동시에 "아직 없다"고 보고 각자 새 배치를
    # 넣으려다 진 쪽이다(허브 화이트리스트 설계 §12 "동시 배치 경합"). 다시 시도하면
    # 이긴 쪽이 이미 만든 행을 `existing` 으로 보고 정상 판정(멱등/다른 허브)으로 간다.
    NODE_PLACEMENT_CONFLICT = (HTTPStatus.CONFLICT, "같은 노드가 동시에 배치되었습니다 — 다시 시도하세요")
    # 정본 U(`DeviceCommandRepository.update`)의 대상 부재. U 규약이 `-> E` 고정이라
    # 없는 행을 0행 갱신으로 삼키지 못하고 도메인 예외로 말한다.
    COMMAND_NOT_FOUND = (HTTPStatus.NOT_FOUND, "명령을 찾을 수 없습니다")
    # 갈 수 없는 명령 상태 전이(예: 보내지 않은 명령을 ACKED 로, 이미 끝난 명령을 다시).
    # 판정은 DeviceCommand 엔티티가 진다 — 어디로 갈 수 있는지는 명령 자신만 보면 안다.
    # DB CHECK 두 개(`ck_device_commands_sent_at`·`…_acked_at`)와 짝이다.
    COMMAND_TRANSITION_FORBIDDEN = (
        HTTPStatus.CONFLICT,
        "명령 상태를 그 상태로 바꿀 수 없습니다",
    )
    # 명령 종류에 맞는 타겟(에어컨/노드/허브)이 없음. 저장 제약 셋과 짝
    # (`ck_device_commands_ir_target`·`…_node_target`·`…_hub_target`).
    COMMAND_TARGET_MISSING = (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "명령 종류에 맞는 대상 장치가 없습니다",
    )
    # 수동 명령인데 지시한 회원이 없음 — 누가 눌렀는지 모르면 감사할 수 없다.
    # 저장 제약 `ck_device_commands_manual_source` 와 짝.
    COMMAND_ACTOR_MISSING = (
        HTTPStatus.UNPROCESSABLE_ENTITY,
        "수동 명령에는 지시한 회원이 필요합니다",
    )
    # `DeviceCommand.to_command` 가 아직 비어 있다 — 프로토콜 개편 뒤에 채운다(백로그 F-13).
    # 자리를 먼저 잡아 두는 이유는 §5 참조.
    COMMAND_WIRE_NOT_IMPLEMENTED = (
        HTTPStatus.NOT_IMPLEMENTED,
        "장치 발행 형태 변환이 아직 연결되지 않았습니다",
    )
    # 에어컨 기본정보 값 규칙 — 판정은 Aircon 엔티티가 진다(`_clean`).
    # 빈 값과 짧은 값을 가르는 이유는 사용자에게 다른 말을 해줘야 하기 때문이다
    # ("입력하세요" ↔ "너무 짧습니다"). Store 쪽 `STORE_PROFILE_FIELD_*` 과 같은 계보.
    AIRCON_PROFILE_FIELD_EMPTY = (HTTPStatus.BAD_REQUEST, "에어컨 정보에 빈 값을 넣을 수 없습니다")
    AIRCON_PROFILE_FIELD_TOO_SHORT = (HTTPStatus.BAD_REQUEST, "에어컨 정보가 너무 짧습니다")
    AIRCON_PROFILE_FIELD_TOO_LONG = (HTTPStatus.BAD_REQUEST, "에어컨 정보가 너무 깁니다")
    # NOTE 발동처 0 — 무변경 PATCH 가 200 이라 `Aircon.change_*` 에 이것을 내는 거부 분기가
    # 없다. 에러코드 삭제는 카탈로그 계약 변경이라 별건으로 둔다.
    AIRCON_PROFILE_NOT_CHANGED = (HTTPStatus.BAD_REQUEST, "바뀌는 에어컨 정보가 없습니다")
    # 정격 냉방출력이 저장 가능한 범위 밖. 저장 제약 `ck_aircons_rated_kw`(> 0) 와 짝이되
    # 컬럼이 `numeric(10, 2)` 라 반올림 뒤 0 이 되는 값도 여기서 막는다.
    AIRCON_RATED_KW_INVALID = (HTTPStatus.BAD_REQUEST, "정격 냉방출력이 허용 범위를 벗어났습니다")
    NODE_TYPE_MISMATCH = (HTTPStatus.BAD_REQUEST, "노드 타입이 일치하지 않습니다")
    NODE_NOT_IN_STORE = (HTTPStatus.BAD_REQUEST, "해당 매장 소속 노드가 아닙니다")
    PAIR_EMPTY_REQUEST = (HTTPStatus.BAD_REQUEST, "페어링할 노드가 없습니다")
    # 한 배치 요청에 같은 node_type이 2개 이상 담긴 경우. '타입 불일치'(NODE_TYPE_MISMATCH)가
    # 아니라 '중복'이 원인이므로 별도 코드로 구분한다 — FE가 원인을 정확히 안내할 수 있게.
    PAIR_DUPLICATE_NODE_TYPE = (
        HTTPStatus.BAD_REQUEST,
        "같은 타입의 노드를 한 요청에 중복으로 페어링할 수 없습니다",
    )
    # 그 에어컨의 그 타입 슬롯이 이미 찼다. 위(PAIR_DUPLICATE_NODE_TYPE)는 "한 요청 안의
    # 중복"이고 이쪽은 "이미 저장된 것과의 충돌"이라 다른 상황이다.
    # 저장 제약 `uq_nodes_active_aircon_type`(에어컨당 살아있는 노드는 타입별 1개)과 짝.
    AIRCON_NODE_SLOT_TAKEN = (
        HTTPStatus.CONFLICT,
        "그 에어컨의 해당 타입 노드 슬롯이 이미 찼습니다",
    )
    DASHBOARD_AIRCON_NAME_TAKEN = (HTTPStatus.CONFLICT, "이미 매장에서 사용 중인 에어컨 이름입니다")
    DASHBOARD_AIRCON_NOT_FOUND = (HTTPStatus.NOT_FOUND, "Dashboard 에어컨 제어 대상을 찾을 수 없습니다")
    DASHBOARD_INVALID_CONTROL_PAYLOAD = (HTTPStatus.BAD_REQUEST, "유효하지 않은 Dashboard 제어 payload입니다")
