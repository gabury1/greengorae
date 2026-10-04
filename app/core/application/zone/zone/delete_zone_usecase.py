"""application · Usecase — 관리자가 매장의 존 하나를 지운다."""

from uuid import UUID

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.repositories.zone_repository import ZoneRepository


class DeleteZoneUsecase:
    """존 삭제 유즈케이스."""

    def __init__(self, zone_repository: ZoneRepository):
        self.zone_repository = zone_repository

    def execute(self, *, admin: DashboardSession, store_id: UUID, zone_id: UUID) -> None:
        """존을 가리키던 참조를 전부 풀면서 존을 지운다.

        푸는 참조는 `ZoneRepository.delete` 가 정한다 — 배정 에어컨 · 피드백 귀속 · 센서
        기록 귀속 · 시간표 변경 이력 귀속은 `zone_id` 만 비우고, 모드 지시는 행째 지우고,
        시간표는 DB 가 CASCADE 로 함께 지운다.

        1. `ZoneRepository.delete` 한 번 — 매장 경계 확인·참조 해제·행 삭제가 저장소 D
           슬롯의 한 트랜잭션 안에서 일어난다.
        2. 0행이면(대상이 없거나 남의 매장 것) 404 로 접는다.
        3. 누가 지웠는지 감사로 남긴다 — **삭제 성공 뒤**여야 거짓이 안 된다.

        Args:
            admin: 지우는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id: 대상. 경계 판정은 저장소의 잠그는 SELECT 가 진다.

        Returns:
            없음. 해제된 에어컨 수를 안 내는 것은 저장소 D 슬롯이 그 수를 안 돌려주기
            때문이다(형제 에어컨 삭제가 `unpaired_nodes` 를 내는 것과 갈리는 자리 —
            근거는 `ZoneRepository.delete` docstring).

        Raises:
            AppException(ZoneErrorCode.ZONE_NOT_FOUND): 대상이 없거나 남의 매장 소유일 때.
        """

        # 1 매장 경계 확인 · 참조 해제 · 삭제가 저장소 D 슬롯의 한 트랜잭션이다.
        deleted = self.zone_repository.delete(store_id=store_id, zone_id=zone_id)

        # 2 부재를 어휘로 옮긴다.
        if not deleted:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 3 감사.
        emit_zone_audit(
            event="zone_deleted",
            message="존 삭제",
            actor_member_id=UUID(admin.member_id),
            store_id=store_id,
            zone_id=zone_id,
        )
