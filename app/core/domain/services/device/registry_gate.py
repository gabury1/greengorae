"""domain · Service — 대장에 살아 있는 물건인가를 한 곳에서 잰다.

기기가 스스로 보고해 올 때(`DeviceAssignmentService`)와 사람이 노드를 허브에 배치할 때
(`NodePlacementService`)는 서로 다른 창구지만 **같은 질문**을 묻는다 — "이 MAC 이 대장에
있고, 폐기 안 됐고, 신고한 종류와 대장의 종류가 같은가". 그 판정을 창구마다 새로 쓰면 한쪽만
자란다(`DeviceAssignmentService` 의 옛 `_require_in_registry` docstring이 그 실제 사고를
적어 뒀다) — 그래서 자유 함수 하나로 뽑아 양쪽이 같은 함수를 부른다(정본 문서 §3 D9).

**클래스가 아니라 자유 함수다.** 이 레포의 일반 규칙(도메인 서비스는 항상 클래스, 2026-08-25
결정)의 예외다 — 이 게이트는 협력자를 하나도 쥐지 않고(`device_repository` 를 매 호출마다
인자로 받을 뿐 생성자로 주입받아 들고 있지 않는다) 호출자 둘이 이미 각자의 클래스(
`DeviceAssignmentService`·`NodePlacementService`)에 산다. 그 둘에 각각 인스턴스를 심는
대신 함수 하나를 공유하는 쪽이 "같은 판정, 같은 코드"를 더 직접적으로 보장한다
(설계 결정 D9).

**`expected` 가 단일 종류거나 종류의 집합이다.** 허브 게이트는 "허브인가"(`DeviceType.HUB`)
하나만 묻고, 노드 배치 게이트는 "노드 종류 중 아무거나인가"(`{SENSOR_NODE, IR_NODE}`)를
묻는다 — 배치 API 가 구체적인 노드 종류를 안 받으므로 노드 쪽은 집합으로 느슨하게 잰다.
"""

import logging

from app.common.error import AppException, DeviceErrorCode
from app.core.domain.models.device.device import Device
from app.core.domain.models.device.enums.device_type import DeviceType
from app.core.domain.models.device.values.mac_address import MacAddress
from app.core.ports.repositories.device_repository import DeviceRepository

logger = logging.getLogger(__name__)


def require_in_registry(
    device_repository: DeviceRepository,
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
        device_repository: 대장 정본 포트. 이 함수가 매 호출마다 받는다 — 협력자로
            쥐고 있지 않는다(위 모듈 docstring — 클래스가 아니라 자유 함수인 근거).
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
        _reject(mac_address, role=role, reason="malformed_mac")
        raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)

    device = device_repository.find(mac_address=key)
    if device is None:
        _reject(key.value, role=role, reason="unregistered")
        raise AppException(DeviceErrorCode.DEVICE_NOT_REGISTERED)
    # 판정을 여기서 다시 적지 않는다(`retired_at is not None`) — 폐기의 뜻이 바뀌는 날
    # 한쪽만 고치는 사고가 난다. 정본은 도메인의 `is_retired_state` 다.
    if device.is_retired():
        _reject(key.value, role=role, reason="retired")
        raise AppException(DeviceErrorCode.DEVICE_RETIRED)
    allowed = {expected} if isinstance(expected, DeviceType) else expected
    if device.device_type not in allowed:
        _reject(key.value, role=role, reason="type_mismatch")
        wanted = "/".join(sorted(t.value for t in allowed))
        raise AppException(
            DeviceErrorCode.DEVICE_TYPE_MISMATCH,
            detail=(f"대장은 {device.device_type.value} 로 적혀 있는데 {wanted} 로 보고해 왔습니다"),
        )
    return device


def _reject(mac_address: str, *, role: str, reason: str) -> None:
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
