"""application · Usecase — 사장님이 한 존을 자동/수동으로 돌리고 복귀를 예약한다.

앱의 *"자동제어 끄기 · 8시간 뒤 자동"* 이 여기로 온다. 하는 일은 **지시를 쌓는 것**이지
무엇을 쏘는 것이 아니다 — 이 판에 발행이 없고, 쌓인 지시를 읽어 5분마다 쏘는 것은 축 3이다.

**복귀는 미래 행이다.** *"8시간 뒤 자동"* 은 지금 `MANUAL` 행과 8시간 뒤 `AUTO` 행 **둘**을
한 번에 저장하는 것이고, 만료 시각에 무엇을 발동시킬 것이 없다 — 그 시각이 지난 뒤 판정이
읽으면 답이 이미 `AUTO` 다. 그래서 이 창구가 여는 길은 하나이며 취소·재예약도 같은 길이다.

**복귀 시각이 없으면 "해제할 때까지" 다.** 그것이 기본이고 예외가 아니다 — 난방철엔 이
시스템이 할 일이 없어(`mode=COOL` 고정) 계절 정지가 정상 운영의 일부이고, 사장님이 수동으로
돌린 것은 되돌릴 대상이 아니라 존중할 의사표시다.

- 밟는 순서: 존 실재 확인 → 복귀 시각 판정 → 지시 세우기 → 저장하기 → 감사 → 봉투.
- 규칙을 맡기는 협력자: `ZoneOperationMode`(시각의 타임존) · `ZoneModeService.resolve_mode`
  (*"지금 무슨 모드인가"* — 응답이 말하는 모드를 여기서 다시 고르지 않는다).
- 트랜잭션을 열지 않는다 — 살아 있는 미래 행 취소와 삽입을 한 트랜잭션으로 묶는 것은 저장소
  슬롯(`ZoneOperationModeRepository.schedule`)이고, 그 경계는 어댑터 안이다.
- **매장 경계를 여기서 본다.** 모드 저장 포트에는 매장 인자가 없고(그 포트 docstring),
  세션이 여기까지만 오기 때문이다 — `CreateFeedbackUsecase` 가 같은 자리에서 같은 확인을
  한다. 이 확인이 빠지면 남의 매장 존의 모드를 바꾼 200 이 나간다.
"""

import logging
from datetime import datetime
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.domain.models.auth.values.session import MobileSession
from app.core.domain.models.zone.enums.operation_mode import OperationMode
from app.core.domain.models.zone.operation_mode import ZoneOperationMode
from app.core.domain.services.zone.zone_mode_service import ZoneModeService
from app.core.ports.repositories.zone_operation_mode_repository import ZoneOperationModeRepository
from app.core.ports.repositories.zone_repository import ZoneRepository

logger = logging.getLogger(__name__)


class ZoneOperationModeResult(BaseModel):
    """`SetZoneOperationModeUsecase.execute` 의 반환 — 그 존이 지금 무슨 모드로, 언제까지인가.

    **Result 는 usecase 파일 안이 자리다** — 돌려주는 유즈케이스가 이 파일 하나뿐이라
    `result/` 아래로 올리지 않는다(`ZoneListResult` 와 같은 근거).

    `effective_at` 을 안 든다. 지금 저장한 지시의 효력 시작은 **곧 지금**이라 응답이 그것을
    말해도 화면이 그릴 것이 없고, *"언제부터"* 를 묻는 자리는 목록 창구의 배지
    (`ZoneWithModeView.effective_at`)다 — 그쪽은 남이 눌러 둔 지시도 함께 본다.
    """

    # 응답 본문 그 자체다 — 라우터가 이 타입을 그대로 통과시킨다.
    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 모드를 바꾼 존
    mode: OperationMode  # 그 존이 지금 도는 모드. 판정은 도메인이 냈다
    # 복귀 예약 시각. `None` 이면 **해제할 때까지**이고 그것이 기본이다.
    until: datetime | None = None


class SetZoneOperationModeUsecase:
    """존 운영 모드 전환 유즈케이스 — 지시를 쌓고 복귀를 예약한다.

    NOTE **존 실재 확인과 저장하기 사이는 창이다.** 그 사이에 존이 지워지면 저장소 슬롯이
    아무것도 취소하지 않고 아무것도 넣지 않은 채 빈 목록을 준다 — 그 답을 성공으로 읽으면
    *"수동으로 돌렸다"* 가 거짓이 되므로 4단계가 그것을 다시 404 로 접는다. 창 자체를 닫는
    것은 이 층이 아니다: 그 슬롯이 존 락을 먼저 잡고 0행이면 어떤 문장도 발행하지 않는다.
    """

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_operation_mode_repository: ZoneOperationModeRepository,
        zone_mode_service: ZoneModeService,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모른다
        # (`app/common/clock.py` 규약 §2).
        self.zone_repository = zone_repository
        self.zone_operation_mode_repository = zone_operation_mode_repository
        # 응답이 말하는 모드를 여기서 다시 고르지 않는다 — 저장한 행 전부를 이 판정에 넘긴다.
        self.zone_mode_service = zone_mode_service
        self.clock = clock

    def execute(
        self,
        *,
        session: MobileSession,
        zone_id: UUID,
        mode: OperationMode,
        until: datetime | None = None,
    ) -> ZoneOperationModeResult:
        """그 존을 `mode` 로 돌리고, `until` 이 있으면 그 시각의 자동 복귀까지 함께 저장한다.

        1. 존이 **세션의 매장 것인지** 확인한다 — 아니면 404 이고 아무것도 저장하지 않는다.
           남의 매장 존과 없는 존을 가르지 않는다(가르면 id 실재 여부가 새어 나간다).
        2. 복귀 시각을 잰다 — 자동에 복귀를 걸었으면 400, 이미 지난 시각이면 400.
           **둘 다 저장 앞이다**: 여기까지 통과한 요청만 행을 만든다.
        3. 저장할 지시를 세운다 — 지금 행 하나, 복귀가 있으면 미래 `AUTO` 행 하나 더.
           **둘이 한 목록으로 가는 것이 요점이다**(포트 docstring): 갈린 호출로 넣으면
           뒤엣것이 앞엣것을 미래 행으로 보고 취소한다.
        4. 한 번에 저장한다(`ZoneOperationModeRepository.schedule`) — 살아 있는 미래 예약
           취소가 그 슬롯 안에 있다. 빈 목록이 돌아오면 1과 여기 사이에 존이 사라진 것이라 404.
        5. 누가 무엇을 눌렀는지 감사로 남긴다 — **저장한 뒤여야** "바꿨다" 가 거짓이 안 된다.
        6. 저장된 지시로 봉투를 세운다 — 응답의 모드는 도메인 판정이 낸 것이다.

        Args:
            session: 모바일 세션. 매장 경계와 행위자(`actor_member_id`)가 여기서 나온다.
            zone_id: 모드를 바꿀 존.
            mode: 무엇으로 돌리나. 어휘의 정본은 `OperationMode` 다.
            until: 자동으로 돌아올 시각. **절대 시각이고 tz-aware 여야 한다** — 프리셋
                (*"오늘 영업 끝까지"* · *"8시간"*)이 계산해 채우는 것은 화면 몫이다.
                `None` 이면 해제할 때까지이고, 그것이 기본이다.

        Returns:
            그 존이 지금 도는 모드와 복귀 예약 시각.

        Raises:
            AppException: 존이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                자동에 복귀를 걸었으면 ZONE_OPERATION_MODE_UNTIL_NOT_ALLOWED,
                복귀 시각이 이미 지났으면(같은 순간 포함) ZONE_OPERATION_MODE_UNTIL_PAST.
        """
        now = self.clock()
        store_id = UUID(session.store_id)
        actor_member_id = UUID(session.member_id)

        # 1 매장 경계. 저장소가 경계 술어를 함께 걸어 조회하므로 남의 매장 존과 없는 존이
        #   여기서는 같은 `None` 이다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 복귀 시각 판정. 저장 앞이라 거절된 요청은 행을 하나도 안 남긴다.
        if until is not None:
            if mode is OperationMode.AUTO:
                raise AppException(ZoneErrorCode.ZONE_OPERATION_MODE_UNTIL_NOT_ALLOWED)
            if until <= now:
                raise AppException(ZoneErrorCode.ZONE_OPERATION_MODE_UNTIL_PAST)

        # 3 지시를 세운다. 엔티티에 팩토리가 없는 그대로 여기서 세운다 — 새 예약은 행
        #   하나를 만드는 일이 아니라 취소와 삽입이 묶인 절차라 한 인스턴스가 못 진다.
        #
        #   **두 행이 같은 `created_at` 을 든다.** 한 번의 누름에서 나온 것이라 *"언제
        #   지시했나"* 가 같아야 하고, 갈리는 것은 효력 축(`effective_at`)뿐이다.
        #   NOTE 여기서 든 `created_at` 은 저장되지 않는다 — 그 컬럼은 DB 시계를 유지하고
        #   (`server_default now()`) 저장소가 되읽어 준다. 엔티티를 세우려면 값이 필요해서
        #   읽을 뿐이다(`CreateFeedbackUsecase` 의 같은 NOTE).
        directives = [
            ZoneOperationMode(
                id=uuid7(),
                zone_id=zone_id,
                mode=mode,
                effective_at=now,
                actor_member_id=actor_member_id,
                created_at=now,
            )
        ]
        if until is not None:
            directives.append(
                ZoneOperationMode(
                    id=uuid7(),
                    zone_id=zone_id,
                    mode=OperationMode.AUTO,
                    effective_at=until,
                    actor_member_id=actor_member_id,
                    created_at=now,
                )
            )

        # 4 저장하기. 살아 있는 미래 예약 취소가 이 슬롯 안이다 — 안 그러면 지난 예약의
        #   `AUTO` 가 나중에 발동한다(D5).
        saved = self.zone_operation_mode_repository.schedule(zone_id=zone_id, rows=directives)
        if not saved:
            # 보낼 지시가 있는데 아무것도 안 저장됐다 = 1과 여기 사이에 존이 사라졌다.
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 5 감사. 저장한 뒤다. 존 쓰기 헬퍼(`emit_zone_audit`)를 안 쓰는 것은 그 헬퍼가
        #   관리자 세션을 받기 때문이다 — 이 창구의 행위자는 사장님이고, 모바일 갈래는
        #   `CreateFeedbackUsecase` 처럼 제 자리에서 남긴다.
        logger.info(
            "존 운영 모드 전환",
            extra={
                "_obs": {
                    "event": "zone_operation_mode_set",
                    "log_group": "audit",
                    "payload": {
                        "member_id": session.member_id,
                        "store_id": session.store_id,
                        "zone_id": str(zone_id),
                        "mode": mode.value,
                        # 예약이 없으면 `None` — *"해제할 때까지"* 가 로그에서도 값이다.
                        "until": until.isoformat() if until is not None else None,
                    },
                }
            },
        )

        # 6 봉투. 모드를 여기서 고르지 않는다 — 저장한 행 전부와 시각을 도메인에 넘겨 받는다.
        #   복귀 시각도 저장된 행에서 읽는다: 입력 값을 되비추면 저장이 다른 것을 저장했을 때
        #   응답이 그것을 못 말한다.
        return ZoneOperationModeResult(
            zone_id=zone_id,
            mode=self.zone_mode_service.resolve_mode(saved, now),
            until=min((row.effective_at for row in saved if row.effective_at > now), default=None),
        )
