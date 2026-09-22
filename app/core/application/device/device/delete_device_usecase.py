"""application · Usecase — 관리자가 잘못 올린 대장 한 줄을 지운다."""

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.device.placement_conflict import ensure_not_deployed
from app.core.application.device.device_audit import emit_device_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.repositories.device_repository import DeviceRepository


class DeleteDeviceUsecase:
    def __init__(self, device_repository: DeviceRepository, device_queries: DeviceQueries):
        self.device_repository = device_repository
        self.device_queries = device_queries

    def execute(self, *, admin: DashboardSession, mac_address: str) -> None:
        """대장 한 줄을 지운다. 배치 줄이 있으면 지우지 않는다.

        1. 대상을 읽는다 — 없으면 404. **감사에 실을 종류를 여기서 얻는다**(지운 뒤에는
           물어볼 곳이 없다).
        2. 배치 줄이 있으면 409. 저장소가 자식을 안 치우는 것과 짝이다 — 치우게 두면
           "폐기 대신 삭제를 눌러 배치가 사라지는" 사고가 열린다(정본 포트 `delete`).
        3. 지우고, 누가 지웠는지 남긴다.

        Args:
            admin: 지우는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 지울 물건. 채널이 canonical 로 접어 넘긴다.

        Returns:
            없음. 지웠다는 사실 말고 돌려줄 것이 없다 — 지운 물건의 값을 응답에 실으면
            그 모양이 "아직 있다"로 읽힌다.

        Raises:
            AppException: 그 MAC 의 대장 줄이 없으면 DEVICE_NOT_FOUND(404), 배치 줄이
                있으면 DEVICE_DEPLOYED(409). 뗀 노드(창고 취급)가 남긴
                이력(sensor_readings·device_commands)이 있으면
                DEVICE_HAS_HISTORY(409) — 저장소가 던진다(`PostgresDeviceRepository.
                delete`).
        """
        mac = MacAddress.model_validate(mac_address)

        # 1 부재는 404 다. `delete` 슬롯도 0행을 404 로 던지지만, 감사에 실을 `device_type`
        #   을 지운 뒤에는 알 수 없어 어차피 먼저 읽어야 한다.
        device = self.device_repository.find(mac_address=mac)
        if device is None:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)

        # 2 배치 판정. 판정과 삭제 사이에 노드가 배치되면 저장소가 잠금 안에서 다시 가려
        #   409 로 막는다. 허브는 FK 가 막는다 — 조용히 배치를 지우는 것보다 낫다(포트 NOTE).
        ensure_not_deployed(self.device_queries, mac, action="삭제")

        self.device_repository.delete(mac_address=mac)

        # 3 감사. **삭제 뒤여야 한다** — 실패하면 예외로 여기 못 오므로 "지웠다"가 거짓이
        #   되지 않는다.
        emit_device_audit(
            event="device_deleted",
            message="기기 대장 삭제",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
            serial_no=device.serial_no,
        )
