"""domain · Service — 전환점 목록에서 "그 시각의 설정" 을 읽는다."""

from datetime import datetime, time, timedelta
from uuid import UUID

from app.core.domain.models.zone.schedule import DAY_START, ZoneSchedule
from app.core.ports.repositories.zone_schedule_repository import ZoneScheduleRepository


class ZoneScheduleService:
    """존 하나의 전환점 전량을 읽어 *"그 요일 그 시각"* 을 판정한다.

    슬롯 전부가 공유하는 것 셋:

    - `store_id` 는 경계다. `zones` 조인으로 걸려 남의 매장 존이면 빈 목록이고, 빈 시간표와
      존 부재도 그 빈 목록으로 합쳐진다 — 둘을 가르는 자리는 창구다.
    - **시간대를 여기서 안 접는다.** 좌표 슬롯은 (요일, 시각) 을, 구간 슬롯은 이미 매장
      벽시계(KST)로 접힌 datetime 을 받는다. 접는 자리는 `now` 를 쥔 바깥이다.
    - **요일 경계는 데이터다**(`ZoneSchedule` 모듈 docstring) — 존마다 이레의 `00:00` 에
      전환점이 하나씩 서 있다. 그래서 *"앞선 전환점이 없다"* 는 정상 상태에서는 안 나오고,
      그때 끄기로 접는 갈래는 데이터가 못 미친 존을 받는 기본값이다.
    """

    def __init__(self, zone_schedule_repository: ZoneScheduleRepository):
        self.zone_schedule_repository = zone_schedule_repository

    def run_of(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ZoneSchedule | None:
        """그 시각을 지배하는 **전환점 자체** — 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

        전환점 하나가 곧 다음 전환점까지의 구간이라, 여기서 내는 것이 *"지금 도는 run"* 이다.
        값이 아니라 **좌표를 낸다** — 값으로는 그것이 어느 좌표의 것인지 못 짚어서, run 을
        **고쳐야** 하는 자리(피드백 조정 · 확장의 지금 구간 빼기)가 못 쓴다.

        **`None` 과 "찾았는데 그 값이 끄기" 를 합치지 않는다.** 부르는 쪽이 둘을 같게 다루더라도
        그 판단은 부르는 쪽 것이다 — 5분 틱은 둘 다 끄기로 쏘면서 `None` 만 관측 로그로
        낸다(`DispatchZoneScheduleUsecase`). 값 하나만 내주던 형제 슬롯
        (`resolve_setpoint`)을 2026-09-16 에 걷은 것이 그래서다: 그 틱이 마지막 호출자였고,
        같은 판정을 두 슬롯이 나눠 지면 *"답이 끄기"* 와 *"답이 없다"* 를 가를 자리가
        한쪽에서 사라진다.

        **앞선 전환점이 없는 일은 정상 상태에서 안 일어난다.** 존마다 이레의 `00:00` 에
        전환점이 서 있어서다(`ZoneSchedule` 모듈 docstring). 그래도 `None` 갈래가 남아 있는
        것은 **마이그레이션이 못 미친 존이나 옛 데이터**를 위해서다 — 5분 틱이 매 틱 답을
        다시 쏘므로 답이 없는 쪽보다 꺼지는 쪽이 안전한 기본값이다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
        Returns:
            지금 구간을 여는 전환점. 앞선 것이 아예 없으면 None.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        return self._governing(schedules, iso_weekday=iso_weekday, at=at)

    def runs_of(
        self,
        *,
        store_ids: list[UUID],
        iso_weekday: int,
        at: time,
    ) -> dict[UUID, ZoneSchedule]:
        """여러 매장의 존 전부에 `run_of` 를 한 번에 — 존 → 지금 구간을 여는 전환점.

        5분 틱이 매장 묶음마다 한 번 부른다. 존마다 `run_of` 와 같은 답이고, 고르는 판정도
        같은 것(`_governing`)을 쓴다. 앞선 전환점이 없는 존은 **키가 없다** — `run_of` 의
        `None` 과 같은 뜻이라, 부르는 쪽은 `get(zone_id)` 로 읽는다.

        Args:
            store_ids: 경계(클래스 docstring). 이 매장들의 존만 답한다.
            iso_weekday: 1=월 … 7=일.
            at: 판정할 시각. 이 시각과 같은 전환점은 지금 구간이다.
        """
        schedules = self.zone_schedule_repository.find_on_weekday_for_stores(
            store_ids=store_ids, iso_weekday=iso_weekday
        )
        by_zone: dict[UUID, list[ZoneSchedule]] = {}
        for schedule in schedules:
            by_zone.setdefault(schedule.zone_id, []).append(schedule)
        runs: dict[UUID, ZoneSchedule] = {}
        for zone_id, zone_schedules in by_zone.items():
            run = self._governing(zone_schedules, iso_weekday=iso_weekday, at=at)
            if run is not None:
                runs[zone_id] = run
        return runs

    @staticmethod
    def _governing(schedules: list[ZoneSchedule], *, iso_weekday: int, at: time) -> ZoneSchedule | None:
        """한 존의 전환점 중 그 요일에서 `at` 보다 앞선(같은 시각 포함) 마지막 것.

        `run_of` 와 `runs_of` 가 같은 판정을 쓰도록 여기 하나만 둔다.
        """
        earlier = [s for s in schedules if s.iso_weekday == iso_weekday and s.at <= at]
        return max(earlier, key=lambda s: s.at, default=None)

    def setpoints_in_window(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        start: datetime,
        end: datetime,
    ) -> list[tuple[datetime, int | None]]:
        """창 `[start, end)` 를 지나는 **설정값 계단 전부** — 시각과 그때부터의 값, 시각 오름차순.

        요일·시각으로만 적힌 전환점을 창 안의 실제 순간으로 옮긴다. 통계 탭 그래프가 실측
        곡선 위에 계단을 겹쳐 그리는 자리가 쓴다.

        NOTE **⭐ 유예 — S4·S5 는 이 메서드를 `setpoint_c` 만 보는 채로 남겨 둔다(의도된
        유예, S4/S5 범위 밖).** `kind=RULE` 구간도 `kind=OFF` 구간처럼 `setpoint_c` 가
        `None` 이라, 이 메서드는 **규칙 구간을 꺼짐으로 낸다** — 통계 계단에 규칙 구간이
        온다면 그 시간대가 그래프에서 "꺼짐" 으로 보인다. 정본 문서(§8 "통계 계단의 자정
        누락")가 이 계단을 다음 판으로 미뤘고, 그 문서가 지목한 소비자(`GET
        /mobile/zones/{zone_id}/setpoint-history`)를 앱이 아직 안 부른다 — 그래서 이번
        판에서는 고치지 않는다. **다음 판에서 비교 축을 `(kind, setpoint_c, rule)` 로
        넓힐 때 함께 고칠 것 둘**:
          1. 위 첫 문단의 "규칙 구간이 꺼짐으로 보인다" 그 자체.
          2. 아래 자정 스킵 최적화(`if is_midnight and steps[-1][1] is None: continue`)도
             **함께 틀리게 돈다** — `steps[-1][1] is None` 은 "그 직전 칸이 꺼짐" 을
             뜻하는 셈으로 쓰이는데, `RULE` 구간도 `setpoint_c is None` 이라 같은 조건에
             걸린다. 그래서 규칙 구간 뒤에 오는 자정 전환점이 값 변화가 있어도(예:
             규칙 → 켜기) 조용히 건너뛰어질 수 있다 — "이미 꺼진 채로 자정을 넘으면 세울
             계단이 없다" 는 전제가 규칙 구간에서는 안 선다.

        **첫 칸이 언제나 `start` 다.** 창이 시작되는 순간을 지배하던 값을 안 실으면 화면이
        창 왼쪽 끝을 못 그린다 — 창 안에 전환점이 없으면 이 한 칸만 나간다.

        ⚠️ **자정이 계단이다.** 요일 경계가 데이터로 서 있으므로(`ZoneSchedule` 모듈
        docstring) 그 계단은 대개 **표에 있는 `00:00` 전환점**이 놓고, 아래 `is_midnight`
        갈래는 그 행이 없는 존을 받는 기본값이다 — 그때는 끄기로 떨어뜨린다. 어느 쪽이든
        그 칸을 안 세우면 화면이 앞 요일의 값을 다음 날 아침까지 이어 그려, 같은 시각에 존
        목록이 내는 *"지금 꺼짐"*(`run_of`)과 갈린다. 이미 꺼진 채로 넘으면 세울 계단이 없다.

        **표에 있는 전환점은 값이 앞 칸과 같아도 그대로 낸다** — 사장님이 실제로 찍은
        자리다. 끄기 전환점도 거르지 않는다.

        Args:
            store_id: 경계(클래스 docstring). 빈 목록이면 첫 칸의 값이 `None` 이다.
            zone_id: 펼칠 존.
            start: 창의 시작. **이 순간의 전환점은 첫 칸에 접힌다** — 따로 세우지 않는다.
            end: 창의 끝. **이 순간의 전환점은 다음 창 것이라 안 든다.**
        Returns:
            `(시각, 설정 온도)` 목록, 시각 오름차순. 첫 칸의 시각은 `start` 이고 값이
            `None` 이면 그때 꺼져 있었다는 뜻이다.
        Raises:
            ValueError: `end` 가 `start` 보다 앞서거나 같으면. 빈 창은 답이 없는 것이 아니라
                물음이 안 선 것이라 조용히 한 칸으로 접지 않는다.
        """
        if end <= start:
            raise ValueError("end must be later than start (빈 창 금지)")

        opening = self.run_of(
            store_id=store_id, zone_id=zone_id, iso_weekday=start.isoweekday(), at=start.time()
        )
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)

        # 셋째 값은 **표에 있는 전환점인가 내가 세운 자정인가** 다. 아래에서 그 둘을 다르게
        # 다룬다 — 표에 있는 것은 값이 앞 칸과 같아도 그대로 내고(사장님이 실제로 찍은
        # 전환점이다), 자정은 값을 바꿀 때만 세운다.
        candidates: list[tuple[datetime, int | None, bool]] = []
        # 창이 걸치는 날짜를 하루씩 밟는다 — 창이 짧아도 자정을 낀 날은 이틀이 된다.
        # 그 날짜 위에 (요일, 시각) 을 얹어 실제 순간으로 만든 뒤 창과 견준다.
        day = start.date()
        while day <= end.date():
            same_day = [s for s in schedules if s.iso_weekday == day.isoweekday()]
            midnight = datetime.combine(day, DAY_START, tzinfo=start.tzinfo)
            # 그 자리에 진짜 전환점이 있으면 그것이 이긴다 — 같은 순간에 칸이 둘 설 수 없다.
            if start < midnight < end and not any(s.at == DAY_START for s in same_day):
                candidates.append((midnight, None, True))
            for schedule in same_day:
                moment = datetime.combine(day, schedule.at, tzinfo=start.tzinfo)
                if start < moment < end:
                    candidates.append((moment, schedule.setpoint_c, False))
            day += timedelta(days=1)

        steps: list[tuple[datetime, int | None]] = [(start, opening.setpoint_c if opening else None)]
        for moment, setpoint_c, is_midnight in sorted(candidates, key=lambda candidate: candidate[0]):
            # 이미 꺼져 있는 채로 자정을 넘으면 세울 계단이 없다 — 세우면 빈 시간표 하나가
            # 값이 같은 칸을 날짜 수만큼 만든다.
            if is_midnight and steps[-1][1] is None:
                continue
            steps.append((moment, setpoint_c))
        return steps

    def switches_after(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> list[ZoneSchedule]:
        """그 요일에서 `at` **뒤에 오는 전환점 전부**, 시각 오름차순. 없으면 빈 목록.

        같은 시각은 안 든다 — 그것은 `run_of` 가 답하는 "지금" 이다.

        *"오늘 남은 시간을 함께 조정한다"* 가 이 목록을 쓴다. 전환점 하나는 다음 전환점까지만
        지배하므로, 그 시각 뒤가 전부 따라오지 않으면 조정이 다음 전환점에서 끊긴다.
        **자정을 넘겨 찾지 않고, 끄기도 안 거른다** — 무엇을 건드릴지는 부르는 쪽이 정한다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 기준 시각. 이 시각은 포함하지 않는다.
        Returns:
            그 시각 뒤의 전환점들, 시각 오름차순.
        """
        schedules = self.zone_schedule_repository.find_all(store_id=store_id, zone_id=zone_id)
        later = [s for s in schedules if s.iso_weekday == iso_weekday and s.at > at]
        return sorted(later, key=lambda s: s.at)

    def next_switch(
        self,
        *,
        store_id: UUID,
        zone_id: UUID,
        iso_weekday: int,
        at: time,
    ) -> ZoneSchedule | None:
        """그 요일에서 `at` **뒤에 오는 첫** 전환점. 그 뒤가 없으면 None. **호출자는 아직 0이다.**

        같은 시각은 집지 않는다 — 그것은 `run_of` 가 답한 "지금" 이다.
        값이 아니라 전환점 자체를 내는 것은 부르는 쪽이 시각을 쓸 때도 값을 쓸 때도 있어서다.

        Args:
            store_id: 경계(클래스 docstring).
            zone_id: 판정할 존.
            iso_weekday: 1=월 … 7=일.
            at: 기준 시각. 이 시각은 포함하지 않는다.
        Returns:
            다음 전환점. 그 요일에 뒤따르는 것이 없으면 None(자정을 넘겨 찾지 않는다).
        """
        later = self.switches_after(store_id=store_id, zone_id=zone_id, iso_weekday=iso_weekday, at=at)
        return later[0] if later else None
