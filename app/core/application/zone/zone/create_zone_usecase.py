"""application · Usecase — 관리자가 매장에 존(공간) 하나를 연다.

대시보드가 보낸 이름으로 존을 만들어 저장하고, 누가 열었는지를 감사로 남긴다. 시각을 읽어
도메인에 내려보내고, 결과를 화면 계약(`ZoneResult`)으로 옮긴다. 값 규칙은 지지 않는다 —
길이·빈 값은 채널 DTO 가, 식별자·초기 상태는 엔티티가 진다.

**존 하나는 이레의 `00:00` 전환점을 함께 갖고 태어난다**(2026-09-16 은수 결정). 그 일곱 행이
그 존의 시간표가 어느 요일에 어떤 상태로 시작하는지를 말하고, 5분 틱이 자정 직후에 읽는 것이
바로 그 값이다 — 없으면 *"그 요일에 앞선 전환점이 없다"* 가 끄기로 읽혀 그날 첫 전환점이 올
때까지 5분마다 끄기가 나간다(`ZoneSchedule` 모듈 docstring).

**같은 불변식을 지는 자리가 셋이다** — 여기의 이레 루프, 편집 창구의 가드 둘
(`SaveZoneScheduleUsecase._apply`), 마이그레이션의 `generate_series`
(`20260916_0001`). 셋을 한데 묶는 정본은 `ZoneSchedule` 모듈 docstring 과 그 파일의
`DAY_START` 상수 주석이고, 도메인에는 아직 이 불변식을 통째로 지는 슬롯이 없다
(존 하나의 시간표 전량을 드는 타입이 없어서다). 여기를 고치면 나머지 둘도 함께 본다.

- 밟는 순서: 이름 충돌 선판정 → (한 경계: 매장 실재 확인·엔티티 생성·저장 → 자정 일곱 행)
  → 감사 → 화면 계약.
- 규칙을 맡기는 협력자: `ZoneService`(이름 충돌 판정 · 매장 실재 확인 · 저장).
- **트랜잭션을 연다** — 존만 서고 자정 행이 안 서면 그 존은 불변식이 깨진 채 남고, 그것을
  고칠 창구가 없다(편집 창구는 있는 칸을 고치지 없는 칸을 채워 넣지 않는다).

⚠️ **알고 두는 부채 — 매장 실재 판정이 트랜잭션 경계 안에 있다.** `with` 안에서 부르는
`ZoneService.create` 가 `store_queries.exists` 로 매장을 먼저 확인하는데, 부품 규약
`Usecase.md` §8 은 *"`with` 안에 판정이 있으면 그 판정이 밖에 있어야 한다는 신호"* 라고
적는다. 못 떼는 이유는 저장소 규약의 *"한 메서드=한 원자"* 와 부딪혀서다 — 판정을 밖으로
빼면 `ZoneService.create` 가 확인 없이 저장하는 슬롯이 되거나 판정과 저장이 두 호출로
갈려, 어느 쪽이든 그쪽 규약이 깨진다. 지금은 알고 둔다.
"""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.zone.schedule import (
    DAY_START,
    MAX_ISO_WEEKDAY,
    MIN_ISO_WEEKDAY,
    ZoneSchedule,
)
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork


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
        zone_schedule_repository: ZoneScheduleRepository,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모르고 `now` 를 받기만
        # 한다(`app/common/clock.py` 규약 §2).
        self.zone_service = zone_service
        self.zone_schedule_repository = zone_schedule_repository
        self.unit_of_work = unit_of_work
        self.clock = clock

    def execute(self, *, admin: DashboardSession, store_id: UUID, name: str) -> ZoneResult:
        """존 하나를 연다 — 이레의 `00:00` 전환점까지 함께 세운다.

        1. 같은 매장에 같은 이름의 운영 중 존이 있는지 먼저 묻는다 — 있으면 409.
        2. 한 경계 안에서 존을 저장하고, 그 존의 이레 `00:00` 에 끄기 전환점을 세운다.
           **끄기로 세우는 이유**는 그것이 옛 판정과 같은 값이어서다 — 시간표를 아직 안 짠
           존은 언제나 꺼진 채였고, 사장님이 그 칸을 켜기로 돌리는 것은 편집 창구의 일이다.
        3. 누가 열었는지 감사로 남긴다 — **저장 뒤여야** "만들어졌다" 가 거짓이 안 된다.
        4. 화면 계약(`ZoneResult`)으로 옮겨 낸다.

        **자정 일곱 행은 이력(`zone_schedule_changes`)을 안 남긴다.** 그것이 누군가의 편집이
        아니라 **존의 모양 자체**라서다 — 옛 존을 채운 `20260916_0001` 도 같은 이유로 이력을
        안 쓴다. 이력을 남기면 존을 열자마자 추적 화면에 일곱 줄이 서서, 사장님이 *"우리가
        고친 것"* 을 보려고 여는 목록의 첫 화면이 아무도 안 고친 일곱 줄로 덮인다.

        Args:
            admin: 여는 관리자. `member_id` 가 감사에 실린다.
            store_id: 소속 매장. 실재 여부는 `ZoneService` 가 확인한다.
            name: 매장이 부르는 이름. 길이·빈 값은 채널 DTO 가 이미 걸렀고, 앞뒤 공백은
                엔티티가 턴다.

        Returns:
            생성된 존의 화면 모양. 이것이 응답 본문 자체다. **시간표는 안 실린다** — 그
            모양의 주인은 시간표 조회 창구다.

        Raises:
            AppException: 이름이 이미 쓰이면 ZONE_NAME_TAKEN,
                매장이 없으면 STORE_NOT_FOUND(`ZoneService.create` 가 던진다).
        """

        # 1 이름 충돌 선판정. 저장 제약과 같은 술어(대소문자 접기 · ACTIVE 만)를 쓴다.
        if self.zone_service.is_name_taken(store_id, name):
            raise AppException(ZoneErrorCode.ZONE_NAME_TAKEN, detail=f"이미 쓰는 존 이름입니다: {name}")

        now = self.clock()

        # 2 존과 자정 일곱 행이 한 덩어리다. 안쪽 저장소 쓰기는 이 경계에 합류한다.
        with self.unit_of_work:
            zone = self.zone_service.create(store_id, name, now=now)
            for iso_weekday in range(MIN_ISO_WEEKDAY, MAX_ISO_WEEKDAY + 1):
                self.zone_schedule_repository.create(
                    store_id=store_id,
                    zone_id=zone.id,
                    schedule=ZoneSchedule(
                        zone_id=zone.id, iso_weekday=iso_weekday, at=DAY_START, setpoint_c=None
                    ),
                )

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
