"""application · Usecase — 운영자가 한 존의 시간표를 통째로 갈아 끼운다.

편집 화면이 쥐고 있는 시간표 전체를 받아 그대로 저장한다(D6 — **전체 교체**). 받은 것을
걸러내지 않는다: 목록에 없는 좌표는 지워지고, 빈 목록은 *"전부 지운다"* 는 뜻이다
(`SaveStoreScheduleUsecase` 가 같은 자리에서 같은 말을 적어 뒀다).

값 규칙은 짓지 않는다 — 요일·설정 온도 범위는 `ZoneSchedule` 엔티티가 지고(D4), 한 목록
안 좌표 충돌은 도메인 서비스(`zone_schedule_service.validate_no_conflict`)가 진다. 이
파일이 하는 일은 **그 둘이 낸 `ValueError` 를 채널 어휘로 옮기고 순서를 짜는 것**이다.

- 밟는 순서: 존 실재 확인 → 엔티티로 옮기기 → 좌표 충돌 선판정 → 통째 교체 → 감사 → 봉투.
- 규칙을 맡기는 협력자: `ZoneSchedule`(값 범위) · `zone_schedule_service`(좌표 충돌).
- 트랜잭션을 열지 않는다 — 삭제와 삽입을 한 트랜잭션으로 묶는 것은 저장소 슬롯
  (`ZoneScheduleRepository.replace_all`)이고, 그 경계는 어댑터 안이다.
- 부작용: 그 존의 `zone_schedules` 행 전부를 지우고 다시 넣는다. **되돌릴 수 없다** —
  무엇이 지워졌는지 남기는 이력 표는 이 판에 없다(축 1C 의 H 갈래).
"""

from datetime import datetime, time
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.services.zone import zone_schedule_service
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


class ZoneScheduleEntry(BaseModel):
    """저장 요청이 실어 온 전환점 하나 — **아직 엔티티가 아니다.**

    이 유즈케이스의 입력 계약이고, 채널 DTO(`SaveZoneScheduleRequest`)가 여기까지 오지
    못하게 막는 자리다(R1 — `*Request` 는 라우터 안에서만 산다). `dict` 로 풀어 넘기지
    않는 것도 같은 이유다: 그러면 타입만 사라지고 채널의 입력 모양에 묶인 것은 그대로다
    (`NodePairing` 이 같은 자리에서 같은 모양을 든다).

    **값 규칙을 지지 않는다.** 요일·온도 범위를 여기서 재면 규칙이 엔티티와 두 벌이 되고,
    그 둘이 갈리는 날 *"여기선 되는데 저장이 거부"* 가 원인 없는 실패로 보인다. 그래서
    이 타입이 보는 것은 모양(타입)뿐이고, 규칙은 아래 2단계에서 엔티티가 잰다.

    `zone_id` 가 없다 — 좌표의 존 축은 경로가 정하고, 본문이 그것을 말할 자리가 없다.
    """

    model_config = ConfigDict(frozen=True)

    iso_weekday: int  # 1=월 … 7=일. 범위 판정은 엔티티가 진다
    at: time  # 전환 시각
    setpoint_c: int | None = None  # None 이면 끄기


class SaveZoneScheduleUsecase:
    """존 시간표 저장 유즈케이스 — 전체 교체.

    NOTE **존 실재 확인과 교체 사이는 창이다.** 그 사이에 존이 지워지면 교체 슬롯이
    아무것도 지우지 않고 아무것도 넣지 않은 채 빈 목록을 준다 — 그 답을 성공으로 읽으면
    *"저장했다"* 가 거짓이 되므로 4단계가 그것을 다시 404 로 접는다. 창 자체를 닫는 것은
    이 층이 아니다: 교체 슬롯이 경계 술어를 **자기 락 SELECT 에** 걸고 있어(어댑터 (1)),
    거기서 0행이면 어떤 문장도 발행되지 않는다.
    """

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모른다
        # (`app/common/clock.py` 규약 §2).
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.clock = clock

    def execute(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        entries: list[ZoneScheduleEntry],
    ) -> ZoneScheduleResult:
        """그 존의 전환점을 받은 것으로 통째로 갈아 끼운다.

        1. 존 실재를 **먼저** 확인한다(`ZoneRepository.find`) — 없으면 404. 이 확인 없이
           교체만 부르면 남의 매장 존에 저장했다는 200 이 나간다(포트 docstring).
        2. 받은 것을 엔티티로 옮긴다 — 요일·설정 온도 범위를 `ZoneSchedule` 이 재고, 그
           거절을 400 으로 옮긴다.
        3. 좌표 충돌을 선판정한다(`zone_schedule_service.validate_no_conflict`) — 저장
           PK 가 막기 전에 400 으로 거절한다.
        4. 통째로 갈아 끼운다(`ZoneScheduleRepository.replace_all`). **되돌릴 수 없는
           지점이다.** 보낸 것이 있는데 빈 목록이 돌아오면 그 사이 존이 사라진 것이라 404.
        5. 누가 무엇을 저장했는지 감사로 남긴다 — **저장 뒤여야** "저장됐다" 가 거짓이
           안 된다.
        6. 저장된 것을 봉투로 옮겨 낸다 — 조회와 같은 모양이다.

        Args:
            admin: 저장하는 관리자. `member_id` 가 감사에 실린다.
            store_id, zone_id: 대상. 좌표의 존 축은 이 인자가 정한다.
            entries: 저장할 전환점 전부. **빈 목록은 "전부 지운다" 는 뜻이다.**

        Returns:
            저장된 전환점 전부. 입력 목록이 아니라 저장소가 되돌려준 것이다.

        Raises:
            AppException: 존이 없거나 남의 매장 것이면 ZONE_NOT_FOUND,
                값 규칙을 어긴 전환점이 있으면 ZONE_SCHEDULE_INVALID,
                같은 좌표가 둘 이상이면 ZONE_SCHEDULE_DUPLICATE.
        """
        now = self.clock()

        # 1 존 실재를 먼저 확인한다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 2 엔티티로 옮긴다 — 값 규칙은 엔티티가 잰다. 하나씩 세우는 것은 거절에 **어느
        #   전환점인지**를 실어 주기 위해서다(목록째 세우면 좌표가 사라진다).
        schedules = [self._to_schedule(zone_id, entry) for entry in entries]

        # 3 좌표 충돌 선판정. 여기까지 온 충돌은 저장 PK 가 INSERT 중간에 막아 무번역
        #   500 이 된다(포트 docstring).
        try:
            zone_schedule_service.validate_no_conflict(schedules)
        except ValueError as error:
            raise AppException(ZoneErrorCode.ZONE_SCHEDULE_DUPLICATE, detail=str(error)) from error

        # 4 통째 교체. **되돌릴 수 없는 지점이다.**
        saved = self.zone_schedule_repository.replace_all(
            store_id=store_id, zone_id=zone_id, schedules=schedules
        )
        if entries and not saved:
            # 보낸 것이 있는데 아무것도 안 남았다 = 1과 여기 사이에 존이 사라졌다.
            # 빈 목록을 보낸 경우와 겸하므로 `entries` 가 있을 때만 그렇게 읽는다.
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 5 감사. 저장 성공 뒤다.
        emit_zone_audit(
            event="zone_schedule_saved",
            message="존 시간표 저장",
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
            entry_count=len(saved),
            # 로그 레코드 시각이 아니라 **앱 시계로 못박은 저장 시각**을 함께 싣는다 —
            # 무엇을 지웠는지 남기는 이력 표가 서는 날(축 1C 의 H 갈래) 그쪽 `created_at`
            # 과 같은 시계를 봐야 감사와 이력이 한 순간을 가리킨다.
            saved_at=now.isoformat(),
        )

        # 6 저장된 것을 조회와 같은 봉투로 되비춘다.
        return ZoneScheduleResult.of(zone_id, saved)

    @staticmethod
    def _to_schedule(zone_id: UUID, entry: ZoneScheduleEntry) -> ZoneSchedule:
        """전환점 하나를 엔티티로 옮기고, 값 규칙 위반을 채널 어휘로 접는다.

        엔티티는 `AppException` 을 던지지 않는다 — 값 규칙은 `ValueError` 로 세우고 그것을
        채널 어휘로 옮기는 것이 창구 몫이라고 그 파일이 적어 뒀다.

        거절 메시지에 **좌표만** 싣고 범위 숫자는 안 싣는다. 그 숫자의 정본은 엔티티이고
        (`MIN/MAX_SETPOINT_C`), 여기 베끼면 상한을 옮기는 날 응답이 옛 값을 말한다.
        """
        try:
            return ZoneSchedule(
                zone_id=zone_id,
                iso_weekday=entry.iso_weekday,
                at=entry.at,
                setpoint_c=entry.setpoint_c,
            )
        except ValueError as error:
            raise AppException(
                ZoneErrorCode.ZONE_SCHEDULE_INVALID,
                detail=f"{entry.iso_weekday}요일 {entry.at.isoformat()} 전환점의 값이 올바르지 않습니다",
            ) from error
