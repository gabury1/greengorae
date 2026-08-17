"""application · Usecase — 관리자가 물건을 폐기 표시하고, 오폭을 되살린다.

한 축의 두 방향이라 한 파일에 산다. `retired_at` 하나를 찍고 지우는 것이 전부이고, 두
방향이 같은 컬럼·같은 정본 U 슬롯·같은 감사 모양을 쓴다 — 갈라 두면 되살림이 폐기와 다른
규칙으로 자라도 아무도 안 본다.

- 저장소에 `retire` 전용 슬롯을 두지 않는다. 그 경로가 하는 일이 정본 U 와 **같다** —
  같은 잠금(PK), 같은 엔티티 호출, 같은 통짜 저장(`suspend_member`·`archive_membership`
  과 같은 근거). 폐기가 별도 엔드포인트(POST/DELETE `/retire`)인 것은 채널 사정이고,
  저장 계층까지 갈래를 만들 이유는 아니다.
- 전이 판정도 엔티티가 진다 — `Device.retire`/`Device.restore` 둘 다 멱등이라 더블클릭·
  새로고침으로 같은 요청이 두 번 와도 500 이 안 난다.
- 트랜잭션을 열지 않는다 — 각 방향의 쓰기가 정본 U 호출 하나다.

NOTE **비대칭이 하나 있고, 그것이 이 파일의 요점이다.** 폐기는 배치 줄이 있으면 409 로
막지만 되살림은 아무것도 안 막는다. 폐기가 배치를 안 건드렸으므로 되살림도 안 건드리고,
막을 이유가 애초에 없다(설계 결정 Q3).
"""

from datetime import datetime
from typing import Callable

from app.common.clock import utc_now
from app.common.error import AppException, DeviceErrorCode
from app.core.application.device.device.placement_conflict import placement_detail
from app.core.application.device.device_audit import emit_device_audit
from app.core.application.device.result.device_result import DeviceResult
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.queries.device_queries import DeviceQueries
from app.core.ports.repositories.device_repository import DeviceRepository


class RetireDeviceUsecase:
    """폐기 — `retired_at` 을 찍는다. 배치 줄이 있으면 막는다."""

    def __init__(
        self,
        device_repository: DeviceRepository,
        device_queries: DeviceQueries,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_repository = device_repository
        self.device_queries = device_queries
        self.clock = clock

    def execute(self, *, admin: DashboardSession, mac_address: str) -> DeviceResult:
        """그 물건을 폐기로 표시한다.

        1. 배치 줄이 있으면 409 — 에러에 어느 매장·허브인지를 담는다.
        2. 폐기를 엔티티 전이 한 줄로 옮겨 정본 U 슬롯에 넘긴다. 대상 부재는 그 슬롯이
           404 로 던진다.
        3. 감사를 남기고 화면 계약으로 옮겨 낸다.

        **배치 판정이 먼저인데도 404 를 안 가린다.** 배치 줄은 대장 줄을 FK 로 가리키므로
        없는 MAC 에는 배치도 없다 — 1단계는 반드시 통과하고 2단계가 404 를 낸다.

        Args:
            admin: 폐기하는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 폐기할 물건. 채널이 canonical 로 접어 넘긴다.

        Returns:
            폐기 표시가 찍힌 물건의 화면 모양.

        Raises:
            AppException: 배치 줄이 있으면 DEVICE_DEPLOYED(409), 그 MAC 의 대장 줄이
                없으면 DEVICE_NOT_FOUND(404).
        """
        mac = MacAddress.model_validate(mac_address)

        placement = self.device_queries.find_device_placement(mac_address=mac)
        if placement is not None:
            raise AppException(
                DeviceErrorCode.DEVICE_DEPLOYED,
                detail=placement_detail(placement, action="폐기"),
            )

        now = self.clock()
        device = self.device_repository.update(mac_address=mac, mutate=lambda entity: entity.retire(now=now))

        emit_device_audit(
            event="device_retired",
            message="기기 폐기",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
        )
        return DeviceResult.of(device)


class RestoreDeviceUsecase:
    """되살림 — `retired_at` 만 지운다. **배치는 애초에 안 건드렸으므로 대칭이다.**"""

    def __init__(
        self,
        device_repository: DeviceRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        self.device_repository = device_repository
        self.clock = clock

    def execute(self, *, admin: DashboardSession, mac_address: str) -> DeviceResult:
        """폐기 표시를 지운다 — 오폭의 되돌림 경로다.

        1. 되살림을 엔티티 전이 한 줄로 옮겨 정본 U 슬롯에 넘긴다. 대상 부재는 그 슬롯이
           404 로 던지고, 폐기 아닌 물건에 보내면 엔티티가 멱등으로 통과시킨다.
        2. 감사를 남기고 화면 계약으로 옮겨 낸다.

        **배치 확인 단계가 없다.** 폐기가 배치를 안 건드렸으므로 되살림도 안 건드리고,
        막을 근거가 애초에 없다(설계 결정 Q3) — 폐기 쪽 1단계와 여기가 갈리는 자리다.

        **조회 포트를 안 받는다.** 막을 것이 없어 배치를 물을 이유가 없고, 안 쓰는 협력자를
        받으면 *이 유즈케이스가 배치를 본다*는 거짓 신호가 된다(`SuspendMemberUsecase` 가
        `admin` 을 안 받는 것과 같은 판단).

        Args:
            admin: 되살리는 관리자. `member_id` 가 감사에 실린다.
            mac_address: 되살릴 물건. 채널이 canonical 로 접어 넘긴다.

        Returns:
            폐기 표시가 지워진 물건의 화면 모양.

        Raises:
            AppException: 그 MAC 의 대장 줄이 없으면 DEVICE_NOT_FOUND(404).
        """
        mac = MacAddress.model_validate(mac_address)
        now = self.clock()
        device = self.device_repository.update(mac_address=mac, mutate=lambda entity: entity.restore(now=now))

        emit_device_audit(
            event="device_restored",
            message="기기 폐기 취소",
            admin=admin,
            mac_address=device.mac_address.value,
            device_type=device.device_type.value,
        )
        return DeviceResult.of(device)
