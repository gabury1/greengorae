"""기기 명령 조회 포트 — 엔티티 하나로 답할 수 없는 투영만 진다."""

from typing import Optional, Protocol, runtime_checkable

from app.core.ports.contracts.control import ManualControlTargetView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceCommandQueries(Protocol):
    """수동 제어 대상 조회 계약 — 조인 투영만 담는다."""

    def get_manual_control_target(
        self,
        store_id: str,
        aircon_id: str,
    ) -> Optional[ManualControlTargetView]:
        """수동 제어 명령을 보낼 수 있는 대상(허브·IR 노드 MAC)을 조회한다.

        Returns:
            aircon_id가 store_id 소속의 ACTIVE 에어컨이고, ONLINE/PROVISIONING
            상태의 IR 노드·허브가 매핑돼 있으면 그 대상. 조건을 만족하는 대상이
            없으면(에어컨 부재, 비활성, IR 노드 미배정, 허브·노드 오프라인 등)
            예외 없이 None.
        """
        ...

    def get_manual_control_targets(
        self,
        store_ids: list[str],
        aircon_ids: list[str],
    ) -> dict[str, ManualControlTargetView]:
        """여러 에어컨의 `get_manual_control_target` 을 한 번에 — 에어컨 id → 대상.

        에어컨마다 단건판과 같은 대상(IR 노드가 여럿이면 같은 것을 고른다)이다. `store_ids`
        밖 매장의 에어컨과 없는 에어컨은 키가 없다. 5분 틱이 매장 묶음마다 한 번 부른다.
        """
        ...
