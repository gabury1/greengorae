"""기기 명령 조회 포트 — 엔티티 하나로 답할 수 없는 투영만 진다.

목적: 대시보드 수동 제어의 "쏠 수 있는 대상"을 에어컨·IR 노드·허브 조인으로 한 덩이로 내는 계약 정의.
핵심책임: 정본 포트(`ports.repositories.device_command_repository.DeviceCommandRepository`)가
          device_commands 레코드의 생성·상태 마킹을 지는 자리라면, 여기는 device_commands
          한 행으로는 답할 수 없는 것만 진다 — 에어컨+IR 노드+허브를 조인한 대상 투영.
주요 협력자:
  · 구현체 PostgresDeviceCommandQueries(outbound 어댑터) — 정본 구현
    (PostgresDeviceCommandRepository)과 파일이 갈려 있다 — import-linter 독립성 계약이
    파일 단위라 서로 import 하지 않는다. 대상 조회 본문은 조회 구현 안에 있다(2026-08-03:
    정본 쪽이 INSERT 전에 재조회하던 것을 걷으면서 공유할 상대가 사라졌다).
  · ManualControlUsecase — 대상 조회 → 레코드 생성 → 발행 → SENT/FAILED 마킹의 흐름 중 대상 조회.
"""

from typing import Optional, Protocol, runtime_checkable

from app.core.ports.contracts.dashboard import ManualControlTargetView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class DeviceCommandQueries(Protocol):
    """수동 제어 대상 조회 계약 — 조인 투영만 담는다."""

    def get_dashboard_manual_control_target(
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
