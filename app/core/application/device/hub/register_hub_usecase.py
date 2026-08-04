"""허브 등록 유스케이스 모듈."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.core.application.device.hub.hub_audit import emit_hub_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.device.hub_service import HubService
from app.core.application.device.result import HubDetailResult


class RegisterHubUsecase:
    """허브 등록 유즈케이스 (미등록 허브를 매장에 배정).

    실행 흐름:
        1. MAC으로 허브 조회 — 없으면 HUB_NOT_UNREGISTERED 에러
        2. 이미 다른 매장에 등록됐으면 HUB_ALREADY_REGISTERED 에러
        3. 허브의 store_id + name 업데이트 후 반환
    """

    def __init__(
        self,
        hub_service: HubService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 usecase 가 읽어 도메인으로 내려보낸다(선례: CreateAirconUsecase ·
        # UpdateAirconUsecase). 도메인 서비스·엔티티는 시계를 모르고 `now` 를 받기만
        # 한다 — clock 이 두 레이어에 생기면 다음 엔티티가 어느 쪽을 베낄지 모른다.
        #
        # ⚠️ 이 값은 아직 `hubs.updated_at` 에 **닿지 않는다.** `Hub.assign_to_store` 가
        # 요구하는 인자라 여기서 읽지만, 저장소 U 슬롯은 그 컬럼에 `now()`(DB 시계)를
        # 찍는다 — 같은 컬럼을 하트비트(`announce`)가 DB 시계로 찍고 그 값이 DTO 없이
        # wire 로 나가서, 한 컬럼이 두 시계로 갈리는 것을 막기 위해서다
        # (`ports/repositories/hub_repository.py` 의 `announce`·`update` docstring).
        # P1-b 의 clock 규약(`app/common/clock.py` §6)이 그 컬럼을 **DB 시계 유지**로
        # 판정했다 — 이 주입이 저장까지 이어지는 "앱 시계로 통일하는 판"은 오지 않는다.
        # 그래도 읽는 이유는 `Hub.assign_to_store` 가 요구하는 인자이기 때문이다.
        self._hub_service = hub_service
        self._clock = clock

    def execute(
        self, admin: DashboardSession, mac_address: str, store_id: UUID, name: str
    ) -> HubDetailResult:
        # 검증(존재·미등록)과 배정을 한 도메인 호출로 위임 — 유스케이스는 규칙을 재현하지 않고
        # 도메인 서비스가 원자적으로 결정/반영하게 둔다(트랜잭션 경계·규칙이 한 곳에 모이도록).
        # 1~3. 허브 존재/미등록 검증 → 매장 배정
        hub = self._hub_service.register(mac_address, store_id, name, now=self._clock())
        emit_hub_audit(
            event="hub_registered",
            message="허브 등록",
            admin=admin,
            store_id=store_id,
            hub_id=hub.id,
            hub_mac=hub.mac_address,
        )
        return HubDetailResult.of(hub)
