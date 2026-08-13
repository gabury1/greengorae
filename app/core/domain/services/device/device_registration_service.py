"""domain · Service — 사람이 들고 온 물건 하나를 기기 대장(`devices`)에 올린다.

창고에 들어온 하드웨어를 서버가 아는 물건으로 세운다. 이 판정은 기기를 아직 세우기 전이라
붙일 인스턴스가 없다 — *"이 MAC 이 이미 대장에 있나"* 는 한 엔티티가 아니라 **대장 전체**를
봐야 답이 나오므로 `Device` 안에 담기지 않는다.

NOTE **이 이름은 물려받은 것이다.** 2026-08-13 이전의 `DeviceRegistrationService` 는 대장이
아니라 배치 줄(`hubs`/`nodes`) upsert 를 했고, `register`(대장 등록) / `assign`(배치·매장
할당) 을 가르면서 `DeviceAssignmentService` 로 자리를 옮겼다. 그 파일이 비워 둔 자리가
여기다 — 이 서비스에 배치 어휘를 들이지 마라.

- register: MAC 중복이면 DEVICE_ALREADY_REGISTERED 로 거부하고, 통과한 것만 엔티티로 세워
  정본 C 슬롯에 내린다. 값 규칙은 걸지 않는다(`register` 본문 참조).
- 트랜잭션을 열지 않는다 — 쓰기가 `DeviceRepository.create` 호출 하나다.

주요 협력자
- `DeviceRepository`(포트): 대장 정본. 존재 확인(`find`)과 등록(`create`).
- `Device`(엔티티): 필드 계약과 시각의 자리. **팩토리가 없어 생성자로 직접 세운다** —
  PK 가 하드웨어의 MAC 이라 채번할 것이 없다(그 엔티티 docstring).
- `MacAddress`(값객체): 표기 정규화와 거부. `Device` 가 필드 타입으로 물어 온다.
- `AppException` / `DeviceErrorCode`: 중복 등록을 도메인 실패로 표현.
"""

from datetime import datetime
from typing import Optional

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.ports.repositories.device_repository import DeviceRepository


class DeviceRegistrationService:
    def __init__(self, device_repository: DeviceRepository):
        self.device_repository = device_repository

    def register(
        self,
        mac_address: str,
        device_type: DeviceType,
        serial_no: Optional[str] = None,
        model: Optional[str] = None,
        firmware_version: Optional[str] = None,
        note: Optional[str] = None,
        *,
        now: datetime,
    ) -> Device:
        """물건 한 줄을 대장에 올린다.

        **값 규칙은 여기서 짓지 않는다.** MAC 표기는 `MacAddress` 가, 종류 어휘는
        `DeviceType` 이, 메모 길이는 채널 DTO 가 이미 졌다. 이 서비스가 지는 판정은
        *"이 MAC 이 이미 대장에 있나"* 하나다.

        Args:
            mac_address: 하드웨어가 각인해 온 MAC. 표기가 흔들려 있어도 엔티티를 세우는
                순간 `MacAddress` 가 canonical 로 접는다 — 그래서 **엔티티를 먼저 세우고
                그 값으로** 조회한다. 원문으로 조회하면 `aabbccddee01` 이 이미 있는
                `AA:BB:CC:DD:EE:01` 을 못 찾아 중복이 통과한다.
            device_type: `HUB` · `SENSOR_NODE` · `IR_NODE`. 조립한 사람이 정한다.
            serial_no, model, firmware_version, note: 선택. 미입력이면 None 그대로 저장된다.
            now: 등록 시각. `created_at`·`updated_at` 둘 다 이 값이다.

        Returns:
            저장된 대장 한 줄. `RETURNING` 행으로 재구성한 것이라 저장이 값을 손대면
            그 사실이 따라 나온다.

        Raises:
            AppException: 같은 MAC 이 이미 대장에 있으면 DEVICE_ALREADY_REGISTERED(409).
        """
        device = Device(
            mac_address=mac_address,
            device_type=device_type,
            serial_no=serial_no,
            model=model,
            firmware_version=firmware_version,
            note=note,
            created_at=now,
            updated_at=now,
        )

        # 무결성은 DB PK(`pk_devices`)가 지킨다 — 여기서 선검증하는 건 IntegrityError(500)
        # 대신 DEVICE_ALREADY_REGISTERED(409)를 주기 위해서다(`AirconService.create` 의
        # 매장 선검증과 같은 근거). 조회와 INSERT 사이의 창은 남지만, 그 창으로 들어온
        # 두 번째 등록은 PK 가 거절하므로 **틀린 값이 앉지는 않는다** — 사람이 손으로 한 줄씩
        # 올리는 창구라 그 창에 두 요청이 겹칠 일도 실질적으로 없다.
        #
        # `serial_no` 중복(`uq_devices_serial_no`)은 여기서 안 본다. 그 열쇠로 찾는 슬롯
        # (`DeviceRepository.find_by`)의 첫 소비자는 수정 슬라이스이고, 오늘 대장의
        # `serial_no` 는 전 행이 비어 있어(Postgres UNIQUE 는 NULL 을 여러 줄 허용) 겹칠
        # 값 자체가 없다.
        if self.device_repository.find(mac_address=device.mac_address) is not None:
            raise AppException(DeviceErrorCode.DEVICE_ALREADY_REGISTERED)

        return self.device_repository.create(device)
