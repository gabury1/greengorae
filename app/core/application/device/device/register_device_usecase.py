"""application · Usecase — 관리자가 물건 한 대를 기기 대장에 올린다.

대시보드가 보낸 값으로 대장 한 줄을 만들어 저장하고, 누가 올렸는지를 감사로 남긴다. 시각을
읽어 도메인에 내려보내고, 결과를 화면 계약(`DeviceResult`)으로 옮긴다. 값 규칙은 지지
않는다 — 길이는 채널 DTO 가, MAC 표기와 종류 어휘는 값객체·Enum 이 진다.

- 밟는 순서: 중복 확인·엔티티 생성·저장 → 등록 감사 → 화면 계약으로 조립.
- 규칙을 맡기는 협력자: `DeviceRegistrationService`(MAC 중복 판정 · 엔티티 조립 · 저장).
- 트랜잭션을 열지 않는다 — 저장은 `DeviceRegistrationService.register` 호출 하나로 끝난다.
- **폴더가 `device/device/` 인 것은 의도다**(설계 결정 D13). `aircon/`·`hub/`·`node/` 가
  엔티티별 폴더라 대장도 같은 결로 자기 폴더를 갖는다 — 원래 이 이름의 자리를 나머지가
  차지하고 있었을 뿐이다.
"""

from datetime import datetime
from typing import Callable, Optional

from app.common.clock import utc_now
from app.core.application.device.device_audit import emit_device_audit
from app.core.application.device.result.device_result import DeviceResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.services.device.device_registration_service import (
    DeviceRegistrationService,
)


class RegisterDeviceUsecase:
    """기기 대장 등록 유즈케이스.

    NOTE **등록은 배치를 만들지 않는다.** 이 창구가 손대는 것은 `devices` 한 줄뿐이고,
    논리단말(`hubs`/`nodes`)은 기기가 실제로 켜져서 `announce` 를 보낼 때 생긴다. 그래서
    등록 직후 응답의 `store_id`·`store_name` 은 언제나 비어 있다 — 누락이 아니라 창고에
    있다는 뜻이다.
    """

    def __init__(
        self,
        device_registration_service: DeviceRegistrationService,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_registration_service = device_registration_service
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        mac_address: str,
        device_type: DeviceType,
        serial_no: Optional[str] = None,
        model: Optional[str] = None,
        firmware_version: Optional[str] = None,
        note: Optional[str] = None,
    ) -> DeviceResult:
        """물건 한 대를 대장에 올린다.

        1. 같은 MAC 이 이미 있는지 보고, 없으면 엔티티를 만들어 `DeviceRegistrationService`
           로 저장한다.
        2. 누가 올렸는지 감사로 남긴다 — 저장 뒤여야 거짓이 안 된다.
        3. 화면 계약(`DeviceResult`)으로 옮겨 낸다.

        Args:
            admin: 등록하는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 하드웨어가 각인해 온 MAC. 형식 거부는 채널 DTO 가 값객체를 빌려
                이미 걸었고, canonical 로 접는 것은 엔티티가 한 번 더 한다.
            device_type: `HUB` · `SENSOR_NODE` · `IR_NODE`.
            serial_no, model, firmware_version, note: 선택 값. 미입력이면 None 그대로 저장된다.

        Returns:
            등록된 물건의 화면 모양. 이것이 응답 본문 자체다. 배치 자리 둘은 비어 있다.

        Raises:
            AppException: 같은 MAC 이 이미 대장에 있으면 DEVICE_ALREADY_REGISTERED(409).
        """

        # 1 중복 확인 · 엔티티 생성 · 저장. 셋이 한 자리인 것은 그 사이가 곧 창이어서다 —
        #   확인과 저장을 갈라 유즈케이스가 쥐면 그 틈에 남이 같은 MAC 을 넣는다.
        device = self.device_registration_service.register(
            mac_address,
            device_type,
            serial_no,
            model,
            firmware_version,
            note,
            now=self.clock(),
        )

        # 2 감사. **저장 뒤여야 한다** — 실패하면 예외로 여기 못 오므로 "등록됐다" 가
        #   거짓이 되지 않는다.
        emit_device_audit(
            event="device_registered",
            message="기기 대장 등록",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
            serial_no=device.serial_no,
        )

        # 3 화면 모양으로 옮긴다 — 엔티티를 그대로 내보내지 않는다. 배치 자리 둘은 안
        #   넘긴다: 등록이 만드는 것은 대장 한 줄뿐이라 언제나 창고다.
        return DeviceResult.of(device)
