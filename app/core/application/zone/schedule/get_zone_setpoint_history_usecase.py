"""application · Usecase — 한 구역의 시간표를 창에 펼쳐 계단 오버레이 재료로 낸다.

통계 탭 그래프가 실측 곡선 위에 *"그때 몇 도로 맞춰 뒀나"* 를 계단으로 겹쳐 그린다.
표본이 균일한 실측 창구(`GetZoneReadingsUsecase`)와 **창구를 가른 이유는 모양과 쓰임이
다르기 때문이다** — 저쪽은 창과 해상도로 폭이 정해지는 표본 배열이고 이쪽은 시각과 값이
불규칙한 전환점 목록이다. 넓은 창에서는 계단을 아예 안 그리므로(30일치 계단은 화면에서
안 읽힌다) 매번 함께 실어 보내면 대부분 버려지고, 한 창구로 합치면 해상도 파라미터가 두
축에 서로 다른 뜻으로 걸린다.

**재료가 시간표 하나다.** 이력 표(`zone_schedule_changes`)를 안 섞는다 — 피드백이 세운
조정도 `zone_schedules` 에 전환점으로 서므로(§B-3) 시간표가 그 조정을 이미 안다. 출처가
둘이면 갈릴 때 무엇이 맞는지 답할 자리가 없다.

- 밟는 순서: 요청 모양 판정(창 방향 → 창 넓이) → 구역 실재 확인 → 창에 펼치기 → 화면 계약.
- 규칙을 맡기는 협력자: `ZoneScheduleService` — *"창 시작을 지배하던 값"* 과 *"자정은 끄기로
  시작한다"* 는 둘 다 전환점 전량을 봐야 나오는 판정이라 도메인이 진다.
- 트랜잭션을 열지 않는다 — 읽기뿐이고 각자 자기 세션에서 끝난다.
- NOTE 그래서 두 읽기 사이가 창이다. 그 사이에 구역이 지워지면 전환점도 CASCADE 로 함께
  사라져 **첫 칸만** 나간다 — 없는 구역을 404 로 접는 것과 답이 갈리지만, 읽기라 거짓을
  저장하지 않는다(`GetZoneScheduleUsecase` 가 같은 자리에 같은 메모를 든다).
"""

from datetime import datetime, timedelta
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.common.clock import to_kst
from app.common.error import AppException, MobileErrorCode, ZoneErrorCode
from app.core.domain.services.zone.zone_schedule_service import ZoneScheduleService
from app.core.ports.repositories.zone_repository import ZoneRepository

# 한 번에 펼칠 수 있는 창의 넓이. 넘으면 400 이다.
#
# 이틀인 근거는 계단이 읽히는 폭이다 — 폰 한 화면의 가로 픽셀이 400 언저리인데 일주일치
# 전환점을 거기 얹으면 계단이 서로 붙어 선 하나가 된다. **그 상한을 서버가 드는 자리가
# 여기다**: *"넓은 창에서는 계단을 안 그린다"* 를 화면 판단에 맡기면 그 규율이 클라이언트
# 수만큼 갈리고, 그중 하나가 안 지키는 날 한 달치 전환점이 한 응답에 실린다.
MAX_WINDOW = timedelta(days=2)


class ZoneSetpointStepResult(BaseModel):
    """계단 한 칸 — *"이 순간부터 이 값"*.

    **값이 `null` 이면 끄기다.** 그 구간을 화면이 안 그리는 것이지 칸이 없는 것이 아니다 —
    빼면 그 앞 칸의 값이 다음 칸까지 이어져 꺼진 시간이 켜진 것으로 보인다.

    시각은 매장 벽시계(KST)로 접힌 값이라 오프셋 `+09:00` 을 달고 나간다. 실측 표본의
    눈금(`ZoneReadingSampleResult.at`)과 같은 시간축 위의 순간이고, 표기만 갈린다.
    """

    model_config = ConfigDict(frozen=True)

    at: datetime  # 이 값이 시작되는 순간. 첫 칸은 언제나 창의 시작이다
    setpoint_c: int | None  # 그때부터의 설정 온도. None 이면 끄기


class ZoneSetpointHistoryResult(BaseModel):
    """한 구역의 설정값 계단 한 창.

    **칸이 하나인 것이 정상 상태다** — 창 안에 전환점이 없으면 창 시작을 지배하던 값
    하나만 나간다. 그 한 칸이 없으면 화면이 창 왼쪽 끝을 못 그린다.

    해상도를 안 싣는다 — 실측 봉투가 그것을 싣는 것은 표본이 시작 시각만 들고 폭을 안 들기
    때문이고(그 타입 docstring), 계단은 다음 칸의 시각이 곧 앞 칸의 끝이라 폭을 따로 말할
    것이 없다.
    """

    model_config = ConfigDict(frozen=True)

    zone_id: UUID  # 이 계단의 주인. 칸마다 되풀이하지 않고 봉투가 한 번 든다
    # 칸이 0개인 창은 없지만(첫 칸이 언제나 선다) 가변 기본값으로 둔다 — pydantic 이
    # 인스턴스마다 새 리스트를 만들어 공유 위험이 없다(`ZoneScheduleResult.entries` 와 같은 자리).
    steps: list[ZoneSetpointStepResult] = []

    @classmethod
    def of(cls, zone_id: UUID, steps: list[tuple[datetime, int | None]]) -> "ZoneSetpointHistoryResult":
        """도메인이 펼친 `(시각, 값)` 목록을 봉투에 담는다 — 구역 축은 인자로 받는다.

        목록에서 `zone_id` 를 뽑을 수 없는 것은 계단 칸이 구역을 안 들기 때문이다
        (`ZoneScheduleResult.of` 와 같은 자리).
        """
        return cls(
            zone_id=zone_id,
            steps=[ZoneSetpointStepResult(at=at, setpoint_c=setpoint_c) for at, setpoint_c in steps],
        )


class GetZoneSetpointHistoryUsecase:
    """한 구역의 시간표를 창 안의 실제 시각으로 펼쳐 계단 목록으로 낸다."""

    def __init__(
        self,
        zone_repository: ZoneRepository,
        zone_schedule_service: ZoneScheduleService,
    ):
        # 구역 실재만 물으므로 조회 포트(`ZoneQueries`)가 아니라 정본 포트를 받는다 — 그쪽은
        # 배정 에어컨까지 함께 긁어 오는 투영이라 여기서 쓰지 않을 것을 읽는다
        # (`GetZoneScheduleUsecase` 와 같은 자리·같은 근거).
        self.zone_repository = zone_repository
        # 시간표 저장소를 직접 안 받는다 — 전환점 전량을 읽는 것도 *"그 시각을 지배하는
        # 값"* 을 고르는 것도 이 서비스가 진다(그 모듈 docstring).
        self.zone_schedule_service = zone_schedule_service

    def execute(
        self, *, store_id: UUID, zone_id: UUID, start: datetime, end: datetime
    ) -> ZoneSetpointHistoryResult:
        """그 구역의 시간표를 `[start, end)` 에 펼쳐 계단 목록으로 낸다.

        1. 창의 방향을 본다 — 끝이 시작보다 뒤여야 한다. 아니면 400.
        2. 창의 넓이를 상한과 견준다 — 넘으면 400. **조회 전에** 재는 것은 이 판정의 재료가
           요청뿐이라 DB 를 안 봐도 답이 나오기 때문이다.
        3. 구역 실재를 확인한다 — 없거나 남의 매장 것이면 404. 이 확인이 빠지면 없는 구역과
           시간표가 빈 구역이 같은 응답이 된다.
        4. 창을 매장 벽시계(KST)로 접어 펼친다. 요일·시각이 벽시계 좌표라 UTC 로 넣으면
           자정 언저리에 하루가 어긋난다.
        5. 화면 모양으로 옮긴다 — 도메인이 낸 `(시각, 값)` 을 그대로 내보내지 않는다.

        **1·2 가 3 보다 앞이라도 실재 여부가 새지 않는다.** 두 판정의 재료가 요청뿐이라
        남의 매장 구역 id 를 넣든 없는 id 를 넣든 같은 400 이 나간다 — 새는 것은 답이
        **구역에 따라 갈릴 때**뿐이다(실측 창구와 같은 자리).

        Args:
            store_id: 매장 경계. **세션에서만 온다**(라우터 주석) — 두 협력자에 함께 넘겨
                남의 매장 구역을 막는다.
            zone_id: 계단의 주어인 구역.
            start: 창의 시작. 포함이고, 그 순간을 지배하던 값이 첫 칸이 된다.
            end: 창의 끝. 배제다.

        Returns:
            그 창의 계단 전부, 시각 오름차순. 첫 칸은 언제나 `start` 다.

        Raises:
            AppException(MobileErrorCode.MOBILE_READING_WINDOW_INVALID): 창이 뒤집혔거나
                길이가 0일 때. 실측 창구와 **같은 코드**다 — 사람이 할 다음 행동(시작과 끝을
                바꿔 보낸다)이 글자 하나까지 같아서 이름을 하나 더 만들지 않는다.
            AppException(MobileErrorCode.MOBILE_SETPOINT_HISTORY_WINDOW_TOO_WIDE): 창이
                `MAX_WINDOW` 보다 넓을 때. 이쪽은 실측과 **코드가 갈린다**: 저쪽은 해상도를
                낮추는 길이 남아 있고 여기는 기간을 좁히는 길뿐이다.
            AppException(ZoneErrorCode.ZONE_NOT_FOUND): 그 매장에 없는 구역일 때. 남의 매장
                구역과 아예 없는 구역을 가르지 않는다 — 가르면 id 실재 여부가 새어 나간다.
        """

        # 1 창의 방향. 길이 0 도 접는다 — 한 칸짜리 응답은 "창 안에 전환점이 없다" 와 같은
        #   모양이라, 화면이 자기 요청이 뒤집혔다는 사실을 못 배운다.
        if end <= start:
            raise AppException(MobileErrorCode.MOBILE_READING_WINDOW_INVALID)

        # 2 창의 넓이. 도메인은 `AppException` 을 안 던지므로(그 서비스 모듈 docstring)
        #   채널 어휘로 접는 것이 여기다.
        if end - start > MAX_WINDOW:
            raise AppException(
                MobileErrorCode.MOBILE_SETPOINT_HISTORY_WINDOW_TOO_WIDE,
                detail=f"설정 이력은 한 번에 {MAX_WINDOW.days}일까지 볼 수 있습니다",
            )

        # 3 구역 실재. 부재를 값으로 말하는 포트의 답을 여기서 어휘로 옮긴다.
        if self.zone_repository.find(store_id=store_id, zone_id=zone_id) is None:
            raise AppException(ZoneErrorCode.ZONE_NOT_FOUND)

        # 4 벽시계로 접어 펼친다. 끄기 전환점을 여기서 안 거른다 — 값이 `None` 인 칸도
        #   화면이 읽어야 그 구간을 비워 그린다.
        steps = self.zone_schedule_service.setpoints_in_window(
            store_id=store_id, zone_id=zone_id, start=to_kst(start), end=to_kst(end)
        )

        # 5 화면 모양으로 옮긴다.
        return ZoneSetpointHistoryResult.of(zone_id, steps)
