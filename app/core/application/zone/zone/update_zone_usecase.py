"""application · Usecase — 존의 이름·상태를 고친다."""

from datetime import datetime
from typing import Callable
from uuid import UUID

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.common.partial_update import NOT_SENT
from app.core.application.zone.result.zone_detail_result import ZoneResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.zone.enums.zone_status import ZoneStatus
from app.core.domain.models.zone.zone import Zone
from app.core.domain.services.zone.zone_service import ZoneService
from app.core.ports.queries.zone_queries import ZoneQueries
from app.core.ports.repositories.zone_repository import ZoneRepository


class UpdateZoneUsecase:
    """존 수정 유즈케이스 — 고칠 수 있는 것은 이름과 상태 둘이다.

    `NOT_SENT` 표식을 쓰는 이유는 `UpdateAirconUsecase` 와 같다: 기본값을 `None` 으로 두면
    "안 보냈다" 와 "비웠다" 가 같은 모양이 된다. 존에는 아직 비울 수 있는 필드가 없지만,
    표식을 안 쓰면 그런 필드가 생기는 날 이 시그니처가 두 뜻을 이미 합쳐 놓은 상태다.

    **상태 전이를 여기서 풀지 않는다.** `ACTIVE`/`INACTIVE` 를 각각 `Zone.activate`/
    `Zone.deactivate` 로 옮기기만 하고, "갈 수 있나" 는 엔티티가 진다(둘 다 멱등이라 같은
    상태를 다시 보내도 조용히 지나간다).
    """

    def __init__(
        self,
        zone_service: ZoneService,
        zone_repository: ZoneRepository,
        zone_queries: ZoneQueries,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 존 창구 중 셋을 다 받는 유일한 자리다. 도메인 서비스는 **이름 충돌 판정 하나**
        # 때문에 있고(그 판정은 매장의 다른 존들을 함께 봐야 해 엔티티가 못 답한다),
        # 갱신과 조회는 얹을 판정이 없어 포트를 직접 받는다(`ZoneService` 모듈 docstring).
        self.zone_service = zone_service
        self.zone_repository = zone_repository
        self.zone_queries = zone_queries
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        name: str = NOT_SENT,
        status: ZoneStatus = NOT_SENT,
    ) -> ZoneResult:
        """존 필드 일부를 고친다.

        1. 표식(`NOT_SENT`)이 아닌 키만 추린다 — 그것이 "이번에 보낸 키" 다.
        2. 이름을 보냈으면 충돌을 먼저 묻는다. **자기 자신은 빼고** 본다 — 부분 PATCH 가
           안 바뀐 이름을 함께 싣기 때문이다. 되살리는 요청(`status=ACTIVE`)도 같은 검사를
           탄다: 부분 UNIQUE 가 `ACTIVE` 만 보므로 접힌 동안 그 이름이 남에게 갔을 수 있다.
        3. 잠그고 복원한 엔티티에 전이를 먹여 통짜로 되쓴다(저장소 U 슬롯). 대상이 없거나
           남의 매장 것이면 저장소가 `None` 을 주고, 그것을 404 로 접는다.
        4. 무엇을 바꿨는지까지 감사로 남긴다 — 저장 성공 뒤다.
        5. 화면 계약으로 옮겨 낸다.

        Args:
            admin: 고치는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id: 대상. 매장 경계는 저장소의 잠그는 SELECT 가 진다.
            name: 새 이름. 안 보내면 표식이 그대로 남아 건너뛴다.
            status: 새 상태. `INACTIVE` 는 접기, `ACTIVE` 는 되살리기다.

        Returns:
            수정된 존의 화면 모양.

        Raises:
            AppException: 대상이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                바뀔 이름이 이미 쓰이면 ZONE_NAME_TAKEN.
        """
        now = self.clock()

        # 1 표식이 아닌 것만 추린다 — 이것이 곧 "이번에 보낸 키" 다.
        sent = {
            field: value for field, value in (("name", name), ("status", status)) if value is not NOT_SENT
        }
        # 어휘로 접는다. 라우터가 `model_dump()` 로 넘기면 이 값이 `StrEnum` 멤버가 아니라
        # 맨 문자열일 수 있고, 그러면 아래 `is` 비교가 조용히 거짓이 되어 되살리기 요청이
        # 전부 접기로 간다. 목록 밖 값은 채널 DTO 가 이미 걸렀다.
        if "status" in sent:
            sent["status"] = ZoneStatus(sent["status"])

        # 2 이름 충돌 선판정. **되살리기도 같은 검사를 탄다** — 접힌 존은 유니크에 안 세여
        #   그 이름이 그동안 남에게 갔을 수 있다. 그때 검사를 건너뛰면 저장 제약이
        #   무번역 500 으로 거절한다.
        renaming = "name" in sent
        reviving = sent.get("status") is ZoneStatus.ACTIVE
        if renaming or reviving:
            candidate = sent["name"] if renaming else self._current_name(store_id, zone_id)
            if self.zone_service.is_name_taken(store_id, candidate, exclude_zone_id=zone_id):
                raise AppException(
                    ZoneErrorCode.ZONE_NAME_TAKEN, detail=f"이미 쓰는 존 이름입니다: {candidate}"
                )

        # 3 잠그고 → 엔티티로 복원하고 → 전이를 먹이고 → 통짜로 되쓴다(저장소 U 슬롯).
        zone = self.zone_repository.update(
            store_id=store_id, zone_id=zone_id, mutate=lambda zone: self._apply(zone, sent, now)
        )
        if zone is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 4 감사. **무엇을 바꿨는지**까지 남긴다 — "수정됨" 만으로는 사후 추적이 안 된다.
        emit_zone_audit(
            event="zone_updated",
            message="존 수정",
            actor_member_id=UUID(admin.member_id),
            store_id=store_id,
            zone_id=zone_id,
            changed=sorted(sent),
        )

        # 5 라우터가 엔티티를 직접 안 보게 화면 계약으로만 감싼다.
        return ZoneResult.of(zone)

    def _current_name(self, store_id: UUID, zone_id: UUID) -> str:
        """되살리기만 보냈을 때 검사할 이름 — 지금 저장된 그 이름이다.

        없으면 3단계가 어차피 404 를 낸다. 여기서 먼저 던지지 않는 것은 그 판정을 두 곳에
        두지 않기 위해서다 — 빈 문자열은 어떤 ACTIVE 존과도 안 겹쳐 검사를 그냥 통과한다.
        """
        view = self.zone_queries.find_zone_with_aircons(store_id, zone_id)
        return view.zone.name if view is not None else ""

    @staticmethod
    def _apply(zone: Zone, sent: dict[str, object], now: datetime) -> None:
        """보낸 키를 엔티티 전이로 옮긴다 — **판정은 하나도 지지 않는다.**

        잠근 행이 살아 있는 동안 도는 콜백이라 여기서 저장소를 조회하거나 발행하면 그
        왕복만큼 락이 잡힌다(포트 `update` 의 `mutate` 계약).
        """
        if "name" in sent:
            zone.rename(sent["name"], now=now)  # type: ignore[arg-type]
        if "status" in sent:
            if sent["status"] is ZoneStatus.ACTIVE:
                zone.activate(now=now)
            else:
                zone.deactivate(now=now)
