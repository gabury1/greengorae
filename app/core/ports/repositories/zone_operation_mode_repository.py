"""ports · Repository — 존 운영 모드 지시(`zone_operation_modes`)의 영속 계약."""

from datetime import datetime
from typing import Optional, Protocol, runtime_checkable
from uuid import UUID

from app.core.domain.models.zone.operation_mode import ZoneOperationMode


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneOperationModeRepository(Protocol):
    def find_effective(self, *, zone_id: UUID, now: datetime) -> Optional[ZoneOperationMode]:
        """그 존에 `now` 시점 효력이 있는 지시 하나. 없으면 `None`.

        살아 있고(`cancelled_at IS NULL`) 이미 효력이 시작된(`effective_at <= now`) 행 중
        **가장 늦은** 것이다. 술어와 정렬이 도메인 판정(`ZoneModeService.resolve_mode`)과
        같은 것이라 답이 갈리지 않는다 — 그 서비스가 *"나중에 이 판정을 SQL 로 내려도 답이
        같다"* 고 적어 뒀고, 이 슬롯이 그 자리다.

        경계는 **같은 순간을 포함**한다(`<=`). 5분 틱이 정각에 도는 물건이라 예약 시각이 늘
        경계에 서고, 여기서 한 칸 밀리면 복귀가 한 틱 늦는다.

        **`None` 은 "지시가 없다" 이지 "모드를 모른다" 가 아니다.** 행이 0개인 존의 답은
        `AUTO` 이고(존이 태어나면 그 상태다) 그 기본값의 정본은 도메인이다 — 읽는 쪽은
        `resolve_mode([row] if row else [], now)` 로 옮기거나 `None` 을 `AUTO` 로 읽는다.
        그 기본값을 여기서 행으로 지어 돌려주지 않는다: 누구도 누르지 않은 지시가 실체처럼
        보이면 감사 축(`created_at`·`actor_member_id`)에 거짓말이 저장된다.

        Args:
            now: 판정 시각. tz-aware 여야 한다 — 저장 컬럼이 `timestamptz` 라 naive 를
                넘기면 서버 로컬시간 가정으로 해석돼 경계가 흔들린다.
        NOTE 화면은 이 슬롯이 아니라 조회 갈래(`ZoneModeQueries`)로 읽는다 — 존마다 부르면
        N+1 이라서다(그 포트 docstring). 5분 틱도 존마다 부르지 않고 매장 묶음마다
        `find_effective_for_zones` 로 한 번에 읽는다. 이 슬롯은 존 하나의 답을 내는 기준이고,
        묶음판의 술어가 이것과 같다.

        Returns:
            앞선 마지막 살아 있는 지시. 없으면 `None`(그 존은 `AUTO` 다).
        """
        ...

    def find_effective_for_zones(
        self, *, zone_ids: list[UUID], now: datetime
    ) -> dict[UUID, ZoneOperationMode]:
        """여러 존의 `find_effective` 를 한 번에 — 존 → 그 존에 `now` 시점 효력이 있는 지시.

        술어와 정렬이 `find_effective` 와 같다. 지시가 없는 존은 키가 없다 — `None` 과 같은
        뜻이라(그 존은 `AUTO` 다) 부르는 쪽은 `get(zone_id)` 로 읽는다. 5분 틱이 매장
        묶음마다 한 번 부른다.
        """
        ...

    def schedule(self, *, zone_id: UUID, rows: list[ZoneOperationMode]) -> list[ZoneOperationMode]:
        """새 지시를 저장한다 — **살아 있는 미래 행을 먼저 취소하고**, 받은 행들을 넣는다.

        **취소가 이 슬롯 안에 있는 것이 요점이다.** 안 하면 지난 예약의 `AUTO` 가 나중에
        발동한다 — *"오늘은 계속 수동"* 을 누른 사장님의 존이 어제 걸어 둔
        *"8시간 뒤 자동"* 때문에 저녁에 혼자 자동으로 돌아간다. 취소와 재예약이 같은
        절차라 경로가 하나로 남는다(D5).

        **살아 있는 미래 행** = `cancelled_at IS NULL AND effective_at > now`. 이미 효력이
        시작된 행은 건드리지 않는다 — 그것은 예약이 아니라 **일어난 일**이고, 접으면
        *"그때 사장님이 수동으로 돌렸다"* 는 이력이 사라진다. 취소는 소프트다(`cancelled_at`)
        — 이 레포는 예정된 것의 취소를 전부 소프트로 한다(`WorkOrder.canceled_at` ·
        `ControlOverride.status`).

        **그 둘이 한 트랜잭션이다.** 갈리면 그 사이에 *"취소는 됐는데 새 지시는 없는"* 존이
        관측되고, 삽입이 실패하면 사장님은 예약이 사라진 채 남는다.

        **`now` 를 인자로 안 받는다.** 취소 술어의 기준시각과 `cancelled_at` 에 찍히는 값이
        같아야 하는데, 둘을 앱이 정해 내려보내면 그 값과 저장 시각 사이가 창이다. 어댑터가
        **한 트랜잭션의 DB 시계 하나**를 읽어 술어와 스탬프에 함께 쓴다 — `created_at` 이
        `server_default now()` 인 것과 같은 시계라 이 표의 시각이 한 벌로 남는다.

        **좌표의 존 축은 `zone_id` 인자가 정한다.** 넘긴 엔티티가 든 `zone_id` 는 이 컬럼을
        정하지 않는다 — 읽으면 잠근 존 밖으로 지시가 저장되고, 그러면 한 호출이 두 존의 모드를
        움직인다(형제 포트의 쓰기 셋과 같은 자리·같은 근거).

        Args:
            rows: 저장할 지시 전부. 복귀 예약이 있으면 지금 행과 미래 행 **둘**이 한 목록으로
                온다 — *"8시간 뒤 자동"* 은 `MANUAL(now)` 과 `AUTO(now+8h)` 두 행이고,
                둘이 갈린 호출로 들어오면 사이에서 서로를 취소한다.
                **빈 목록은 "취소만 한다" 는 뜻이다** — 살아 있는 미래 예약을 무르고 아무
                지시도 새로 저장하지 않는 경로가 그것이다.

        Returns:
            저장한 지시 — 입력 목록이 아니라 `RETURNING` 행으로 재구성한 것이다(형제 포트의
            C 슬롯과 같은 모양). 대상 존이 없으면 아무것도 취소하지 않고 아무것도 넣지 않은
            채 빈 목록이다.

        Raises:
            sqlalchemy.exc.IntegrityError: 제약 위반이 **번역되지 않고 그대로 전파된다.**
                오늘 걸릴 수 있는 것은 둘이다 — `ck_zone_operation_modes_mode`(어휘 밖 값)와
                `zone_id` FK. 번역이 없는 근거는 모듈 docstring.
        """
        ...
