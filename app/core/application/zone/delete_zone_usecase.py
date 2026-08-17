"""application · Usecase — 관리자가 매장의 존 하나를 지운다.

매장 경계 안의 존을 지우고, 누가 지웠는지를 감사로 남긴다. 판정은 짓지 않는다 — 매장 경계
확인·배정 해제·삭제를 한 트랜잭션으로 묶는 것은 저장소 D 슬롯이다.

- **`ZoneRepository` 를 직접 받는다.** 얹을 판정이 없어 도메인 서비스를 지나지 않는다
  (`ZoneService` 모듈 docstring) — 경계 술어가 그 슬롯의 잠그는 문장 안에 있다.
- `ZoneRepository.delete` 한 번으로 매장 경계 확인·배정 해제·행 삭제를 저장소의 원자적
  호출 하나로 묶어 넘긴다. 가르면 그 사이에 배정이 끼어 DELETE 가 FK 로 막힌다(포트
  docstring).
- **접기(`deactivate`)와 다른 동작이다.** 접기는 상태 전이라 `UpdateZoneUsecase` 로 간다.
"""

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
        """존에 배정된 에어컨을 전부 풀면서 존을 지운다.

        1. `ZoneRepository.delete` 한 번 — 매장 경계 확인·배정 해제·행 삭제가 저장소 D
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

        # 1 매장 경계 확인 · 배정 해제 · 삭제가 저장소 D 슬롯의 한 트랜잭션이다.
        deleted = self.zone_repository.delete(store_id=store_id, zone_id=zone_id)

        # 2 부재를 어휘로 옮긴다.
        if not deleted:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 3 감사.
        emit_zone_audit(
            event="zone_deleted",
            message="존 삭제",
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
        )
