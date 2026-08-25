"""application · Helper — 배치 줄이 있으면 그 자리에서 막고, 왜 막혔는지를 사람 말로 댄다.

목적: 삭제·폐기·용도 전환이 409 로 막힐 때 **어느 매장 어느 허브인지**를 에러 메시지에 실어
다음 행동(거기서 먼저 떼기)을 알린다. 설계 결정 Q3 이 그 자리를 명시했다 — *"에러에 어느
매장·허브인지를 담는다."*

경계: **부르는 자리는 정하지 않는다.** 세 창구가 각자 자기 순서대로 이 게이트를 부른다 —
폐기는 맨 앞이고(404 는 뒤따르는 U 슬롯이 낸다), 삭제는 존재 확인(404) 뒤, `_convert` 는
존재 확인과 `can_change_type`(영구 사실) 뒤다. 그 순서가 안내를 정하므로 유즈케이스가 계속
소유한다.

왜 한 자리인가: 소비자가 셋(`DeleteDeviceUsecase`·`RetireDeviceUsecase`·
`UpdateDeviceUsecase._convert`)인데 각자 조회하고 각자 조립하면 같은 상황이 세 문장으로
나가고, 대시보드가 그 셋을 따로 읽게 된다. 한 창구만 고쳐도 나머지 둘이 조용히 옛 규칙으로
남는 것도 같은 이유다. `device_audit` 이 감사에 대해 하는 것과 같은 자리다.

**도메인 서비스로 올리지 않는다.** `DevicePlacementView` 는 조회 투영이라 도메인 계층으로
들이면 층 계약(`lint-imports`)이 걸린다. 배치 판정이 응용에 남는 근거가 그것이다.
"""

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.contracts.device import DevicePlacementView
from app.core.ports.queries.device_queries import DeviceQueries


def ensure_not_deployed(device_queries: DeviceQueries, mac_address: MacAddress, *, action: str) -> None:
    """배치 줄이 있으면 409 로 막는다. 창고 물건이면 아무 일도 안 한다.

    조회와 거절이 한 호출이다. 갈라 두면 부르는 쪽이 투영을 받아 `is not None` 을 각자
    적게 되고, 그 술어가 세 벌이 되는 순간 *"배치란 무엇인가"* 가 창구마다 달라진다 —
    지금 판정은 **투영의 존재 자체**다(`DevicePlacementView` docstring).

    Args:
        device_queries: 배치 줄을 아는 조회 포트.
        mac_address: 물어볼 물건.
        action: 막힌 행위("삭제"·"폐기"·"용도 전환"). 문장의 주어가 되므로 부르는 쪽이
            소유한다 — 이 헬퍼는 그 단어를 고르지 않는다.

    Raises:
        AppException: 배치 줄이 있으면 DEVICE_DEPLOYED(409).
    """
    placement = device_queries.find_device_placement(mac_address=mac_address)
    if placement is None:
        return
    raise AppException(
        DeviceErrorCode.DEVICE_DEPLOYED,
        detail=_placement_detail(placement, action=action),
    )


def _placement_detail(placement: DevicePlacementView, *, action: str) -> str:
    """배치 줄 하나를 "왜 막혔고 어디를 봐야 하나" 한 줄로 옮긴다.

    **매장이 빌 수 있다.** 배치 줄은 있는데 그 허브가 아직 어느 매장에도 안 붙은 상태가
    실재한다(`hubs.store_id` 가 nullable). 그때 매장 자리를 지어내지 않고 허브만 댄다 —
    없는 매장 이름을 채우면 사람이 그 매장을 찾으러 간다.

    NOTE **"배치를 해제하세요" 라고 말하지 않는다.** 매장에서 떼는 창구
    (`DELETE /stores/{id}/hubs/{id}`)는 `hubs.store_id` 를 비울 뿐 **배치 줄은 남긴다**
    (`HubService.unassign`). 그런데 막는 기준은 매장 유무가 아니라 배치 줄의 존재라, 시킨 대로
    해제해도 같은 409 가 다시 난다 — 매장 이름만 빠진 채로. 배치 줄을 지우는 경로는 아직 레포에
    없으므로(허브·노드 포트에 D 슬롯이 없다) **되는 절차를 아는 척하지 않고 사실만 말한다.**

    모듈 밖으로 내보내지 않는다. 문장만 빌려 가는 소비자가 생기면 조회·판정 없이 같은 409 를
    조립하는 네 번째 자리가 열린다 — 이 파일이 접으려는 것이 바로 그것이다.

    Args:
        placement: 막은 배치 줄.
        action: 막힌 행위. 위 게이트가 그대로 넘긴다.

    Returns:
        `AppException.detail` 에 그대로 실릴 한 줄.
    """
    where = f"허브 '{placement.hub_name}'"
    if placement.store_name is not None:
        where = f"매장 '{placement.store_name}' 의 {where}"
    return f"{where} 에 배치돼 있어 {action}할 수 없습니다 — 배치 줄이 남아 있는 물건입니다"
