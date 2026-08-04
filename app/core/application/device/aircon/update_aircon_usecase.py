"""에어컨 필드 수정 유스케이스."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.domain.services.device.aircon_service import AirconService
from app.core.application.device.aircon.aircon_audit import emit_aircon_audit
from app.core.application.device.result import AirconDetailResult
from app.core.domain.models.auth.values.session import DashboardSession


class UpdateAirconUsecase:
    """에어컨 필드 수정 유즈케이스.

    PATCH 본문을 엔티티에 그대로 넘긴다 — **어느 키가 어느 행위인가는 `Aircon.change` 가
    가른다**(비울 수 있는 `model`·`install_location` 과 비울 수 없는 `name`·`brand`).
    2026-08-05 까지는 그 갈래가 여기 `_mutate` 에 있었고, 두 규칙이 같은 모양으로 보여
    어느 `if` 가 잉여이고 어느 것이 안전장치인지 구별할 수 없었다.

    NOTE **`fields: dict` 가 남은 것은 알고 있다.** 시그니처가 계약을 말하지 않아, 다른
    채널(MQTT·배치·CLI)이 이 유즈케이스를 직접 부르면 검증이 `UpdateAirconRequest`
    (`extra="forbid"`) 한 겹뿐이던 방어마저 0이 된다. 다만 모르는 키는 이제 `change` 에서
    `TypeError` 로 즉시 터진다 — 조용히 무시되지는 않는다.
    """

    def __init__(
        self,
        aircon_service: AirconService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 도메인 서비스를 생성자 주입 — 유스케이스는 구현 세부를 모르고 계약에만 의존.
        # 시각은 여기서 읽는다(선례: logout_usecase). 도메인 서비스·엔티티는 시계를
        # 모르고 `now` 를 받기만 한다 — clock 이 두 레이어에 생기면 다음 엔티티가
        # 어느 쪽을 베낄지 모른다.
        self._aircon_service = aircon_service
        self._clock = clock

    def execute(
        self, admin: DashboardSession, store_id: UUID, aircon_id: UUID, fields: dict
    ) -> AirconDetailResult:
        """에어컨 필드 일부를 고친다.

        Args:
            admin: 고치는 관리자. `member_id` 가 감사에 실린다.
            store_id, aircon_id: 대상. 매장 경계는 저장소의 잠그는 SELECT 가 진다.
            fields: 보낸 키만 담긴 부분 수정 본문. `in fields` 가 곧 "보냈나" 다.

        Returns:
            수정된 에어컨의 화면 모양.
        """
        now = self._clock()

        # 1. 잠그고 → 엔티티로 복원하고 → `change` 를 먹이고 → 통짜로 되쓴다(저장소 U 슬롯).
        #    **어느 키가 어느 행위인가는 엔티티가 가른다** — 여기서 풀면 비울 수 있는
        #    필드와 없는 필드가 같은 모양이 되어 그 차이가 안 보인다.
        aircon = self._aircon_service.update(
            store_id, aircon_id, lambda aircon: aircon.change(now=now, **fields)
        )
        # 2. 감사. **무엇을 바꿨는지**까지 남긴다 — "수정됨" 만으로는 사후 추적이 안 된다.
        emit_aircon_audit(
            event="aircon_updated",
            message="에어컨 수정",
            admin=admin,
            store_id=store_id,
            aircon_id=aircon_id,
            changed=sorted(fields),
        )
        return AirconDetailResult.of(aircon)
