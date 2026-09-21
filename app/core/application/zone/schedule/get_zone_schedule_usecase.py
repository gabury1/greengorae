"""application · Usecase — 한 존의 전환점 전부를 화면 모양으로 낸다."""

from uuid import UUID

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


class GetZoneScheduleUsecase:
    """존 시간표 조회 유즈케이스."""

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
    ):
        # 존 실재만 물으므로 조회 포트(`ZoneQueries`)가 아니라 정본 포트를 받는다 — 그쪽은
        # 배정 에어컨까지 함께 긁어 오는 투영이라 여기서 쓰지 않을 것을 읽는다.
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository

    def execute(self, *, store_id: UUID, zone_id: UUID) -> ZoneScheduleResult:
        """한 존의 전환점 전부를 낸다.

        1. 존 실재를 **먼저** 확인한다(`ZoneRepository.find`) — 없으면 404. 이 확인이
           빠지면 없는 존과 빈 시간표가 같은 응답이 된다(C3).
        2. 전환점을 전량 읽는다(`ZoneScheduleRepository.find_all`). 정렬은 저장소가 진다.
        3. 봉투로 옮겨 낸다 — 0행이면 빈 목록이고, 그것이 정상 응답이다.

        Args:
            store_id: 매장 경계. 두 포트에 함께 넘겨 남의 매장 존을 막는다.
            zone_id: 조회할 존.

        Returns:
            그 존의 전환점 전부. 아직 안 짠 존이면 `entries` 가 빈 목록이다.

        Raises:
            AppException(ZoneErrorCode.ZONE_NOT_FOUND): 그 매장에 없는 존일 때. 남의 매장
                존과 아예 없는 존을 가르지 않는다 — 가르면 id 실재 여부가 새어 나간다.
        """

        # 1 존 실재를 먼저 확인한다. 부재를 값으로 말하는 포트의 답을 여기서 어휘로 옮긴다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 전환점 전량. 남의 매장 존이면 여기서도 0행이지만, 그 판정은 1이 이미 지났다.
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # 3 화면 모양으로 옮긴다 — 엔티티를 그대로 내보내지 않는다.
        return ZoneScheduleResult.of(zone_id, schedules)
