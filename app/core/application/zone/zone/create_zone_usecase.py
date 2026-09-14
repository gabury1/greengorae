"""application · Usecase — 관리자가 매장에 존(공간) 하나를 연다.

대시보드가 보낸 이름으로 존을 만들어 저장하고, 누가 열었는지를 감사로 남긴다. 시각을 읽어
도메인에 내려보내고, 결과를 화면 계약(`ZoneResult`)으로 옮긴다. 값 규칙은 지지 않는다 —
길이·빈 값은 채널 DTO 가, 식별자·초기 상태는 엔티티가 진다.

- 밟는 순서: 이름 충돌 선판정 → 매장 실재 확인·엔티티 생성·저장 → 감사 → 화면 계약.
- 규칙을 맡기는 협력자: `ZoneService`(이름 충돌 판정 · 매장 실재 확인 · 저장).
- 트랜잭션을 열지 않는다 — 저장은 `ZoneService.create` 호출 하나로 끝난다.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.services.zone.zone_service import ZoneService


class CreateZoneUsecase:
    """존 생성 유즈케이스.

    NOTE **이름 충돌 선판정과 저장 사이는 창이다.** 경쟁을 실제로 닫는 것은 부분 UNIQUE
    `uq_zones_store_id_name` 이고, 그 거절은 저장소가 번역하지 않아 무번역 500 으로 올라간다
    (`ports/repositories/zone_repository.py` 모듈 docstring). 여기 선판정의 값은 경쟁을
    없애는 것이 아니라 **흔한 경우에 사용자에게 원인 있는 답을 주는 것**이다
    (`ZoneService.is_name_taken` docstring 이 그 계약의 정본).
    """

    def __init__(
        self,
        zone_service: ZoneService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모르고 `now` 를 받기만
        # 한다(`app/common/clock.py` 규약 §2).
        self.zone_service = zone_service
        self.clock = clock

    def execute(self, *, admin: DashboardSession, store_id: UUID, name: str) -> ZoneResult:
        """존 하나를 연다.

        1. 같은 매장에 같은 이름의 운영 중 존이 있는지 먼저 묻는다 — 있으면 409.
        2. 매장 실재를 확인하고 엔티티를 만들어 `ZoneService` 로 저장한다.
        3. 누가 열었는지 감사로 남긴다 — **저장 뒤여야** "만들어졌다" 가 거짓이 안 된다.
        4. 화면 계약(`ZoneResult`)으로 옮겨 낸다.

        Args:
            admin: 여는 관리자. `member_id` 가 감사에 실린다.
            store_id: 소속 매장. 실재 여부는 `ZoneService` 가 확인한다.
            name: 매장이 부르는 이름. 길이·빈 값은 채널 DTO 가 이미 걸렀고, 앞뒤 공백은
                엔티티가 턴다.

        Returns:
            생성된 존의 화면 모양. 이것이 응답 본문 자체다.

        Raises:
            AppException: 이름이 이미 쓰이면 ZONE_NAME_TAKEN,
                매장이 없으면 STORE_NOT_FOUND(`ZoneService.create` 가 던진다).
        """

        # 1 이름 충돌 선판정. 저장 제약과 같은 술어(대소문자 접기 · ACTIVE 만)를 쓴다.
        if self.zone_service.is_name_taken(store_id, name):
            raise AppException(ZoneErrorCode.ZONE_NAME_TAKEN, detail=f"이미 쓰는 존 이름입니다: {name}")

        # 2 매장 실재 확인 · 엔티티 생성 · 저장.
        zone = self.zone_service.create(store_id, name, now=self.clock())

        # 3 감사. **저장 뒤여야 한다** — 실패하면 예외로 여기 못 오므로 "열렸다" 가
        #   거짓이 되지 않는다.
        emit_zone_audit(
            event="zone_created",
            message="존 생성",
            actor_member_id=UUID(admin.member_id),
            store_id=zone.store_id,
            zone_id=zone.id,
            name=zone.name,
        )

        # 4 화면 모양으로 옮긴다 — 엔티티를 그대로 내보내지 않는다.
        return ZoneResult.of(zone)
