"""domain · Service — 대장에 살아 있는 물건인가를 한 곳에서 잰다."""

import logging
from dataclasses import dataclass

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.device_repository import DeviceRepository

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class RegistryCheck:
    """`check_many` 에 넘기는 한 건 — `require_in_registry` 의 세 인자와 같다."""

    mac_address: str
    expected: DeviceType | frozenset[DeviceType]
    role: str


class RegistryGateService:
    """대장 게이트 — 미등록·폐기·종류불일치를 한 판정으로 묶는다.

    `DeviceAssignmentService`(기기가 스스로 보고할 때)와 `NodePlacementService`(사람이
    노드를 허브에 배치할 때)가 이 인스턴스 하나를 주입받아 같은 판정을 공유한다.
    """

    def __init__(self, device_repository: DeviceRepository):
        self.device_repository = device_repository

    def require_in_registry(
        self,
        mac_address: str,
        *,
        expected: DeviceType | frozenset[DeviceType],
        role: str,
    ) -> Device:
        """대장에 살아 있는 물건인가 — 아니면 거부한다. 통과하면 그 대장 줄을 돌려준다.

        표기가 안 맞는 MAC 도 같은 거부로 접는다. 대장의 PK 는 canonical 표기라
        (`MacAddress`) 접히지 않는 값은 **어떤 대장 줄과도 못 맞고**, 그대로 저장소까지
        내려보내면 조회가 조용히 0행이 되거나 FK 가 500 으로 터진다. 사유만 갈라 남긴다.

        **종류까지 잰다.** 저장 제약은 축이 둘인데(존재 + 종류, 복합 FK 둘) 이 게이트가
        한쪽만 서면 나머지 축의 거절이 그대로 `IntegrityError` 로 올라간다 — 이 게이트가
        없애려던 바로 그 실패 모양이다. 대장은 사람이 적는 것이고 신고는 기기가 하는 것이라
        둘이 갈리는 경로가 실재한다: 다시 구워 종류가 바뀐 기기를 대장 전환 없이 꽂는 것.

        Args:
            mac_address: 기기가 보고해 온(또는 관리자가 입력한) 표기 그대로의 MAC.
            expected: 이 신고가 주장하는 종류. `DeviceType` 하나면 "정확히 이 종류만",
                `frozenset[DeviceType]` 이면 "이 집합 중 아무거나". 대장이 적어 둔 것이
                그 범위 밖이면 거부한다.
            role: 로그에 남길 자리 이름(`hub` · `node`). 거부된 MAC 이 허브로 왔는지
                노드로 왔는지가 현장에서 다른 행동을 부른다.

        Returns:
            대장 줄(`Device`). 호출자가 이후 판정(예: 상위 허브 조회)에 재사용한다.

        Raises:
            AppException: DEVICE_NOT_REGISTERED(대장에 없거나 표기가 MAC 이 아니다) ·
                DEVICE_RETIRED(폐기된 물건이 다시 꽂혔다) ·
                DEVICE_TYPE_MISMATCH(대장이 적은 종류와 신고가 다르다).
        """
        try:
            key = MacAddress(value=mac_address)
        except ValueError:
            self._reject(mac_address, role=role, reason="malformed_mac")
            raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)

        verdict = self._judge(key, self.device_repository.find(mac_address=key), expected=expected, role=role)
        if isinstance(verdict, AppException):
            raise verdict
        return verdict

    def check_many(self, checks: list[RegistryCheck]) -> list[Device | AppException]:
        """`require_in_registry` 의 묶음판 — 대장을 **한 번** 읽고 건마다 같은 판정을 낸다.

        돌려주는 목록은 `checks` 와 순서 · 길이가 같고, 건마다 통과한 대장 줄이거나 거부
        예외다(던지지 않는다 — 한 건의 거부가 묶음의 나머지를 멈추지 않게). 거부 로그
        `device_announce_rejected` 는 건마다 단건과 같은 사유로 남는다. 같은 MAC 을 여러 번
        넘기지 않는 것은 부르는 쪽의 몫이다(넘기면 로그도 그만큼 남는다).

        Raises:
            대장 조회의 DB 오류는 그대로 올린다.
        """
        devices = self.read_many([check.mac_address for check in checks])
        return [self.judge(check, devices) for check in checks]

    def read_many(self, mac_addresses: list[str]) -> dict[str, Device]:
        """대장을 한 번 읽어 MAC → 대장 줄로 준다. 판정은 하지 않는다 — `judge` 가 한다.

        판정을 나눠 두는 까닭은 부르는 쪽이 앞의 판정을 보고 뒤의 판정을 건너뛸 수 있게
        하려는 것이다. 허브가 거부되면 그 쌍의 노드는 묻지 않는다(단건과 같다).

        Args:
            mac_addresses: 읽을 MAC. MAC 이 아닌 값은 빼고 읽는다(그 판정은 `judge` 가 거부한다).
        Returns:
            대장에 있는 것만 담은 MAC(대문자 · 콜론) → 대장 줄.
        Raises:
            대장 조회의 DB 오류는 그대로 올린다.
        """
        keys: list[MacAddress] = []
        for mac_address in mac_addresses:
            try:
                keys.append(MacAddress(value=mac_address))
            except ValueError:
                continue
        found = self.device_repository.find_all(mac_addresses=keys) if keys else []
        return {device.mac_address.value: device for device in found}

    def judge(self, check: RegistryCheck, devices: dict[str, Device]) -> Device | AppException:
        """`read_many` 가 읽어 둔 대장으로 한 건을 판정한다. 판정과 거부 로그는 단건과 같다.

        Returns:
            통과한 대장 줄이거나 거부 예외다(던지지 않는다).
        """
        try:
            key = MacAddress(value=check.mac_address)
        except ValueError:
            self._reject(check.mac_address, role=check.role, reason="malformed_mac")
            return AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)
        return self._judge(key, devices.get(key.value), expected=check.expected, role=check.role)

    def _judge(
        self,
        key: MacAddress,
        device: Device | None,
        *,
        expected: DeviceType | frozenset[DeviceType],
        role: str,
    ) -> Device | AppException:
        """대장 줄 하나로 판정한다. 단건과 묶음이 이 한 벌을 쓴다 — 거부면 로그를 남기고 예외를 돌려준다."""
        if device is None:
            self._reject(key.value, role=role, reason="unregistered")
            return AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)
        # 판정을 여기서 다시 적지 않는다(`retired_at is not None`) — 폐기의 뜻이 바뀌는 날
        # 한쪽만 고치는 사고가 난다. 정본은 도메인의 `is_retired_state` 다.
        if device.is_retired():
            self._reject(key.value, role=role, reason="retired")
            return AppException(DeviceErrorCode.DEVICE_RETIRED)
        allowed = {expected} if isinstance(expected, DeviceType) else expected
        if device.device_type not in allowed:
            self._reject(key.value, role=role, reason="type_mismatch")
            wanted = "/".join(sorted(t.value for t in allowed))
            return AppException(
                DeviceErrorCode.DEVICE_TYPE_MISMATCH,
                detail=(f"대장은 {device.device_type.value} 로 적혀 있는데 {wanted} 로 보고해 왔습니다"),
            )
        return device

    def _reject(self, mac_address: str, *, role: str, reason: str) -> None:
        """거부를 관측 가능하게 남긴다 — **MAC 과 사유가 함께 있어야 쓸모가 있다.**

        허브 게이트의 유일한 호출부(`ReportService.process_report`)가 이 예외를 **삼킨다** —
        리포트 파이프라인을 멈추지 않기 위해서다. 그래서 거부의 흔적은 응답이 아니라 이
        로그뿐이고, 여기가 비면 *"기기를 꽂았는데 대시보드에 안 뜬다"* 의 원인을 밖에서 못
        가린다. 노드 배치 게이트(`NodePlacementService`)는 사람의 창구라 예외가 응답으로도
        나가지만, 로그는 같은 판정이니 같은 자리에서 남긴다.

        `log_group` 이 `security` 인 것은 이 판정이 **모르는 하드웨어가 조용히 들어오는
        것을 막는 문**이기 때문이다(`auth_token_reuse` 와 같은 결). 리포트 수신 자체를
        세는 `telemetry` 와 섞으면 거부가 정상 트래픽에 묻힌다.
        """
        logger.info(
            "대장에 없는 기기의 보고를 거부했다",
            extra={
                "_obs": {
                    "event": "device_announce_rejected",
                    "log_group": "security",
                    "payload": {"mac_address": mac_address, "role": role, "reason": reason},
                }
            },
        )
