"""에어컨 삭제 유스케이스."""

from uuid import UUID
from app.core.domain.services.device.aircon_service import AirconService


class DeleteAirconUsecase:
    """에어컨 삭제 유즈케이스.

    실행 흐름:
        1. 원자 `decommission` 한 번 — 매장 경계 확인·노드 해제·에어컨 삭제가
           저장소의 한 트랜잭션 안에서 일어난다
        2. 함께 해제된 노드 수를 반환

    전에는 여기가 조율자였다: 존재 확인(get_detail) → `NodeService.unpair_all`
    (nodes 해제) → `AirconService.delete`(aircons 삭제). 세 호출이 각각 다른
    트랜잭션이라 그 사이가 열려 있었고, `nodes.aircon_id` FK 가 `ondelete=NO ACTION`
    이라 틈에 페어링이 끼면 DELETE 가 막혀 **번역 없는 500** 이 됐다. 조율로는 못 닫는
    창이라 순서를 저장소 한 문장 묶음으로 내렸다 — usecase 가 얇아진 것이 그 결과다.
    """

    def __init__(self, aircon_service: AirconService):
        self._aircon_service = aircon_service

    def execute(self, store_id: UUID, aircon_id: UUID) -> int:
        """에어컨에 배정된 노드를 전부 해제하면서 에어컨을 삭제한다.

        Returns:
            해제된 노드 수. 라우터가 `{"unpaired_nodes": n}` 으로 내보낸다.

        Raises:
            AppException(DeviceErrorCode.AIRCON_NOT_FOUND): 대상이 없거나 타 매장 소유일 때.
                판정은 저장소의 잠그는 SELECT(매장 술어 포함)가 진다 — 남의 매장 에어컨
                삭제 시도는 그 0행에서 멈춘다.
        """
        return self._aircon_service.decommission(store_id, aircon_id)
