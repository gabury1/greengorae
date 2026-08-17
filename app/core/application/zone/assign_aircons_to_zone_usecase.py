"""application · Usecase — 존의 에어컨 배정을 갈아끼우고, 한 대씩 떼어낸다.

**진입점이 둘인 유일한 존 유즈케이스다**(`execute` 통째 갈아끼우기 · `detach` 한 대 떼기).
가르지 않은 이유는 둘이 같은 원자 슬롯(`ZoneRepository.replace_aircons`) 하나로 내려가고,
"이 존에 있어야 할 에어컨 전량" 이라는 같은 계약을 공유하기 때문이다 — 파일을 가르면 그
전량 계약이 두 곳에서 각자 조립된다.

- 협력자: `ZoneRepository`(배정 갱신 원자 슬롯) · `ZoneQueries`(상세 조회). 둘 다 **직접**
  받는다 — 얹을 판정이 없어 도메인 서비스를 지나지 않는다(`ZoneService` 모듈 docstring).
- 트랜잭션을 열지 않는다 — 해제와 배정을 한 트랜잭션으로 묶는 것은 저장소 슬롯이다.
"""

from typing import Sequence
from uuid import UUID

from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.zone_repository import ZoneRepository


class AssignAirconsToZoneUsecase:
    """존↔에어컨 배정 갱신 유즈케이스.

    NOTE **남의 매장 에어컨 거절(400)이 저장 뒤에 나간다.** 저장소는 매장 술어에 안 걸린
    행을 그냥 안 붙이고 실제로 붙은 id 목록을 돌려준다 — 그 차집합이 이 거절의 유일한
    판정 재료다(`ZoneRepository.replace_aircons` docstring). 그래서 400 이 나갈 때 그 매장
    소유 에어컨들은 **이미 배정된 상태**이고, 존은 요청의 정당한 부분과 정확히 같다.
    앞에서 미리 조회해 막지 않는 것은 그 조회와 저장 사이가 또 창이고 같은 판정이 두
    곳에 생기기 때문이다(`ZoneRepository.replace_aircons` docstring 이 그 결정의 정본).
    """

    def __init__(self, zone_repository: ZoneRepository, zone_queries: ZoneQueries):
        # 정본과 조회를 따로 받는다 — 같은 어댑터가 둘 다 만족하지 않는다(파일이 갈렸다).
        self.zone_repository = zone_repository
        self.zone_queries = zone_queries

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        aircon_ids: Sequence[UUID],
    ) -> list[UUID]:
        """존의 배정을 통째로 갈아끼운다.

        1. 저장소 원자 슬롯에 전량을 넘긴다 — 해제와 배정이 한 트랜잭션이다.
        2. `None` 이면(대상이 없거나 남의 매장 것) 404 로 접는다.
        3. 요청과 실제로 붙은 것의 차집합이 남의 매장 에어컨이다 — 있으면 400.
        4. 배정을 감사로 남긴다 — **저장 성공 뒤**다.

        Args:
            admin: 배정하는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id: 대상. 매장 경계는 존과 에어컨 양쪽 술어에 들어간다.
            aircon_ids: 이 존에 있어야 할 에어컨 **전량**. 빈 목록이면 전부 해제한다 —
                "아무것도 안 바꾼다" 가 아니다. 중복은 무시된다(집합으로 다룬다).

        Returns:
            실제로 이 존에 붙은 에어컨 id 목록.

        Raises:
            AppException: 존이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                목록에 남의 매장 에어컨이 섞였으면 ZONE_AIRCON_NOT_IN_STORE.
        """

        # 1 해제와 배정을 한 트랜잭션으로 — 두 슬롯으로 부르면 그 사이가 "빈 존" 이다.
        attached = self.zone_repository.replace_aircons(
            store_id=store_id, zone_id=zone_id, aircon_ids=aircon_ids
        )

        # 2 부재를 어휘로 옮긴다.
        if attached is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 3 차집합이 곧 남의 매장 에어컨이다(클래스 NOTE 의 순서 대가를 함께 읽어라).
        rejected = sorted(str(aircon_id) for aircon_id in set(aircon_ids) - set(attached))
        if rejected:
            raise AppException(
                ZoneErrorCode.ZONE_AIRCON_NOT_IN_STORE,
                detail=f"이 매장 소속이 아닌 에어컨: {', '.join(rejected)}",
            )

        # 4 감사. 무엇이 붙었는지가 이 사건의 내용이다.
        emit_zone_audit(
            event="zone_aircons_assigned",
            message="존 에어컨 배정",
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
            aircon_ids=[str(aircon_id) for aircon_id in attached],
        )
        return attached

    def detach(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        aircon_id: UUID,
    ) -> list[UUID]:
        """에어컨 한 대를 존에서 뗀다.

        1. 존 상세를 읽어 지금 붙어 있는 에어컨을 센다 — 없는 존이면 404.
        2. 그 목록에 대상이 없으면 404 — 뗄 것이 없다는 뜻이지 성공이 아니다.
        3. 그 한 대를 뺀 나머지를 전량으로 넘겨 갈아끼운다(같은 원자 슬롯).
        4. 배정을 감사로 남긴다 — 남은 목록이 곧 그 사건의 결과다.

        NOTE **1단계와 3단계 사이가 창이다.** 그 사이 같은 존에 다른 배정이 들어오면 이
        호출이 그것을 되돌린다 — 전량 계약이라 "남은 목록" 이 통째로 이긴다. 닫으려면
        저장소에 "한 대만 뗀다" 슬롯이 따로 있어야 하는데, 오늘 그 슬롯을 열면 배정 갱신의
        진입점이 둘이 되어 전량 계약이 깨진다. 관리자 한 사람이 한 화면에서 누르는 동작이라
        이 창을 알고 남긴다.

        Args:
            admin: 떼는 관리자.
            store_id, zone_id: 대상 존.
            aircon_id: 뗄 에어컨.

        Returns:
            떼고 남은 배정 목록.

        Raises:
            AppException: 존이 없으면 ZONE_NOT_FOUND, 그 존에 안 붙어 있는 에어컨이면
                ZONE_AIRCON_NOT_ASSIGNED.
        """

        # 1 지금 붙어 있는 것을 센다.
        view = self.zone_queries.find_zone_with_aircons(store_id, zone_id)
        if view is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 대상이 그 존에 없으면 404 — 조용히 성공으로 삼키면 오타를 아무도 못 본다.
        assigned = [aircon.id for aircon in view.aircons]
        if aircon_id not in assigned:
            raise AppException(ZoneErrorCode.ZONE_AIRCON_NOT_ASSIGNED)

        # 3 남은 것을 전량으로 넘긴다 — 배정 갱신의 진입점은 이 슬롯 하나뿐이다.
        remaining = [other for other in assigned if other != aircon_id]
        attached = self.zone_repository.replace_aircons(
            store_id=store_id, zone_id=zone_id, aircon_ids=remaining
        )
        if attached is None:
            # 1단계와 3단계 사이에 존이 지워졌다. 같은 부재라 같은 어휘로 말한다.
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 4 감사. 배정 갱신과 같은 사건이라 같은 이벤트 이름을 쓴다 — 뗀 것도 배정의
        #   한 모양이고, 이름을 가르면 "이 존의 배정 이력" 을 두 축으로 세게 된다.
        emit_zone_audit(
            event="zone_aircons_assigned",
            message="존 에어컨 배정 해제",
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
            aircon_ids=[str(other) for other in attached],
            detached_aircon_id=str(aircon_id),
        )
        return attached
