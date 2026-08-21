"""application · Usecase — 운영자가 한 존의 시간표를 통째로 갈아 끼운다.

편집 화면이 쥐고 있는 시간표 전체를 받아 그대로 저장한다(D6 — **전체 교체**). 받은 것을
걸러내지 않는다: 목록에 없는 좌표는 지워지고, 빈 목록은 *"전부 지운다"* 는 뜻이다
(`SaveStoreScheduleUsecase` 가 같은 자리에서 같은 말을 적어 뒀다).

값 규칙은 짓지 않는다 — 요일·설정 온도 범위는 `ZoneSchedule` 엔티티가 지고(D4), 한 목록
안 좌표 충돌은 도메인 서비스(`zone_schedule_service.validate_no_conflict`)가 진다. 이
파일이 하는 일은 **그 둘이 낸 `ValueError` 를 채널 어휘로 옮기고 순서를 짜는 것**이다.

**바뀐 것만 이력으로 남긴다.** 운영자가 고친 것도 `cause=OPERATOR` 로 표에 앉아야 사장님
눈에 *"우리가 고친 것"* 과 *"자기가 누른 것"* 이 갈린다(`ScheduleChangeCause` docstring). 남는
것이 없으면 되돌리기가 이 저장을 못 보고 그 앞 묶음을 물어, 방금 저장한 값 위에 옛 값을
되씌운다 — 이력이 되돌리기의 눈이다.

- 밟는 순서: 존 실재 확인 → 엔티티로 옮기기 → 좌표 충돌 선판정 → **옛 목록 읽기** →
  통째 교체 → 이력 → 감사 → 봉투.
- 규칙을 맡기는 협력자: `ZoneSchedule`(값 범위) · `zone_schedule_service`(좌표 충돌) ·
  `zone_schedule_change_service.switch_diffs`(무엇이 바뀌었나).
- **쓰기는 한 경계 안이다** — 통짜 교체와 이력을 `UnitOfWork` 로 묶는다. 갈리면 시간표만
  바뀌고 이력이 없는 상태가 남고, 그때 되돌리기는 이 저장을 못 보고 그 앞 묶음을 문다(위
  문단이 말한 그 재발 조건이다). 시간표와 이력을 함께 쓰는 창구 넷이 같은 모양이다.
- **읽기는 경계 밖이다** — 옛 목록을 `with` 앞에서 읽고 값만 들고 들어간다(포트 docstring
  의 규약). 그 조회 슬롯이 주변 트랜잭션에 합류하지 않아서이기도 하다(아래 NOTE).
- 부작용: 그 존의 `zone_schedules` 행 전부를 지우고 다시 넣는다. 무엇이 지워졌는지는
  `zone_schedule_changes` 에 남으므로 되돌리기 창구가 이 저장을 무를 수 있다.
"""

from datetime import datetime, time
from typing import Callable
from uuid import UUID

from pydantic import BaseModel, ConfigDict
from uuid6 import uuid7

from app.common.clock import utc_now
from app.common.error import AppException, ZoneErrorCode
from app.core.application.zone.result.zone_schedule_result import ZoneScheduleResult
from app.core.application.zone.zone_audit import emit_zone_audit
from app.core.domain.models.auth.values.session import DashboardSession
from app.core.domain.models.zone.enums.schedule_change_cause import ScheduleChangeCause
from app.core.domain.models.zone.schedule import ZoneSchedule
from app.core.domain.models.zone.schedule_change import ZoneScheduleChange
from app.core.domain.services.zone import zone_schedule_change_service, zone_schedule_service
from app.core.ports.repositories.zone_repository import ZoneRepository
from app.core.ports.repositories.zone_schedule_change_repository import (
    ZoneScheduleChangeRepository,
)
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository
from app.core.ports.unit_of_work import UnitOfWork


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
    *"저장했다"* 가 거짓이 되므로 5단계가 그것을 다시 404 로 접는다. 창 자체를 닫는 것은
    이 층이 아니다: 교체 슬롯이 경계 술어를 **자기 락 SELECT 에** 걸고 있어(어댑터 (1)),
    거기서 0행이면 어떤 문장도 발행되지 않는다.

    NOTE **옛 목록 읽기와 교체 사이도 창이고, 그쪽은 오늘 못 닫는다.** 4단계의
    `find_all` 은 경계 밖이라 교체가 잡는 존 락 바깥에서 읽는다. 그래서 운영자 저장 둘이
    겹치면 뒤엣것이 읽은 옛 목록이 앞엣것의 교체 이전 값일 수 있고, 그때 이 저장이 남기는
    이력의 `before_c` 는 **이미 지나간 값**을 말한다(시간표 자체는 교체 슬롯의 락이
    줄세우므로 마지막 저장 값 그대로다 — 어긋나는 것은 이력의 출발점뿐이다).

    **블록 안으로 옮겨도 안 닫힌다.** 그 조회 슬롯이 `read_tx()` 가 아니라
    `session_factory()` 를 직접 열어 주변 `UnitOfWork` 세션에 **합류하지 않기**
    때문이다(`PostgresZoneScheduleRepository` 클래스 NOTE — 이 어댑터의 읽기/쓰기 구분
    규율이 치르는 대가다). `with` 안에 넣으면 같은 블록 안에 있으면서 실제로는 별도
    트랜잭션인 조회가 되어, 창은 그대로인데 닫힌 것처럼 읽힌다. 그래서 밖에 둔다 —
    포트 docstring 이 *"읽어야 하면 블록 밖에서 읽고 값만 들고 들어온다"* 고 적은 자리이고,
    형제 셋(`create_feedback` · `expand_feedback` · `revert_schedule_change`)도 판정 재료를
    전부 `with` 앞에서 읽는다. 닫으려면 그 슬롯을 `read_tx` 로 옮기고 락 술어를 함께
    봐야 하는데, 그것은 어댑터를 바꾸는 다른 판이다.
    """

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_repository: ZoneScheduleRepository,
        zone_schedule_change_repository: ZoneScheduleChangeRepository,
        unit_of_work: UnitOfWork,
        clock: Callable[[], datetime] = utc_now,
    ):
        # 시각은 여기서 읽는다 — 도메인 서비스·엔티티는 시계를 모른다
        # (`app/common/clock.py` 규약 §2).
        self.zone_repository = zone_repository
        self.zone_schedule_repository = zone_schedule_repository
        self.zone_schedule_change_repository = zone_schedule_change_repository
        self.unit_of_work = unit_of_work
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
        4. 갈아 끼우기 **전** 목록을 읽어 둔다 — 교체가 지나가면 옛 값을 볼 자리가 없다.
           경계 **밖**에서 읽고 값만 들고 들어간다(클래스 NOTE 둘째).
        5·6. 한 트랜잭션으로 앉힌다 — 통째 교체와 이력 한 묶음.
           5) `ZoneScheduleRepository.replace_all`. 보낸 것이 있는데 빈 목록이 돌아오면
              그 사이 존이 사라진 것이라 404.
           6) **바뀐 좌표만** 이력으로 남긴다 — 저장 한 번이 묶음 하나(`group_id`)이고
              까닭은 `OPERATOR` 다. 바뀐 것이 없으면 부르지 않는다(빈 묶음을 안 남긴다).
        7. 누가 무엇을 저장했는지 감사로 남긴다 — **저장 뒤여야** "저장됐다" 가 거짓이
           안 된다.
        8. 저장된 것을 봉투로 옮겨 낸다 — 조회와 같은 모양이다.

        Args:
            admin: 저장하는 관리자. `member_id` 가 감사와 이력의 행위자로 실린다.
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

        # 4 옛 목록. **교체 앞이라야 한다** — 뒤에서 읽으면 방금 앉힌 것이 나온다.
        #   경계 밖이다 — 이 조회는 경계에 합류하지 않으므로 안에 넣어도 창이 안 닫힌다
        #   (클래스 NOTE 둘째).
        previous = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # 5·6 교체와 이력을 한 경계 안에서 앉힌다. 이력이 못 앉으면 시간표도 되감긴다 —
        #     갈리면 되돌리기가 이 저장을 못 보고 그 앞 묶음을 문다(모듈 docstring).
        with self.unit_of_work:
            # 5 통째 교체.
            saved = self.zone_schedule_repository.replace_all(
                store_id=store_id, zone_id=zone_id, schedules=schedules
            )
            if entries and not saved:
                # 보낸 것이 있는데 아무것도 안 남았다 = 1과 여기 사이에 존이 사라졌다.
                # 빈 목록을 보낸 경우와 겸하므로 `entries` 가 있을 때만 그렇게 읽는다.
                raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

            # 6 이력. 같은 경계 안이다.
            self._record_changes(
                admin=admin,
                store_id=store_id,
                zone_id=zone_id,
                previous=previous,
                saved=saved,
                now=now,
            )

        # 7 감사. 저장 성공 뒤다.
        emit_zone_audit(
            event="zone_schedule_saved",
            message="존 시간표 저장",
            admin=admin,
            store_id=store_id,
            zone_id=zone_id,
            entry_count=len(saved),
            # 로그 레코드 시각이 아니라 **앱 시계로 못박은 저장 시각**을 싣는다 — 바로
            # 위에서 남긴 이력 행들이 같은 `now` 를 들고 갔다. 표에 앉는 `created_at` 은
            # 결국 DB 가 정하지만(`record` 가 앱 시각을 안 싣는다), 이 한 걸음 안에서
            # 감사와 이력이 서로 다른 시계를 보는 자리는 없어야 한다.
            saved_at=now.isoformat(),
        )

        # 8 저장된 것을 조회와 같은 봉투로 되비춘다.
        return ZoneScheduleResult.of(zone_id, saved)

    def _record_changes(
        self,
        *,
        admin: DashboardSession,
        store_id: UUID,
        zone_id: UUID,
        previous: list[ZoneSchedule],
        saved: list[ZoneSchedule],
        now: datetime,
    ) -> None:
        """이 저장이 실제로 바꾼 좌표들을 한 묶음으로 남긴다. **경계 안에서만 부른다.**

        **저장 한 번이 묶음 하나다**(`uuid7()`). 되돌리기가 묶음 단위로 돌기 때문이다
        (`ZoneScheduleChangeRepository.find_latest_group`) — 한 저장이 묶음 여럿을 남기면
        되돌리기 한 번이 그 저장의 일부만 무르고, 하나를 여러 저장이 나눠 쓰면 남의 걸음까지
        딸려 물린다.

        **무엇이 바뀌었나는 도메인이 답한다**(`switch_diffs`). 통짜 교체라 여섯 행이 매번
        다시 앉지만 이력이 되는 것은 **바뀐 좌표뿐**이고, 그 판정은 목록 전체를 봐야 나와서
        이 층에 두지 않는다.

        **빈 묶음을 안 남긴다.** 같은 값을 다시 누른 저장이 정상 경로라, 그때 이력 0행을
        남기는 것과 호출을 접는 것이 같은 뜻이다(포트 `record` docstring).

        Args:
            admin: 누른 사람. `member_id` 는 회원 UUID 의 문자열 표기다
                (`DashboardSession` 이 문자열로 들고 다닌다).
            store_id, zone_id: 이력의 귀속. 좌표는 FK 가 아니라 **값 복사**다.
            previous: 교체 전 전환점 전부.
            saved: 교체 뒤 전환점 전부 — 입력 목록이 아니라 저장소가 되돌려준 것이다.
            now: 감사와 **같은 순간**. 저장 시각의 정본은 DB(`server_default now()`)지만,
                두 자리가 한 시계를 보고 있다는 사실은 이 인자가 진다.
        """
        diffs = zone_schedule_change_service.switch_diffs(previous, saved)
        if not diffs:
            return

        group_id = uuid7()
        self.zone_schedule_change_repository.record(
            changes=[
                ZoneScheduleChange(
                    id=uuid7(),
                    group_id=group_id,
                    store_id=store_id,
                    zone_id=zone_id,
                    iso_weekday=diff.iso_weekday,
                    at=diff.at,
                    kind=diff.kind,
                    before_c=diff.before_c,
                    after_c=diff.after_c,
                    cause=ScheduleChangeCause.OPERATOR,
                    actor_member_id=UUID(admin.member_id),
                    created_at=now,
                )
                for diff in diffs
            ]
        )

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
