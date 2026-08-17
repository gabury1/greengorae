"""application · Usecase — 관리자가 잘못 올린 대장 한 줄을 지운다.

**폐기(`retire`)와 다르다.** 폐기는 *"있었던 물건이 수명을 다했다"* 라 이력이 남아야 하고
되돌릴 수 있어야 하지만, 삭제는 *"애초에 잘못 적었다"* 라 남을 이력이 없다. 특히 MAC 은
PK 라 고칠 수 없으므로, **오타 등록을 회수하는 유일한 길이 이 창구다** — 오타 기기는
announce 가 실제 MAC 으로 오기 때문에 언제나 미배치라 이 삭제가 막히지 않는다.

- 밟는 순서: 대상 확인(404) → 배치 줄 확인(409) → 삭제 → 감사.
- 규칙을 맡기는 협력자: `DeviceQueries.find_device_placement`(배치 판정) ·
  `DeviceRepository`(정본 R·D).
- 트랜잭션을 열지 않는다 — 쓰기가 `DeviceRepository.delete` 호출 하나다.
"""

from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.device.placement_conflict import placement_detail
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
                있으면 DEVICE_DEPLOYED(409).
        """
        mac = MacAddress.model_validate(mac_address)

        # 1 부재는 404 다. `delete` 슬롯도 0행을 404 로 던지지만, 감사에 실을 `device_type`
        #   을 지운 뒤에는 알 수 없어 어차피 먼저 읽어야 한다.
        device = self.device_repository.find(mac_address=mac)
        if device is None:
            raise AppException(DeviceErrorCode.DEVICE_NOT_FOUND)

        # 2 배치 판정. 창(판정과 삭제 사이에 announce 가 배치를 만드는 것)은 남지만 그때는
        #   FK 가 막는다 — 조용히 배치를 지우는 것보다 시끄러운 실패가 낫다(포트 NOTE).
        placement = self.device_queries.find_device_placement(mac_address=mac)
        if placement is not None:
            raise AppException(
                DeviceErrorCode.DEVICE_DEPLOYED,
                detail=placement_detail(placement, action="삭제"),
            )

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
