"""존 시간표 조회 포트(질의 계약) — 매장의 존 전부가 *"지금 몇 도로 돌고 언제 바뀌나"*."""

from datetime import time
from typing import Protocol, runtime_checkable
from uuid import UUID

from app.core.ports.contracts.zone import ZoneScheduleRunView


# runtime_checkable: 구조적 타이핑(덕 타이핑)이라 어댑터가 명시적 상속 없이도
# 이 계약을 만족하는지 isinstance로 런타임 검증 가능 — DI 배선 시 계약 위반 조기 발견용.
@runtime_checkable
class ZoneScheduleQueries(Protocol):
    def find_runs_by_store(self, *, store_id: UUID, iso_weekday: int, at: time) -> list[ZoneScheduleRunView]:
        """그 매장 존들의 `(iso_weekday, at)` 좌표 기준 지금 구간(`kind`·`setpoint_c`·
        `rule`) + 다음 전환(`next_switch_at`·`next_schedule_kind`·`next_setpoint_c`).

        `ZoneScheduleRunView` 가 내는 것은 **여섯 칸**이다 — 지금 구간의 `kind`·`setpoint_c`·
        `rule` 과, 다음 전환점의 `next_switch_at`·`next_schedule_kind`·`next_setpoint_c`.
        다음 두 칸은 `next_switch_at` 에 서는 전환점의 종류와 설정 온도이고, 다음 전환이
        없으면(`next_switch_at` 이 `None`) **둘 다 `None`** 이다. `next_setpoint_c` 는 그
        전환점이 `SETPOINT` 일 때만 있다. 아래 "빈 존" 판정은 그중 `setpoint_c`·
        `next_switch_at` 두 칸만 본다 — `kind` 는 답이 없어도 `OFF` 로 채워지므로(포트 계약,
        필드 주석) 이 판정에서 `None` 여부를 가르는 축이 아니고, `next_*` 두 칸은
        `next_switch_at` 을 따라간다.

        **전환점이 주어다.** 형제 `ZoneModeQueries.find_modes_by_store` 는 존을 주어로
        삼아 지시가 없는 존도 목록에 세우지만, 여기는 그럴 이유가 없다 — 시간표가 빈 존의
        답은 *"지금 꺼짐 · 다음 전환 없음"* 이고 그것이 `setpoint_c`·`next_switch_at` 두
        칸 모두 `None` 인 줄과 글자 하나까지 같다. 그래서 **둘 중 하나라도 답이 있는 존만**
        나오고, 부르는 쪽은 없는 존을 두 `None`(과 `kind=OFF`·`rule=None`)으로 읽는다. 이
        계약 덕에 구현이 존 목록을 한 번 더 읽지 않는다.

        **경계 두 개가 서로 다르다.** 지금 구간은 `at` 과 **같은 시각을 포함**하고
        (`at <= ?`), 다음 전환은 **포함하지 않는다**(`at > ?`). 도메인 서비스가 가른 그
        자리를 그대로 옮긴 것이다 — 갈라야 전환점 위에 정확히 선 시각이 둘 다에 잡히거나
        둘 다에서 빠지지 않는다(`ZoneScheduleService` 모듈 docstring).

        **자정을 넘겨 찾지 않는다.** 같은 `iso_weekday` 안에서만 본다 — 각 요일은 00:00 에
        꺼진 상태로 시작하고 다음 날은 그 날의 시간표가 연다(`ZoneSchedule` 모듈 docstring).

        Args:
            store_id: 매장 경계. **키워드 전용·기본값 없음**이다(fail-open 금지).
            iso_weekday: 1=월 … 7=일. **매장 벽시계(KST)의 요일**이다 — 앱 시계는 UTC 라
                (`app.common.clock`) 접지 않고 넣으면 자정 언저리에 하루가 어긋난다.
            at: 판정 시각. 역시 KST 벽시계다.
        Returns:
            존별 투영 목록. **순서를 약속하지 않는다** — 부르는 쪽이 존 축으로 접어 쓴다
            (형제 포트가 정렬을 약속하는 것은 그쪽이 화면 순서를 내기 때문이고, 이 슬롯이
            내는 것은 존 목록이 아니라 그 목록에 얹을 값이다). 매장이 없거나 그 요일에
            전환점이 하나도 없으면 빈 목록이다 — 존재 판정은 이 슬롯의 일이 아니다.
        """
        ...
