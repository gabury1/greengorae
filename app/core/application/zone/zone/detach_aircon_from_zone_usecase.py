"""application · Usecase — 에어컨 한 대를 존에서 뗀다.

붙이는 쪽(`AssignAirconToZoneUsecase`)과 **파일이 갈린다.** 둘이 같은 컬럼을 쓰지만 감사
이벤트가 다르고(`zone_aircon_detached` vs `…_assigned`), 실패 어휘도 다르고
(`ZONE_AIRCON_NOT_ASSIGNED` 404 vs `ZONE_AIRCON_NOT_IN_STORE` 400), 무엇보다 이쪽에는
**"정말 그 존에 붙어 있나" 라는 판정이 하나 더 있다.**

- 협력자: `AirconRepository` 하나. **존 저장소를 안 받는다** — 존 실재를 따로 묻지 않기
  때문이다(아래 `execute` 의 NOTE).
- 진입점은 `execute` 하나다.
"""

from uuid import UUID

from app.common.error import AppException, DeviceErrorCode, ZoneErrorCode
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.device.aircon import Aircon
from app.core.ports.repositories.aircon_repository import AirconRepository


class DetachAirconFromZoneUsecase:
    """존 에어컨 해제 유즈케이스 — 한 대를 그 존에서 뗀다.

    **조회와 UPDATE 사이의 창이 없다.** 앞서 상세를 읽고 그 목록을 근거로 되쓰는 모양이면
    그 사이에 들어온 배정을 되돌리는데, 여기서는 "이 존에 붙어 있나" 를 `mutate` 콜백
    **안에서** 판정한다 — 그 콜백은 저장소가 대상 행을 `FOR UPDATE` 로 잠근 뒤에 돌고,
    콜백이 던지면 UPDATE 는 아예 발행되지 않는다(`AirconRepository.update` 의 5단계와
    Raises 절). 판정과 쓰기가 한 트랜잭션·한 락 안이라 그 사이에 남이 끼어들 자리가 없다.
    """

    def __init__(self, aircon_repository: AirconRepository):
        # `aircons.zone_id` 가 배정의 전부라 이 포트 하나로 끝난다.
        self.aircon_repository = aircon_repository

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        aircon_id: UUID,
    ) -> None:
        """에어컨 한 대를 존에서 뗀다.

        1. 대상 행을 잠그고, 잠근 값으로 "정말 이 존인가" 를 판정한다 — 아니면 404 다.
           조용히 성공으로 삼키면 오타를 아무도 못 본다.
        2. 통과했을 때만 소속을 비운다(`Aircon.leave_zone`).
        3. 에어컨이 없거나 남의 매장 것이면 저장소가 장비 어휘로 부재를 말한다 — 그것도
           같은 404 로 옮긴다.
        4. 해제를 감사로 남긴다 — **저장 성공 뒤**다.

        NOTE **존 실재를 따로 묻지 않는다.** 존이 없으면 어떤 에어컨의 `zone_id` 도 그 존을
            가리킬 수 없으므로 1의 판정이 이미 걸러 낸다 — 같은 404 로 나가고, 조회 한 번과
            그 조회↔UPDATE 사이의 창을 함께 없앤다. 값은 그래서 `ZONE_NOT_FOUND` 가 아니라
            `ZONE_AIRCON_NOT_ASSIGNED` 다: 이 창구에서 없는 것은 존이 아니라 **그 존에 그
            에어컨이 붙어 있다는 사실**이다.

        Args:
            admin: 떼는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id, aircon_id: 대상. 매장 경계는 저장소의 잠그는 SELECT 가 진다.

        Raises:
            AppException: 그 존에 붙어 있지 않으면(에어컨이 없거나 남의 매장 것인 경우를
                포함해) ZONE_AIRCON_NOT_ASSIGNED.
        """

        def leave(aircon: Aircon) -> None:
            """잠근 행을 보고 판정하고, 통과했을 때만 소속을 비운다.

            판정을 엔티티에 넣지 않는 이유는 어휘다 — 뗄 대상 존은 요청이 들고 온 값이고,
            거절 코드는 존 도메인 소유다(`ZoneErrorCode`). 엔티티에 넣으면 device 엔티티가
            존 어휘를 알게 된다.

            콜백이 도는 동안 락이 잡혀 있으므로 여기서 조회하거나 발행하지 않는다
            (포트 `update` 의 `mutate` 계약). 필드 하나를 읽고 던지는 것은 그 계약 안이다.
            """
            if aircon.zone_id != zone_id:
                raise AppException(ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED)
            aircon.leave_zone()

        try:
            self.aircon_repository.update(store_id=store_id, aircon_id=aircon_id, mutate=leave)
        # 부재도 같은 실패다 — 없는 에어컨은 그 존에 붙어 있지 않다. 장비 어휘를 그대로
        # 흘리면 응답 `code` 에 남의 도메인 이름이 실려 나간다(`zone_error_code` 모듈
        # docstring). 위 콜백이 던진 존 어휘는 여기서 그대로 지나간다.
        except AppException as absent:
            if absent.error_code is not DeviceErrorCode.AIRCON_NOT_FOUND:
                raise
            raise AppException(ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED) from absent

        # 감사. 배정과 **다른 이벤트 이름**이다 — 한 이름이면 로그에서 `event` 로 걸러 해제가
        # 배정으로 집계된다.
        emit_zone_audit(
            event="zone_aircon_detached",
            message="존 에어컨 배정 해제",
            actor_member_id=UUID(admin.member_id),
            store_id=store_id,
            zone_id=zone_id,
            aircon_id=str(aircon_id),
        )
