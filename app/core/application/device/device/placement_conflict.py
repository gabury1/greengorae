"""application · Helper — 배치 줄 때문에 막힌 요청의 사람 말 만들기.

목적: 삭제·폐기가 409 로 막힐 때 **어느 매장 어느 허브인지**를 에러 메시지에 실어 다음
행동(거기서 먼저 떼기)을 알린다. 설계 결정 Q3 이 그 자리를 명시했다 — *"에러에 어느
매장·허브인지를 담는다."*

경계: 판정하지 않는다. 막을지 말지는 부르는 유즈케이스가 이미 정했고 여기는 문장만 만든다.

왜 한 자리인가: 소비자가 둘(`DeleteDeviceUsecase`·`RetireDeviceUsecase`)인데 각자 조립하면
같은 상황이 두 문장으로 나가고, 대시보드가 그 둘을 따로 읽게 된다. `device_audit` 이 감사에
대해 하는 것과 같은 이유다.
"""

from app.core.ports.contracts.device import DevicePlacementView


def placement_detail(placement: DevicePlacementView, *, action: str) -> str:
    """배치 줄 하나를 "왜 막혔고 어디를 봐야 하나" 한 줄로 옮긴다.

    **매장이 빌 수 있다.** 배치 줄은 있는데 그 허브가 아직 어느 매장에도 안 붙은 상태가
    실재한다(`hubs.store_id` 가 nullable). 그때 매장 자리를 지어내지 않고 허브만 댄다 —
    없는 매장 이름을 채우면 사람이 그 매장을 찾으러 간다.

    NOTE **"배치를 해제하세요" 라고 말하지 않는다.** 매장에서 떼는 창구
    (`DELETE /stores/{id}/hubs/{id}`)는 `hubs.store_id` 를 비울 뿐 **배치 줄은 남긴다**
    (`HubService.unassign`). 그런데 막는 기준은 매장 유무가 아니라 배치 줄의 존재라, 시킨 대로
    해제해도 같은 409 가 다시 난다 — 매장 이름만 빠진 채로. 배치 줄을 지우는 경로는 아직 레포에
    없으므로(허브·노드 포트에 D 슬롯이 없다) **되는 절차를 아는 척하지 않고 사실만 말한다.**

    Args:
        placement: 막은 배치 줄.
        action: 막힌 행위("삭제"·"폐기"). 문장의 주어가 되므로 부르는 쪽이 소유한다.

    Returns:
        `AppException.detail` 에 그대로 실릴 한 줄.
    """
    where = f"허브 '{placement.hub_name}'"
    if placement.store_name is not None:
        where = f"매장 '{placement.store_name}' 의 {where}"
    return f"{where} 에 배치돼 있어 {action}할 수 없습니다 — 배치 줄이 남아 있는 물건입니다"
