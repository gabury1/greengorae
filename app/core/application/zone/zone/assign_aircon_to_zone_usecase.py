"""application · Usecase — 에어컨 한 대를 존에 붙인다.

존↔에어컨은 **1:N** 이고 그 관계를 지는 것은 `aircons.zone_id` 컬럼 하나다(관계 테이블이
없다). 그래서 배정은 단일 UPDATE 한 문장이고, **그 자체로 원자적이라 트랜잭션으로 묶을 두
문장이 애초에 없다** — 전량 교체 슬롯도 그 위의 원자 계약도 이 창구엔 없다.

- 협력자: `ZoneRepository`(존 실재·매장 경계) · `AirconRepository`(배정을 쓰는 정본).
  **배정을 쓰는 것은 후자의 소관이라 존 저장소에는 배정 슬롯이 없다.** 존 저장소가
  `aircons` 를 UPDATE 하는 자리는 `delete` 하나뿐이고, 그것은 존이 사라질 때 참조를 푸는
  것이라 배정이 아니다(그 슬롯 docstring — FK 가 NO ACTION 이라 해제와 행 삭제를 가르면
  그 사이가 깨진다).
  둘 다 **직접** 받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다
  (`ZoneService` 모듈 docstring).
- 진입점은 `execute` 하나다. 떼는 것은 `DetachAirconFromZoneUsecase` 로 갈렸다 — 붙이기와
  떼기는 감사 이벤트도 실패 어휘도 다르고, 한 클래스에 두 진입점을 두면 그 클래스가
  무엇을 하는 창구인지를 이름이 못 말한다.
"""

from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, ZoneErrorCode
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.repositories.aircon_repository import AirconRepository
from app.core.ports.repositories.zone_repository import ZoneRepository


class AssignAirconToZoneUsecase:
    """존 에어컨 배정 유즈케이스 — 한 대를 그 존에 붙인다.

    **거절이 전부 저장 전에 나간다.** 존 부재는 저장 전 조회가 잡고, 남의 매장 에어컨은
    `AirconRepository.update` 의 **잠그는 SELECT 술어**(`id AND store_id`)가 0행으로 잡는다 —
    그 시점에 UPDATE 는 아직 발행되지 않았다(그 슬롯 docstring 의 (1)). 그래서 4xx 를 받은
    요청은 DB 를 바꾸지 않았다.
    """

    def __init__(self, zone_repository: ZoneRepository, aircon_repository: AirconRepository):
        # 존 실재를 묻는 쪽과 배정을 쓰는 쪽이 다른 포트다 — 같은 어댑터가 둘 다 만족하지
        # 않으며(엔티티당 한 세트로 파일이 갈렸다), 시그니처가 그 사실을 말하게 둔다.
        self.zone_repository = zone_repository
        self.aircon_repository = aircon_repository

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        aircon_id: UUID,
    ) -> None:
        """에어컨 한 대를 존에 붙인다.

        1. 존이 그 매장에 있나 — 없으면 404. **저장 전이다.**
        2. 그 에어컨의 소속 존을 바꿔 통짜로 되쓴다(저장소 U 슬롯). 남의 매장 에어컨이면
           잠그는 SELECT 가 0행이라 UPDATE 없이 부재로 답한다.
        3. 그 부재를 400 으로 옮긴다.
        4. 배정을 감사로 남긴다 — **저장 성공 뒤**다.

        다른 존에 붙어 있던 에어컨이면 그 존을 떠난다(`Aircon.enter_zone`) — 1:N 이라 두 존에
        동시에 속할 수 없고, 그 이동이 한 문장이다. 이미 이 존이면 조용한 no-op 이다.

        NOTE **1과 2 사이에 존이 지워지는 창이 남아 있다.** 그 순간 2의 UPDATE 는 사라진
            부모를 가리켜 `fk_aircons_zone_id_zones`(NO ACTION)에 걸리고, 번역기가 없어
            **무번역 500** 이 된다. 닫으려면 존 행을 잠근 채로 aircons 까지 가는 한
            트랜잭션이 필요한데, 이 어댑터들은 메서드 하나 = Session 하나라 읽기 슬롯의 락이
            슬롯 밖으로 안 이어진다(`ZoneRepository.find` 의 `for_update` NOTE). 반대편
            경쟁자(`ZoneRepository.delete`)가 존을 `FOR UPDATE` 로 먼저 잡고 그 뒤에 aircons
            를 푸는 순서라 겹치는 폭은 좁다. 관리자 한 사람이 한 화면에서 누르는 동작이라
            이 창을 알고 남긴다 — **떼는 쪽에는 이 창이 없다**
            (`DetachAirconFromZoneUsecase` 는 판정을 `mutate` 안에서 한다).

        Args:
            admin: 배정하는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id, aircon_id: 대상. 매장 경계는 존과 에어컨 양쪽 술어에 들어간다.

        Raises:
            AppException: 존이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                에어컨이 없거나 남의 매장 것이면 ZONE_AIRCON_NOT_IN_STORE.
        """

        # 1 존 실재와 매장 경계를 **저장 전에** 판정한다. 저장 뒤에 판정하면 4xx 를 받은
        #   요청이 DB 를 이미 바꿔 놓은 상태가 되고, 화면과 DB 가 어긋난다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 배정은 `aircons` 한 행의 통짜 UPDATE 다 — 그 테이블의 정본 포트로 내린다.
        try:
            self.aircon_repository.update(
                store_id=store_id,
                aircon_id=aircon_id,
                mutate=lambda aircon: aircon.enter_zone(zone_id),
            )
        # 3 U 슬롯은 부재를 장비 어휘(`AIRCON_NOT_FOUND`, 404)로 올린다. 이 창구의 계약은
        #   존 어휘 400 이다 — 에어컨은 여기서 경로가 가리키는 자원이 아니라 이 존에 붙일
        #   대상이고, 그것이 이 매장에서 성립하지 않는 것이라 400 이다
        #   (`ZONE_AIRCON_NOT_IN_STORE` 주석). 다른 코드는 그대로 통과시킨다.
        except AppException as absent:
            if absent.error_code is not DeviceErrorCode.AIRCON_NOT_FOUND:
                raise
            raise AppException(
                ZoneErrorCode.ZONE_AIRCON_NOT_IN_STORE,
                detail=f"이 매장 소속이 아닌 에어컨: {aircon_id}",
            ) from absent

        # 4 감사. 해제와 **다른 이벤트 이름**이다 — 한 이름이면 로그에서 `event` 로 걸러
        #   해제가 배정으로 집계된다.
        emit_zone_audit(
            event="zone_aircon_assigned",
            message="존 에어컨 배정",
            actor_member_id=UUID(admin.member_id),
            store_id=store_id,
            zone_id=zone_id,
            aircon_id=str(aircon_id),
        )
