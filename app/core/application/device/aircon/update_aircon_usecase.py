"""application · Usecase — 에어컨 필드를 수정한다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.partial_update import NOT_SENT
from app.core.domain.services.device.aircon_service import AirconService
from app.core.application.device.aircon.aircon_audit import emit_aircon_audit
from app.core.application.device.result.aircon_detail_result import AirconDetailResult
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
        self.aircon_service = aircon_service
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        aircon_id: UUID,
        name: str | None = NOT_SENT,
        brand: str | None = NOT_SENT,
        model: str | None = NOT_SENT,
        install_location: str | None = NOT_SENT,
    ) -> AirconDetailResult:
        """에어컨 필드 일부를 고친다.

        1. 표식(`NOT_SENT`)이 아닌 키만 추린다 — 그것이 "이번에 보낸 키" 다.
        2. 잠그고 복원한 엔티티에 `Aircon.change` 를 먹여 통짜로 되쓴다(저장소 U 슬롯).
           어느 키가 어느 행위인가는 엔티티가 가른다.
        3. 무엇을 바꿨는지까지 감사로 남긴다.
        4. 화면 계약으로 옮겨 낸다.

        Args:
            admin: 고치는 관리자. `member_id` 가 감사에 실린다.
            store_id, aircon_id: 대상. 매장 경계는 저장소의 잠그는 SELECT 가 진다.
            name, brand: 비울 수 없는 필드. 안 보내면 표식이 그대로 남아 건너뛴다.
            model, install_location: 비울 수 있는 필드. `None` 은 "모름으로 되돌림" 이다.

        Returns:
            수정된 에어컨의 화면 모양.
        """
        now = self.clock()

        # 1 `None` 도 유효값(비움 요청)이라 생략은 표식으로만 구별된다
        # 표식이 아닌 것만 추린다 — 이것이 곧 "이번에 보낸 키" 다.
        sent = {
            field: value
            for field, value in (
                ("name", name),
                ("brand", brand),
                ("model", model),
                ("install_location", install_location),
            )
            if value is not NOT_SENT
        }

        # 2 잠그고 → 엔티티로 복원하고 → `change` 를 먹이고 → 통짜로 되쓴다(저장소 U 슬롯).
        #   **어느 키가 어느 행위인가는 엔티티가 가른다** — 여기서 풀면 비울 수 있는
        #   필드와 없는 필드가 같은 모양이 되어 그 차이가 안 보인다.
        aircon = self.aircon_service.update(
            store_id, aircon_id, lambda aircon: aircon.change(now=now, **sent)
        )

        # 3 감사. **무엇을 바꿨는지**까지 남긴다 — "수정됨" 만으로는 사후 추적이 안 된다.
        emit_aircon_audit(
            event="aircon_updated",
            message="에어컨 수정",
            admin=admin,
            store_id=store_id,
            aircon_id=aircon_id,
            changed=sorted(sent),
        )

        # 4 라우터가 엔티티를 직접 안 보게 화면 계약으로만 감싼다
        return AirconDetailResult.of(aircon)
